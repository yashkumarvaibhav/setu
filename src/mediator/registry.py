"""Signed Part B API; main holds source API capabilities, never database credentials."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import Field

from common.attachment import attach, attached_addresses
from common.editing import AUDIT_GAP, RecordChange, RecordInsert, UndoChange
from common.images import ImageEvidence
from common.model import ContractModel
from common.network import SOURCE_PORTS, ManagerError
from common.records import NativeRecord, PlateEdit, QueryContext, QueryInput, VehicleMatches
from common.source_access import KEY_HEADER, stored_key
from mediator.catalog import SourceCatalog
from mediator.record_search import fetch_snapshot, match_vehicles

UNKNOWN_WRITE = "Write outcome unknown: reload the record before acting"


class MatchInput(ContractModel):
    plate: str = Field(default="", max_length=128)
    inputs: tuple[QueryInput, ...] = Field(default=(), max_length=32)
    context: QueryContext = Field(default_factory=QueryContext)


def install(app: FastAPI, root: Path, guard: Callable[[Request], None]) -> None:
    attach_lock = threading.Lock()

    def catalog() -> SourceCatalog:
        return SourceCatalog.from_app(root)

    def proxy(method: str, path: str, body: Any = None, source: str = "anpr") -> Any:
        held = catalog()
        registration = held.registration(source)
        headers = {}
        if method in {"PATCH", "POST", "DELETE"}:
            key = stored_key(root, source, registration.base_url)
            if key is None:
                raise HTTPException(403, "Read-only: no write key")
            headers[KEY_HEADER] = key
        owned = held.client is None
        client = held.client if held.client is not None else httpx.Client()
        try:
            response = client.request(
                method,
                registration.url(path),
                json=body.model_dump(mode="json") if body is not None else None,
                headers=headers,
                timeout=registration.budget_s,
            )
            if response.status_code >= 500:
                with contextlib.suppress(ValueError, AttributeError):
                    if response.json().get("detail") == AUDIT_GAP:
                        # MoRTH changed the document but could not append its audit.
                        raise HTTPException(502, AUDIT_GAP)
                raise HTTPException(
                    502,
                    UNKNOWN_WRITE
                    if method in {"PATCH", "POST", "DELETE"}
                    else f"{source} no response; reload record and audit",
                )
            if response.status_code != 200:
                messages = {
                    401: "Write key rejected: read-only",
                    404: "ANPR read not found"
                    if source == "anpr"
                    else f"{source} record not found",
                    409: "Record changed; reload before saving",
                    422: "Invalid native edit",
                }
                raise HTTPException(
                    response.status_code,
                    (
                        response.json().get(
                            "detail",
                            messages.get(response.status_code, "Registry request rejected"),
                        )
                        if response.status_code in {409, 422}
                        else messages.get(response.status_code, "Registry request rejected")
                    ),
                )
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(
                502,
                UNKNOWN_WRITE
                if method in {"PATCH", "POST", "DELETE"}
                else f"{source} no response; reload record and audit",
            ) from exc
        finally:
            if owned:
                client.close()

    @app.post("/match/vehicles")
    def vehicles(body: MatchInput) -> VehicleMatches:
        try:
            return match_vehicles(
                root, body.plate, inputs=body.inputs, catalog=catalog(), context=body.context
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/match/records")
    def records(body: MatchInput) -> VehicleMatches:
        try:
            return match_vehicles(
                root,
                body.plate,
                inputs=body.inputs,
                catalog=catalog(),
                context=body.context,
                reverse=True,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/registry/sources")
    def sources(request: Request) -> dict[str, Any]:
        guard(request)
        addresses = attached_addresses(root)
        return {
            "sources": [
                {
                    "source_id": r.source_id,
                    "address": addresses.get(r.source_id, ""),
                    "write_configured": stored_key(root, r.source_id, r.base_url) is not None,
                }
                for r in catalog().registrations
            ]
        }

    @app.post("/registry/attach")
    async def attach_source(request: Request) -> dict[str, Any]:
        guard(request)
        # Never let validation errors reflect a body containing a password.
        try:
            body = await request.json()
            if not isinstance(body, dict) or set(body) - {"source", "address", "write_key"}:
                raise ValueError()
            source, address, key = (
                body.get(name, "") for name in ("source", "address", "write_key")
            )
            if (
                not all(isinstance(v, str) for v in (source, address, key))
                or source not in SOURCE_PORTS
                or len(key) > 256
            ):
                raise ValueError()
            with attach_lock:
                attach(root, source, address, write_key=key, client=catalog().client)
            configured = (
                stored_key(root, source, catalog().registration(source).base_url) is not None
            )
        except (ValueError, ManagerError):
            raise HTTPException(
                400, "Attach failed: check source, private IP and wrapper health"
            ) from None
        return {
            "source_id": source,
            "write_configured": configured,
            "message": "Write access configured"
            if configured
            else "Write key rejected: read-only"
            if key
            else "Read-only: no write key",
        }

    @app.get("/registry/anpr/images/{read_id}")
    def image_metadata(read_id: int, request: Request) -> ImageEvidence:
        guard(request)
        if not 0 < read_id < 2**63:
            raise HTTPException(422, "Invalid ANPR read ID")
        try:
            info = ImageEvidence.model_validate(
                proxy("GET", f"/records/plate_reads/{read_id}/image")
            )
            if info.read_id != read_id:
                raise ValueError()
            if info.state == "available":
                if any(
                    v is None
                    for v in (info.image_ref, info.sha256, info.byte_size, info.width, info.height)
                ):
                    raise ValueError()
                # Proxy locations come from our route contract, never a peer-supplied URL.
                info = info.model_copy(
                    update={
                        "proxy_url": f"/anpr-images/{read_id}/{info.image_ref}",
                        "wrapper_reference": f"/images/{info.image_ref}?read_id={read_id}",
                    }
                )
            return info
        except ValueError as exc:
            raise HTTPException(502, "ANPR returned invalid image evidence") from exc

    @app.get("/registry/anpr/images/{read_id}/{image_ref}")
    def image_data(read_id: int, image_ref: str, request: Request) -> dict[str, Any]:
        guard(request)
        if not re.fullmatch(r"ap1_[0-9a-f]{40}", image_ref):
            raise HTTPException(404, "Image unavailable: invalid reference")
        info = image_metadata(read_id, request)
        if info.state != "available" or info.image_ref != image_ref:
            raise HTTPException(404, "Image unavailable for this ANPR read/reference")
        held = catalog()
        registration = held.registration("anpr")
        owned = held.client is None
        client = held.client if held.client is not None else httpx.Client()
        try:
            started = time.monotonic()
            with client.stream(
                "GET",
                registration.url(f"/images/{image_ref}?read_id={read_id}"),
                timeout=registration.budget_s,
                follow_redirects=False,
            ) as response:
                if response.status_code == 404:
                    raise HTTPException(404, "Image unavailable for this ANPR read/reference")
                if response.status_code != 200:
                    raise HTTPException(502, "ANPR image unavailable: source did not answer")
                if response.headers.get("content-type", "").split(";")[0] != "image/png":
                    raise HTTPException(502, "ANPR returned an invalid image response")
                data = bytearray()
                for chunk in response.iter_bytes(64 * 1024):
                    data.extend(chunk)
                    if len(data) > 2 * 1024 * 1024 or time.monotonic() - started > 10:
                        raise HTTPException(502, "ANPR image exceeds the byte limit")
            if (
                not data.startswith(b"\x89PNG\r\n\x1a\n")
                or len(data) != info.byte_size
                or hashlib.sha256(data).hexdigest() != info.sha256
            ):
                raise HTTPException(502, "ANPR image integrity check failed")
            return {
                "evidence": info.model_dump(mode="json"),
                "content_base64": base64.b64encode(data).decode("ascii"),
            }
        except httpx.HTTPError as exc:
            raise HTTPException(502, "ANPR image unavailable: source did not answer") from exc
        finally:
            if owned:
                client.close()

    @app.get("/registry/anpr/records")
    def reads(request: Request) -> dict[str, Any]:
        guard(request)
        return fetch_snapshot(catalog(), "anpr").model_dump(mode="json")

    @app.get("/registry/anpr/records/plate_reads/{read_id}")
    def read_record(read_id: int, request: Request) -> dict[str, Any]:
        guard(request)
        return NativeRecord.model_validate(
            proxy("GET", f"/records/plate_reads/{read_id}")
        ).model_dump(mode="json")

    @app.get("/registry/anpr/audit/{read_id}")
    def audit(read_id: int, request: Request) -> Any:
        guard(request)
        return proxy("GET", f"/audit?read_id={read_id}")

    @app.patch("/registry/anpr/records/plate_reads/{read_id}")
    def update(read_id: int, body: PlateEdit, request: Request) -> Any:
        guard(request)
        return proxy("PATCH", f"/records/plate_reads/{read_id}", body)

    def editable(source: str) -> None:
        if source not in {"anpr", "rto", "insurance", "theft", "morth"}:
            raise HTTPException(404, "Registry editor unavailable")

    @app.get("/registry/{source}/schema")
    def native_schema(source: str, request: Request) -> Any:
        guard(request)
        editable(source)
        return proxy("GET", "/editor-schema", source=source)

    @app.get("/registry/{source}/records")
    def native_records(source: str, request: Request) -> Any:
        guard(request)
        editable(source)
        return fetch_snapshot(catalog(), source).model_dump(mode="json")

    @app.get("/registry/{source}/state/{relation}/{key:path}")
    def native_state(source: str, relation: str, key: str, request: Request) -> Any:
        guard(request)
        editable(source)
        return proxy(
            "GET", f"/record-state/{quote(relation, safe='')}/{quote(key, safe='')}", source=source
        )

    @app.get("/registry/{source}/history/{relation}/{key:path}")
    def native_history(source: str, relation: str, key: str, request: Request) -> Any:
        guard(request)
        editable(source)
        return proxy(
            "GET", "/audit?" + urlencode({"relation": relation, "key": key}), source=source
        )

    @app.post("/registry/{source}/records")
    def native_insert(source: str, body: RecordInsert, request: Request) -> Any:
        guard(request)
        editable(source)
        return proxy("POST", "/records", body, source)

    @app.patch("/registry/{source}/native/{relation}/{key:path}")
    def native_update(
        source: str, relation: str, key: str, body: RecordChange, request: Request
    ) -> Any:
        guard(request)
        editable(source)
        return proxy(
            "PATCH", f"/records/{quote(relation, safe='')}/{quote(key, safe='')}", body, source
        )

    @app.delete("/registry/{source}/native/{relation}/{key:path}")
    def native_delete(
        source: str, relation: str, key: str, body: RecordChange, request: Request
    ) -> Any:
        guard(request)
        editable(source)
        return proxy(
            "DELETE", f"/records/{quote(relation, safe='')}/{quote(key, safe='')}", body, source
        )

    @app.get("/registry/{source}/audit")
    def all_audit(source: str, request: Request) -> Any:
        guard(request)
        editable(source)
        return proxy("GET", "/audit-entries", source=source)

    @app.get("/registry/{source}/audit-entry/{entry_ref}")
    def audit_entry(source: str, entry_ref: int, request: Request) -> Any:
        guard(request)
        editable(source)
        return proxy("GET", f"/audit/{entry_ref}", source=source)

    @app.post("/registry/{source}/audit/{entry_ref}/undo")
    def undo(source: str, entry_ref: int, body: UndoChange, request: Request) -> Any:
        guard(request)
        editable(source)
        return proxy("POST", f"/audit/{entry_ref}/undo", body, source)

    app.state.registry_proxy = proxy

    def stored_image(read: int, request: Request) -> Any:
        info = image_metadata(read, request)
        if info.state != "available" or info.image_ref is None:
            raise HTTPException(404, "Stored image unavailable")
        return image_data(read, info.image_ref, request)

    app.state.registry_image = stored_image
