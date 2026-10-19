"""Source-owned JSON write surface alongside the existing heterogeneous read APIs."""

from __future__ import annotations

import contextlib
import sqlite3
from typing import Any

import psycopg
import pymysql  # type: ignore[import-untyped]
from fastapi import FastAPI, HTTPException, Request

from common.apitoken import matches
from common.editing import AUDIT_GAP, RecordChange, RecordInsert, UndoChange
from common.records import PlateEdit
from common.source_access import KEY_HEADER, source_key
from sources.editor import AuditFailure, Conflict
from wrappers.morth_edit import AuditGap


def add_routes(app: FastAPI, source: Any, editor: Any, *, initialize: bool = True) -> None:
    """``editor`` is a SQL `Editor` or the document-store `MorthEditor` (same surface)."""
    if initialize:
        editor.migrate()

    def guard(request: Request) -> None:
        if not matches(
            request.headers.get(KEY_HEADER), source_key(source._app_root, editor.source)
        ):
            raise HTTPException(401, "Missing or rejected source write key")

    def call(fn: Any, *args: Any) -> Any:
        try:
            return fn(*args)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(404, "Native record not found") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (
            psycopg.IntegrityError,
            psycopg.DataError,
            pymysql.IntegrityError,
            pymysql.DataError,
            sqlite3.IntegrityError,
        ) as exc:
            raise HTTPException(
                422,
                "Native constraint failed: check types, unique keys and source-local foreign keys",
            ) from exc
        except AuditGap as exc:
            # The document changed and its audit line is missing: never a rollback claim.
            raise HTTPException(503, AUDIT_GAP) from exc
        except AuditFailure as exc:
            raise HTTPException(
                503, "Source audit failed; data rolled back; reload record and audit"
            ) from exc
        except Exception as exc:
            # Never reflect driver messages: they can contain credentials or raw values.
            raise HTTPException(503, "Source edit failed; reload record and audit") from exc

    @app.get("/write-access")
    def access(request: Request) -> dict[str, Any]:
        guard(request)
        return {"source_id": editor.source, "write_access": True}

    @app.get("/editor-schema")
    def schema() -> dict[str, Any]:
        if hasattr(editor, "schema"):
            return dict(editor.schema())
        return dict(source.descriptor().model_dump(mode="json"))

    @app.get("/record-state/{relation}/{key:path}")
    def state(relation: str, key: str) -> Any:
        return call(editor.state, relation, key)

    @app.get("/records/{relation}/{key:path}")
    def record(relation: str, key: str) -> Any:
        return call(editor.state, relation, key)["record"]

    @app.get("/audit")
    def audit(relation: str = "plate_reads", key: str = "", read_id: int | None = None) -> Any:
        selected = str(read_id) if read_id is not None else key
        result = call(editor.history, relation, selected)
        if editor.source == "anpr" and relation == "plate_reads":
            from sources.anpr.edit import history

            with contextlib.suppress(ValueError):
                result += [
                    dict(e, audit_store="plate_edit_audit")
                    for e in history(source.database, int(selected))
                ]
            result.sort(key=lambda e: e["at"], reverse=True)
        return {"entries": result}

    @app.get("/audit-entries")
    def entries(limit: int = 200) -> Any:
        return {"entries": call(editor.all_history, max(1, min(limit, 1000)))}

    @app.get("/audit/{entry_ref}")
    def entry(entry_ref: int) -> Any:
        return call(editor.audit, entry_ref)

    @app.post("/audit/{entry_ref}/undo")
    def undo(entry_ref: int, body: UndoChange, request: Request) -> Any:
        guard(request)
        return call(editor.undo, entry_ref, body)

    @app.post("/records")
    def insert(body: RecordInsert, request: Request) -> Any:
        guard(request)
        return call(editor.mutate, body.relation, None, body, "insert")

    @app.patch("/records/{relation}/{key:path}")
    def update(relation: str, key: str, body: RecordChange | PlateEdit, request: Request) -> Any:
        guard(request)
        if isinstance(body, PlateEdit):
            if editor.source != "anpr" or relation != "plate_reads":
                raise HTTPException(422, "Use native expected row and child hashes")
            if not source.database.is_file():
                raise HTTPException(503, "ANPR store unavailable")
            from sources.anpr.edit import EditConflict, patch

            try:
                return patch(source.database, int(key), body)
            except EditConflict as exc:
                raise HTTPException(409, str(exc)) from exc
            except KeyError as exc:
                raise HTTPException(404, "ANPR read not found") from exc
            except (sqlite3.Error, ValueError) as exc:
                raise HTTPException(503, "ANPR edit failed; reload record and audit") from exc
        return call(editor.mutate, relation, key, body, "update")

    @app.delete("/records/{relation}/{key:path}")
    def delete(relation: str, key: str, body: RecordChange, request: Request) -> Any:
        guard(request)
        return call(editor.mutate, relation, key, body, "delete")
