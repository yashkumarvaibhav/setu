"""ANPR-only edit routes; no generic CRUD framework (SETU-0059)."""

from __future__ import annotations

import sqlite3

from fastapi import FastAPI, HTTPException, Request

from common.apitoken import matches
from common.records import PlateEdit
from common.source_access import KEY_HEADER, source_key
from sources.anpr.edit import EditConflict, history, patch, read
from wrappers.anpr import AnprSource
from wrappers.source import WrapperSource


def add_routes(app: FastAPI, source: WrapperSource) -> None:
    assert isinstance(source, AnprSource)
    held = source

    def guard(request: Request) -> None:
        if not matches(request.headers.get(KEY_HEADER), source_key(held._app_root, "anpr")):
            raise HTTPException(401, "Missing or rejected source write key")

    @app.get("/write-access")
    def access(request: Request) -> dict[str, object]:
        guard(request)
        return {"source_id": "anpr", "write_access": True}

    @app.get("/records/plate_reads/{read_id}")
    def record(read_id: int) -> dict[str, object]:
        try:
            return read(held.database, read_id).model_dump(mode="json")
        except KeyError as exc:
            raise HTTPException(404, "ANPR read not found") from exc
        except sqlite3.Error as exc:
            raise HTTPException(503, "ANPR store unavailable") from exc

    @app.get("/audit")
    def audit(read_id: int) -> dict[str, object]:
        try:
            return {"entries": history(held.database, read_id)}
        except sqlite3.Error as exc:
            raise HTTPException(503, "ANPR audit unavailable") from exc

    @app.patch("/records/plate_reads/{read_id}")
    def update(read_id: int, body: PlateEdit, request: Request) -> dict[str, object]:
        guard(request)
        try:
            return patch(held.database, read_id, body)
        except EditConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(404, "ANPR read not found") from exc
        except sqlite3.Error as exc:
            raise HTTPException(503, "ANPR edit failed; reload record and audit") from exc
