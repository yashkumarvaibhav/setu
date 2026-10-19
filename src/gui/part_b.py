"""Small Part B pages in the existing shell. All source operations go over mediator HTTP."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import httpx
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from common.apitoken import HEADER, TokenUnavailable, api_token
from gui.auth import COOKIE_NAME, OperatorAuth
from gui.match_response import match_response

Exchange = Callable[[str, str, dict[str, Any] | None], dict[str, Any]]
UNKNOWN_WRITE = "Write outcome unknown: reload the record before acting"


class RegistryError(Exception):
    def __init__(self, message: str, status: int = 502) -> None:
        self.message, self.status = message, status
        super().__init__(message)


def http_exchange(
    root: Path, base: str, method: str, path: str, body: dict[str, Any] | None
) -> dict[str, Any]:
    try:
        token = api_token(root)
        with httpx.Client(timeout=45) as client:
            response = client.request(method, base + path, json=body, headers={HEADER: token})
        payload = response.json()
        if response.status_code != 200:
            detail = payload.get("detail", "Registry request failed")
            raise RegistryError(
                detail if isinstance(detail, str) else "Invalid request", response.status_code
            )
        if not isinstance(payload, dict):
            raise ValueError()
        return payload
    except (httpx.HTTPError, ValueError, TokenUnavailable) as exc:
        raise RegistryError(
            UNKNOWN_WRITE
            if method == "PATCH"
            else "Registry service unavailable; reload to try again"
        ) from exc


def install(
    app: FastAPI,
    templates: Jinja2Templates,
    gate: OperatorAuth,
    root: Path,
    base: str,
    exchange: Exchange | None = None,
) -> None:
    rpc = exchange if exchange is not None else lambda m, p, b: http_exchange(root, base, m, p, b)
    uncertain: set[tuple[str, int]] = set()
    state_lock = threading.Lock()

    def session(request: Request) -> str:
        return hashlib.sha256(request.cookies.get(COOKIE_NAME, "test-session").encode()).hexdigest()

    def csrf(request: Request) -> str:
        return hmac.new(
            gate.secret.encode(), ("part-b-csrf:" + session(request)).encode(), hashlib.sha256
        ).hexdigest()

    def render(request: Request, page: str, **context: Any) -> Response:
        status = context.pop("status", 200)
        response = templates.TemplateResponse(
            request,
            "part_b.html",
            {
                "page": page,
                "title": {
                    "match": "Find vehicles",
                    "records": "Noisy records",
                    "data": "Registry data",
                    "sources": "Sources",
                }[page]
                + " — Setu",
                "csrf": csrf(request),
                **context,
            },
            status_code=status,
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    async def form(request: Request) -> dict[str, str] | None:
        data = await request.form()
        token = data.get("csrf", "")
        if not isinstance(token, str) or not hmac.compare_digest(token, csrf(request)):
            return None
        return {name: value for name, value in data.items() if isinstance(value, str)}

    from gui.ocr_routes import install as install_ocr

    install_ocr(app, rpc, csrf)
    from gui.cleanse_view import install as install_cleanse

    install_cleanse(app, templates, rpc, csrf, RegistryError)
    from gui.evidence_view import install as install_evidence

    install_evidence(app, templates, root)

    @app.get("/sources")
    def sources(request: Request, notice: str = "") -> Response:
        notices = {
            "configured": "Write access configured",
            "readonly": "Read-only: no write key",
            "rejected": "Write key rejected: read-only",
        }
        try:
            return render(
                request,
                "sources",
                source_list=rpc("GET", "/registry/sources", None),
                message=notices.get(notice, ""),
            )
        except RegistryError as exc:
            return render(request, "sources", error=exc.message, status=exc.status)

    @app.post("/sources")
    async def attach(request: Request) -> Response:
        data = await form(request)
        if data is None:
            return JSONResponse({"detail": "CSRF check failed"}, status_code=403)
        try:
            result = rpc(
                "POST",
                "/registry/attach",
                {
                    "source": data.get("source", ""),
                    "address": data.get("address", ""),
                    "write_key": data.get("write_key", ""),
                },
            )
            notice = (
                "configured"
                if result.get("write_configured")
                else "rejected"
                if data.get("write_key")
                else "readonly"
            )
            target = "/sources?notice=" + notice
            if request.headers.get("accept") == "application/json":
                return JSONResponse({"redirect": target})
            return RedirectResponse(target, status_code=303)
        except RegistryError as exc:
            return render(request, "sources", error=exc.message, status=exc.status)

    @app.get("/match")
    def find(
        request: Request, read_id: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None
    ) -> Response:
        if read_id is None:
            return render(request, "match")
        try:
            evidence = rpc("GET", f"/registry/anpr/images/{read_id}", None)
            record = rpc("GET", f"/registry/anpr/records/plate_reads/{read_id}", None)
            return render(
                request, "match", image=evidence, image_record=record, selected_read=read_id
            )
        except RegistryError as exc:
            return render(
                request, "match", error=exc.message, status=exc.status, selected_read=read_id
            )

    @app.get("/anpr-images/{read_id}/{image_ref}")
    def anpr_image(read_id: int, image_ref: str) -> Response:
        if not 0 < read_id < 2**63 or not re.fullmatch(r"ap1_[0-9a-f]{40}", image_ref):
            return JSONResponse({"detail": "Image unavailable: invalid reference"}, status_code=404)
        try:
            payload = rpc("GET", f"/registry/anpr/images/{read_id}/{image_ref}", None)
            encoded = payload["content_base64"]
            if not isinstance(encoded, str) or len(encoded) > 2_796_204:
                raise ValueError()
            data = base64.b64decode(encoded, validate=True)
            evidence = payload["evidence"]
            if (
                evidence["read_id"] != read_id
                or evidence["image_ref"] != image_ref
                or len(data) != evidence["byte_size"]
                or len(data) > 2 * 1024 * 1024
                or hashlib.sha256(data).hexdigest() != evidence["sha256"]
            ):
                raise ValueError()
            return Response(
                data,
                media_type="image/png",
                headers={
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )
        except RegistryError as exc:
            return JSONResponse({"detail": exc.message}, status_code=exc.status)
        except (ValueError, KeyError, TypeError, binascii.Error):
            return JSONResponse({"detail": "Image unavailable: invalid evidence"}, status_code=502)

    @app.post("/match")
    async def find_submit(request: Request) -> Response:
        data = await form(request)
        if data is None:
            return JSONResponse({"detail": "CSRF check failed"}, status_code=403)
        query = data.get("plate", "")
        try:
            return render(
                request,
                "match",
                query=query,
                result=rpc(
                    "POST",
                    "/match/vehicles",
                    {
                        "plate": query,
                        "context": {
                            field: data[field]
                            for field in ("make", "model", "colour", "body", "jurisdiction")
                            if data.get(field)
                        },
                    },
                ),
            )
        except RegistryError as exc:
            return render(request, "match", query=query, error=exc.message, status=exc.status)

    @app.get("/match/records")
    def noisy_records(request: Request, plate: str = "") -> Response:
        try:
            return render(
                request,
                "records",
                query=plate,
                result=rpc("POST", "/match/records", {"plate": plate}) if plate else None,
            )
        except RegistryError as exc:
            return render(request, "records", query=plate, error=exc.message, status=exc.status)

    @app.post("/match/query")
    async def query_json(request: Request) -> Response:
        try:
            body = await request.json()
            if not isinstance(body, dict) or not hmac.compare_digest(
                str(body.get("csrf", "")), csrf(request)
            ):
                return JSONResponse({"detail": "CSRF check failed"}, status_code=403)
            from common.records import QueryContext

            context = QueryContext.model_validate(body.get("context", {}))
            result = await run_in_threadpool(
                rpc,
                "POST",
                "/match/records" if body.get("reverse") is True else "/match/vehicles",
                {"plate": body.get("plate", ""), "context": context.model_dump(mode="json")},
            )
            return match_response(request, result)
        except (ValueError, TypeError):
            return JSONResponse({"detail": "Invalid search input"}, status_code=400)
        except RegistryError as exc:
            return JSONResponse({"detail": exc.message}, status_code=exc.status)

    @app.get("/data")
    def data_list(request: Request) -> Response:
        try:
            return render(request, "data", listing=rpc("GET", "/registry/anpr/records", None))
        except RegistryError as exc:
            return render(request, "data", error=exc.message, status=exc.status)

    @app.get("/data/{read_id}")
    def data_record(request: Request, read_id: int) -> Response:
        try:
            record = rpc("GET", f"/registry/anpr/records/plate_reads/{read_id}", None)
            audit = rpc("GET", f"/registry/anpr/audit/{read_id}", None)
            sources = rpc("GET", "/registry/sources", None)
            configured = any(
                s["source_id"] == "anpr" and s["write_configured"] for s in sources["sources"]
            )
            with state_lock:
                uncertain.discard((session(request), read_id))
            return render(request, "data", record=record, audit=audit, configured=configured)
        except RegistryError as exc:
            return render(
                request,
                "data",
                error=exc.message,
                status=exc.status,
                reload_id=read_id,
                blocked=True,
            )

    @app.post("/data/{read_id}")
    async def save(request: Request, read_id: int) -> Response:
        data = await form(request)
        if data is None:
            return JSONResponse({"detail": "CSRF check failed"}, status_code=403)
        key = (session(request), read_id)
        with state_lock:
            blocked = key in uncertain
            # A submitted write must be followed by a fresh read before another write,
            # even if a second tab posts while this one waits for the wrapper.
            uncertain.add(key)
        if blocked:
            return render(
                request,
                "data",
                error=UNKNOWN_WRITE,
                blocked=True,
                reload_id=read_id,
                draft=data.get("plate_text", ""),
                status=409,
            )
        if data.get("confirmed") != "yes":
            return render(
                request,
                "data",
                error="Confirm the before and after before saving",
                blocked=True,
                reload_id=read_id,
                status=400,
            )
        body = {name: data.get(name, "") for name in ("expected_hash", "plate_text", "reason")}
        body["actor"] = getattr(request.state, "operator", None) or "operator"
        try:
            rpc("PATCH", f"/registry/anpr/records/plate_reads/{read_id}", body)
            # This GET re-reads current record + audit before enabling a fresh edit.
            return RedirectResponse(f"/data/{read_id}?saved=1", status_code=303)
        except RegistryError as exc:
            return render(
                request,
                "data",
                error=exc.message,
                blocked=True,
                reload_id=read_id,
                draft=data.get("plate_text", ""),
                status=exc.status,
            )
