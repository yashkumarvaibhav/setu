"""The mediator process (`SETU-0025`). Match review first; federation later.

`SETU-0019` left this port down on purpose: the five wrappers were the P02
demo, and a mediator that only answered `/health` would have pretended the
catalog was a service. This application is the first thing that belongs on
`:7100` — the review API that turns matcher output into a versioned,
human-gated correspondence set (`§8.3`, `C§4.11`).

It holds no database credential (`D-009`). Correspondences arrive from
`match/`; sources are reached, when they are, only through wrapper HTTP.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from common.apitoken import HEADER, TokenUnavailable, api_token, matches
from match.review import queue_document, run_into_store
from match.store import CorrespondenceStore, IncompleteMapping, PairKey, load_store
from mediator.catalog import SourceCatalog
from mediator.demo import DemoBaselineError, restore_demo_mapping_baseline
from mediator.lookup import lookup_vehicle
from mediator.matview import MatViewSilence, document_of, refresh_document, status_of
from mediator.reformulate import NeedsIdentityResolution
from mediator.resolve import SightingEvidence
from mediator.review_queue import ReviewQueue
from mediator.stp import dismiss_queued, file_queued
from mediator.trace import lookup_trace


class StpQueueAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vrn: str = Field(min_length=1)
    sighting_window: str = Field(min_length=1)
    verdict: str | None = None
    actor: str = "operator"


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1)
    source_relation: str = Field(min_length=1)
    source_attribute: str = Field(min_length=1)
    global_relation: str = Field(min_length=1)
    global_attribute: str = Field(min_length=1)
    actor: str = "operator"
    note: str | None = None
    new_global_relation: str | None = None
    new_global_attribute: str | None = None

    def key(self) -> PairKey:
        return (
            self.source_id,
            self.source_relation,
            self.source_attribute,
            self.global_relation,
            self.global_attribute,
        )


class MatViewRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["incremental", "rebuild", "demo-rebuild"] = "incremental"


def _json(payload: Any, status: int = 200) -> Response:
    return Response(
        content=json.dumps(payload, indent=2, ensure_ascii=True) + "\n",
        media_type="application/json",
        status_code=status,
    )


def create_app(
    app_root: Path,
    *,
    store: CorrespondenceStore | None = None,
    autorun: bool = True,
    require_token: bool | None = None,
) -> FastAPI:
    held = store if store is not None else load_store(app_root)
    app = FastAPI(
        title="Setu mediator",
        description="Match review API (`§8.3`, `§19.4`). No database credentials.",
        version="1",
    )
    app.state.store = held
    app.state.app_root = app_root
    app.state.autorun = autorun
    app.state.matview_lock = threading.Lock()

    def guard(request: Request) -> None:
        """Every mutating route passes through here (`common.apitoken`).

        Reads are deliberately left open — they are loopback-only, and the trace,
        queue and match screens *are* the demonstration. Writes are not: filing a
        case changes what the Ministry holds.

        With `require_token=None` the gate switches itself on exactly when the
        install has an operator secret to derive from. That is not a fail-open
        default: an install with no `.env` cannot `provision`, `seed` or `up`
        either (`D-041`), so there is no configured system in which writes are
        unguarded — only unconfigured ones, and those hold no data to protect.
        """
        if require_token is False:
            return
        try:
            expected = api_token(app.state.app_root)
        except TokenUnavailable as exc:
            if require_token is None:
                return
            raise HTTPException(
                status_code=503,
                detail=(
                    f"This mediator cannot authenticate writes: {exc}. Reads are "
                    "unaffected."
                ),
            ) from exc
        if not matches(request.headers.get(HEADER), expected):
            raise HTTPException(
                status_code=401,
                detail=(
                    f"{HEADER} missing or wrong. State-changing mediator routes are "
                    "operator-only; the GUI sends this header for you."
                ),
            )

    @app.exception_handler(IncompleteMapping)
    async def incomplete_mapping(_request: Request, exc: IncompleteMapping) -> Response:
        return _json(
            {
                "detail": (
                    f"Mapping review incomplete. {exc}. "
                    "Open Schema match review to approve the required mappings."
                ),
                "relation": exc.relation,
                "unmapped": list(exc.unmapped),
            },
            status=409,
        )

    @app.exception_handler(NeedsIdentityResolution)
    async def needs_identity(
        _request: Request, exc: NeedsIdentityResolution
    ) -> Response:
        """A plate `§10.2` cannot invert is a bad request, never a server fault.

        `§12.1` stage 1 rescues the damaged-but-recognisable ones before this is
        reached (`D-012`), so anything arriving here is a string no blocking key
        fits. Returning 500 would file it under "a source broke", which is exactly
        the conflation `§14.2` forbids.
        """
        return _json(
            {
                "detail": (
                    f"{exc}. This is a malformed plate, not a failed registry."
                ),
                "kind": "malformed",
            },
            status=400,
        )

    @app.get("/health")
    def health() -> JSONResponse:
        return JSONResponse({"status": "HEALTHY", "source_id": "mediator"})

    @app.get("/lookup")
    def lookup(vrn: str = "", body_type: str = "", jurisdiction: str = "") -> Response:
        """Q1 search document for the GUI. Silence is not emptiness (`§14.2`).

        `body_type` and `jurisdiction` are what the camera reported alongside the
        characters. They are optional, and they matter only when the plate itself is
        damaged: `§12.1` will not accept a repaired plate on closeness alone, so a
        caller that has corroborating evidence must hand it over to get an answer.
        """
        plate = vrn.strip()
        if not plate:
            raise HTTPException(status_code=400, detail="vrn is required")
        seen = body_type.strip()
        where = jurisdiction.strip()
        sighting = (
            SightingEvidence(body_type=seen or None, jurisdiction=where or None)
            if (seen or where)
            else None
        )
        return _json(
            lookup_vehicle(app.state.app_root, plate, store=held, sighting=sighting)
        )

    @app.get("/trace")
    def trace(query: str = "Q1", vrn: str = "") -> Response:
        """Federation trace document for the GUI (`§19.3`). Not a warehouse dump."""
        label = query.strip() or "Q1"
        plate = vrn.strip()
        try:
            document = lookup_trace(
                app.state.app_root,
                query_label=label,
                vrn=plate,
                store=held,
            )
        except IncompleteMapping:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _json(document)

    @app.get("/stp/queue")
    def stp_queue() -> Response:
        """Vehicles the §17.1 table refused to auto-file (`§17.2`)."""
        return _json(ReviewQueue(app.state.app_root).as_document())

    @app.post("/stp/file")
    def stp_file(body: StpQueueAction, request: Request) -> Response:
        """Operator files a queued item through the morth wrapper (`§17.2`)."""
        guard(request)
        try:
            result = file_queued(
                app.state.app_root,
                vrn=body.vrn,
                sighting_window=body.sighting_window,
                verdict=body.verdict,
                actor=body.actor,
                catalog=SourceCatalog.from_app(app.state.app_root),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _json(result.as_dict())

    @app.post("/stp/dismiss")
    def stp_dismiss(body: StpQueueAction, request: Request) -> Response:
        """Operator dismisses a queued item. Nothing is written to MoRTH."""
        guard(request)
        try:
            result = dismiss_queued(
                app.state.app_root,
                vrn=body.vrn,
                sighting_window=body.sighting_window,
                verdict=body.verdict,
                actor=body.actor,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _json(result.as_dict())

    @app.get("/matview")
    def matview() -> Response:
        """Counts-only hot view (`§18`). The 360 path does not read this."""
        return _json(document_of(app.state.app_root))

    @app.get("/matview/status")
    def matview_status() -> Response:
        """High-water mark and lag (`§18.3`)."""
        return _json(status_of(app.state.app_root).as_dict())

    @app.post("/matview/refresh")
    def matview_refresh(body: MatViewRefreshRequest, request: Request) -> Response:
        """Maintain the counts view; silence never becomes an empty table.

        Guarded like every other write, and `demo-rebuild` especially: it rewrites
        the whole correspondence ledger, which is the most consequential state this
        process owns.
        """
        guard(request)
        try:
            with app.state.matview_lock:
                baseline = None
                if body.mode == "demo-rebuild":
                    baseline = restore_demo_mapping_baseline(app.state.app_root, held)
                document = refresh_document(
                    app.state.app_root,
                    rebuild=body.mode in {"rebuild", "demo-rebuild"},
                )
        except MatViewSilence as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except DemoBaselineError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if baseline is not None:
            document["demo_baseline"] = baseline.as_dict()
        return _json(document)

    @app.get("/")
    def index() -> PlainTextResponse:
        return PlainTextResponse(
            "Setu mediator. Operations: /health /lookup /trace /stp/queue "
            "/stp/file /stp/dismiss /matview /matview/status /matview/refresh "
            "/match/queue /match/run /match/accept /match/reject /match/edit "
            "/match/accepted /match/completeness /match/versions\n"
        )

    @app.get("/match/queue")
    def queue() -> Response:
        if app.state.autorun and not held.all():
            run_into_store(app_root, held)
        return _json(queue_document(held))

    @app.post("/match/run")
    def run(request: Request) -> Response:
        guard(request)
        diff = run_into_store(app_root, held)
        return _json({"diff": diff.to_dict(), "queue": queue_document(held)})

    @app.post("/match/accept")
    def accept(body: ReviewRequest, request: Request) -> Response:
        guard(request)
        try:
            item = held.accept(body.key(), body.actor)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _json(item.to_dict())

    @app.post("/match/reject")
    def reject(body: ReviewRequest, request: Request) -> Response:
        guard(request)
        try:
            item = held.reject(body.key(), body.actor)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _json(item.to_dict())

    @app.post("/match/edit")
    def edit(body: ReviewRequest, request: Request) -> Response:
        guard(request)
        try:
            item = held.edit(
                body.key(),
                body.actor,
                global_relation=body.new_global_relation,
                global_attribute=body.new_global_attribute,
                note=body.note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _json(item.to_dict())

    @app.get("/match/accepted")
    def accepted() -> Response:
        current = held.accepted_set()
        return _json(current.to_dict())

    @app.get("/match/completeness")
    def completeness() -> Response:
        return _json(held.completeness().to_dict())

    @app.get("/match/versions")
    def versions() -> Response:
        return _json({"head": held.accepted_set().content_hash, "versions": list(held.versions())})

    @app.get("/match/diff")
    def diff() -> Response:
        last = held.last_diff()
        return _json({"diff": None if last is None else last.to_dict()})

    return app
