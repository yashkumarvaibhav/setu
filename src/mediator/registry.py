"""Signed Part B API; main holds source API capabilities, never database credentials."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import Field

from common.attachment import attach, attached_addresses
from common.model import ContractModel
from common.network import SOURCE_PORTS, ManagerError
from common.records import NativeRecord, PlateEdit, VehicleMatches
from common.source_access import KEY_HEADER, stored_key
from mediator.catalog import SourceCatalog
from mediator.record_search import fetch_snapshot, match_vehicles

UNKNOWN_WRITE = "Write outcome unknown: reload the record before acting"


class MatchInput(ContractModel):
    plate: str = Field(min_length=1, max_length=128)


def install(app: FastAPI, root: Path, guard: Callable[[Request], None]) -> None:
    attach_lock = threading.Lock()

    def catalog() -> SourceCatalog:
        return SourceCatalog.from_app(root)

    def proxy(method: str, path: str, body: PlateEdit | None = None) -> Any:
        held = catalog()
        registration = held.registration("anpr")
        headers = {}
        if method == "PATCH":
            key = stored_key(root, "anpr", registration.base_url)
            if key is None:
                raise HTTPException(403, "Read-only: no write key")
            headers[KEY_HEADER] = key
        owned = held.client is None
        client = held.client if held.client is not None else httpx.Client()
        try:
            response = client.request(
                method,
                registration.url(path),
                json=body.model_dump() if body is not None else None,
                headers=headers,
                timeout=registration.budget_s,
            )
            if response.status_code >= 500:
                raise HTTPException(
                    502,
                    UNKNOWN_WRITE
                    if method == "PATCH"
                    else "ANPR no response; reload record and audit",
                )
            if response.status_code != 200:
                messages = {
                    401: "Write key rejected: read-only",
                    404: "ANPR read not found",
                    409: "Record changed; reload before saving",
                    422: "Invalid plate edit",
                }
                raise HTTPException(
                    response.status_code,
                    messages.get(response.status_code, "ANPR request rejected"),
                )
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(
                502,
                UNKNOWN_WRITE if method == "PATCH" else "ANPR no response; reload record and audit",
            ) from exc
        finally:
            if owned:
                client.close()

    @app.post("/match/vehicles")
    def vehicles(body: MatchInput) -> VehicleMatches:
        try:
            return match_vehicles(root, body.plate, catalog=catalog())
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
