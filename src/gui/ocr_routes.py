"""Operator-only transient OCR/search endpoints. No uploads/sessions are persisted."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import re
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from common.records import QueryContext, QueryInput
from gui.match_response import match_response
from ocr.models import MAX_BYTES
from ocr.service import run_image


async def bounded_body(request: Request, limit: int) -> bytes:
    chunks = bytearray()
    async for chunk in request.stream():
        if len(chunks) + len(chunk) > limit:
            raise ValueError("Image exceeds 10 MiB" if limit == MAX_BYTES else "Request too large")
        chunks.extend(chunk)
    return bytes(chunks)


def install(
    app: FastAPI, rpc: Callable[..., dict[str, Any]], csrf: Callable[[Request], str]
) -> None:
    slots = threading.BoundedSemaphore(1)

    def reply(payload: Any, status: int = 200) -> JSONResponse:
        return JSONResponse(payload, status_code=status, headers={"Cache-Control": "no-store"})

    def permitted(request: Request, token: str) -> bool:
        return bool(token and hmac.compare_digest(token, csrf(request)))

    @app.post("/ocr")
    async def ocr(request: Request) -> JSONResponse:
        if not permitted(request, request.headers.get("X-CSRF-Token", "")):
            return reply({"detail": "CSRF check failed"}, 403)
        if not slots.acquire(blocking=False):
            return reply({"detail": "OCR busy; wait for the active image, then try again"}, 429)
        try:
            crop = None
            raw_crop = request.query_params.get("crop")
            if raw_crop:
                values = tuple(float(s) for s in raw_crop.split(","))
                if len(values) != 4 or not all(math.isfinite(s) for s in values):
                    raise ValueError("Invalid crop rectangle")
                left, top, right, bottom = values
                if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
                    raise ValueError("Invalid crop rectangle")
                crop = (left, top, right, bottom)
            origin: dict[str, str | int] = {"kind": "transient upload"}
            read_id = request.query_params.get("read_id")
            if read_id:
                if not re.fullmatch(r"[0-9]{1,19}", read_id) or not 0 < int(read_id) < 2**63:
                    raise ValueError("Invalid ANPR read ID")
                evidence = await run_in_threadpool(
                    rpc, "GET", f"/registry/anpr/images/{read_id}", None
                )
                if evidence["state"] != "available":
                    return reply(
                        {"detail": "Image unavailable; select another read or upload a photo"}, 404
                    )
                ref = evidence["image_ref"]
                if not re.fullmatch(r"ap1_[0-9a-f]{40}", ref):
                    raise ValueError("Invalid stored image evidence")
                payload = await run_in_threadpool(
                    rpc, "GET", f"/registry/anpr/images/{read_id}/{ref}", None
                )
                encoded = payload["content_base64"]
                if not isinstance(encoded, str) or len(encoded) > 2_796_204:
                    raise ValueError("Invalid stored image evidence")
                data = base64.b64decode(encoded, validate=True)
                bound = payload["evidence"]
                if (
                    len(data) != evidence["byte_size"]
                    or len(data) > 2 * 1024 * 1024
                    or hashlib.sha256(data).hexdigest() != evidence["sha256"]
                    or bound["read_id"] != int(read_id)
                    or bound["image_ref"] != ref
                    or bound["sha256"] != evidence["sha256"]
                ):
                    raise ValueError("Invalid stored image evidence")
                origin = {
                    "kind": "stored ANPR image",
                    "read_id": int(read_id),
                    "image_ref": ref,
                    "sha256": evidence["sha256"],
                    "mapping_rule_id": evidence["mapping_rule_id"],
                }
            else:
                data = await bounded_body(request, MAX_BYTES)
            result = await run_in_threadpool(run_image, data, crop)
            origin.update(
                {
                    "ocr_version": result.version,
                    "ocr_state": result.state,
                    "manual_crop": str(result.manual_crop).lower(),
                }
            )
            if not read_id:
                origin.update(
                    {
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "mapping_rule_id": "PB-UPLOAD-OCR-1",
                    }
                )
            return reply(result.model_copy(update={"origin": origin}).model_dump(mode="json"))
        except (ValueError, binascii.Error, json.JSONDecodeError) as exc:
            return reply({"detail": str(exc)}, 413 if str(exc) == "Image exceeds 10 MiB" else 400)
        except (KeyError, TypeError):
            return reply({"detail": "Image unavailable: invalid source evidence"}, 502)
        except Exception as exc:
            # RegistryError is deliberately imported here to avoid an install-time cycle.
            from gui.part_b import RegistryError

            if isinstance(exc, RegistryError):
                return reply({"detail": exc.message}, exc.status)
            return reply({"detail": "Local OCR unavailable; try again or type a correction"}, 502)
        finally:
            slots.release()

    @app.post("/match/hypotheses")
    async def find(request: Request) -> Response:
        try:
            body = json.loads(await bounded_body(request, 256 * 1024))
            if not isinstance(body, dict) or not permitted(request, str(body.get("csrf", ""))):
                return reply({"detail": "CSRF check failed"}, 403)
            raw = body.get("queries", [])
            if not isinstance(raw, list) or not 0 <= len(raw) <= 32:
                raise ValueError("Select up to 32 hypotheses")
            queries = tuple(QueryInput.model_validate(item) for item in raw)
            correction = body.get("correction", "")
            if not isinstance(correction, str):
                raise ValueError("Invalid correction")
            inputs = queries
            if correction.strip():
                reason = body.get("reason", "")
                if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
                    raise ValueError("Give a reason for the correction")
                inputs = (
                    QueryInput(
                        text=correction,
                        origin="correction",
                        actor=getattr(request.state, "operator", None) or "operator",
                        at=datetime.now(UTC).isoformat(),
                        reason=reason.strip(),
                    ),
                )
            if not inputs:
                raise ValueError("Select an OCR hypothesis or enter a correction")
            result = await run_in_threadpool(
                rpc,
                "POST",
                "/match/vehicles",
                {
                    "inputs": [q.model_dump(mode="json") for q in inputs],
                    "context": QueryContext.model_validate(body.get("context", {})).model_dump(
                        mode="json"
                    ),
                },
            )
            # Raw reads survive correction; no source write or application audit is invoked.
            result["raw_inputs"] = [q.model_dump(mode="json") for q in queries]
            return match_response(request, result)
        except (ValueError, TypeError, ValidationError):
            return reply(
                {"detail": "Invalid search: select hypotheses or give a correction and reason"}, 400
            )
        except Exception as exc:
            from gui.part_b import RegistryError

            if isinstance(exc, RegistryError):
                return reply({"detail": exc.message}, exc.status)
            return reply({"detail": "Search service unavailable; current coverage is unknown"}, 502)
