"""The wrapper application, shared by all five sources (`SETU-0012`, `§4.7`, `D-003`).

Every wrapper is this application over a different :class:`WrapperSource` and a different
serializer. `SETU-0013`..`SETU-0017` supply the source; nothing after this task rewrites
the HTTP layer, which is what makes "a wrapper can be rewritten, or its engine swapped,
without the mediator changing" (`§4.7`) true of the wrappers too.

Five operations, and the shape of each is fixed here:

    GET /descriptor    what this source is       — feeds §8 matching and §16.3 drift
    GET /profile       what this source holds    — feeds the instance signal in §8.3
    GET /query         a bounded restriction     — §10.4, predicates and never SQL
    GET /candidates    bounded identity lookup   — D-012, separate on purpose
    GET /health        liveness and the store    — §4.7, §16

Every response carries the source id, the schema version and the server timestamp
(`§15`, `§16.3`), in headers for all three formats and in the body for the two that nest.

`/health` is the one operation that always answers JSON (`D-024`). Its consumers are
operator tools — `bin/setu status`, `bin/check`, `§16`'s liveness probe — and a fleet
monitor that has to parse three formats is a monitor that fails when things are already
failing. `D-003`'s wire-format heterogeneity lives on the four data operations.

**Errors are answers.** A rejected request gets a message naming what would have been
accepted, in the caller's own wire format. A wrapper whose CSV client receives a JSON
error has failed the one client that cannot parse JSON, and a wrapper that answers a
malformed predicate with an empty result has told the mediator that the source holds
nothing — which is `§14.2`'s confusion arriving through the error path (`D-007`).

The status codes are chosen so the mediator can tell those apart without parsing prose:

    400  the request was wrong          — the mediator asked badly; not evidence of anything
    404  no such relation or source     — likewise
    501  this source cannot do that     — NOT_SUPPORTED, D-012; not "no candidates"
    503  the store is unreachable       — §16.1; the wrapper is up, the source is not

None of those is ever a 200 with an empty body, because a 200 with an empty body is
exactly what "this source holds no record" looks like.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from fastapi import FastAPI, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError
from starlette.middleware.gzip import GZipMiddleware

from common.context import (
    DEFAULT_HOPS,
    DEFAULT_MIN_SCORE,
    DEFAULT_ROW_CAP,
    ContextRequest,
    ContextResponse,
)
from common.model import ContractModel
from common.query import CandidateRequest
from common.vocabulary import WireFormat

from .predicates import PredicateError, parse_query
from .serialize import SERIALIZERS, Envelope, Serializer
from .source import (
    OperationNotSupported,
    SourceUnavailable,
    UnknownRelation,
    WrapperSource,
)

HEADER_MATCHED_ROWS = "X-Setu-Matched-Rows"
HEADER_TRUNCATED = "X-Setu-Truncated"
HEADER_K_CAP = "X-Setu-K-Cap"

CODE_BAD_REQUEST = "BAD_REQUEST"
CODE_UNKNOWN_RELATION = "UNKNOWN_RELATION"
CODE_NOT_SUPPORTED = "NOT_SUPPORTED"
CODE_SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"


def create_app(
    source: WrapperSource,
    wire_format: WireFormat,
    *,
    now: Callable[[], datetime] | None = None,
) -> FastAPI:
    """One source plus one wire format, as a FastAPI application."""
    serializer = SERIALIZERS[wire_format]
    clock = now if now is not None else (lambda: datetime.now(UTC))
    app = FastAPI(
        title=f"Setu wrapper — {source.source_id}",
        description=(
            f"§4.7 wrapper for the {source.source_id} source, speaking "
            f"{wire_format.value}. Predicates only; no SQL surface (§10.4)."
        ),
        version="1",
    )

    # Snapshot evidence crosses the LAN on every search; compress without caching.
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=1)

    def envelope() -> Envelope:
        return Envelope(
            source_id=source.source_id,
            schema_version=source.descriptor().schema_version,
            server_time=clock().isoformat(),
        )

    def ok(payload: ContractModel, extra: dict[str, str] | None = None) -> Response:
        env = envelope()
        return Response(
            content=serializer.render(env, payload),
            media_type=serializer.media_type,
            headers={**env.headers(), **(extra or {})},
        )

    def fail(code: str, message: str, status: int) -> Response:
        env = envelope()
        return Response(
            content=serializer.render_error(env, code, message),
            media_type=serializer.media_type,
            status_code=status,
            headers=env.headers(),
        )

    if source.source_id == "anpr":
        from wrappers.anpr_edit import add_routes
        from wrappers.anpr_images import add_routes as image_routes
        image_routes(app, source)
        add_routes(app, source)

    if source.source_id in {'rto', 'insurance'}:
        from sources.editor import Editor
        from wrappers.insurance import InsuranceSource
        from wrappers.native_edit import add_routes as native_routes
        from wrappers.rto import RtoSource
        assert isinstance(source, RtoSource | InsuranceSource)
        native_routes(app, source, Editor(source.descriptor(), source._open,
                                          'pg' if source.source_id == 'rto' else 'maria'))

    if source.source_id == "theft":
        from sources.editor import Editor
        from wrappers.native_edit import add_routes as native_routes
        from wrappers.theft import TheftSource

        assert isinstance(source, TheftSource)
        native_routes(
            app,
            source,
            Editor(source.descriptor(), source.edit_connection, "sqlite"),
            initialize=source.database.is_file(),
        )

    if source.source_id == "morth":
        from wrappers.morth import MorthSource
        from wrappers.morth_edit import MorthEditor
        from wrappers.native_edit import add_routes as native_routes

        assert isinstance(source, MorthSource)
        native_routes(app, source, MorthEditor(source), initialize=False)

    if hasattr(source, "records"):
        @app.get("/records")
        def records() -> Response:
            try:
                snapshot = source.records()
            except SourceUnavailable:
                return fail(CODE_SOURCE_UNAVAILABLE, "source store unavailable", 503)
            return Response(content=snapshot.model_dump_json(), media_type="application/json")

    @app.get("/descriptor")
    def descriptor() -> Response:
        return ok(source.descriptor())

    @app.get("/profile")
    def profile() -> Response:
        try:
            return ok(source.profile())
        except SourceUnavailable as exc:
            return fail(CODE_SOURCE_UNAVAILABLE, str(exc), 503)

    @app.get("/query")
    def query(request: Request) -> Response:
        params = _multi_params(request)
        try:
            parsed = parse_query(source.descriptor(), params)
        except PredicateError as exc:
            return fail(CODE_BAD_REQUEST, str(exc), 400)
        try:
            answer = source.query(parsed)
        except UnknownRelation as exc:
            return fail(CODE_UNKNOWN_RELATION, str(exc), 404)
        except SourceUnavailable as exc:
            return fail(CODE_SOURCE_UNAVAILABLE, str(exc), 503)
        # CSV bodies are rows and nothing else, so completeness travels in headers for
        # every format rather than only for the two that can nest it (`§16.2`).
        return ok(
            answer,
            {
                HEADER_MATCHED_ROWS: str(answer.matched_row_count),
                HEADER_TRUNCATED: "true" if answer.truncated else "false",
            },
        )

    @app.get("/candidates")
    def candidates(request: Request) -> Response:
        params = _multi_params(request)
        unexpected = sorted(set(params) - {"plate_length", "state_code"})
        if unexpected:
            return fail(
                CODE_BAD_REQUEST,
                f"unexpected parameter(s) {unexpected}. /candidates takes plate_length and "
                f"state_code only — it is a bounded block, not a query surface (D-012). "
                f"k is the wrapper's cap and is deliberately not a parameter.",
                400,
            )
        try:
            parsed = CandidateRequest(
                plate_length=int(params.get("plate_length", ["-1"])[0]),
                state_code=params.get("state_code", [""])[0],
            )
        except (ValueError, TypeError) as exc:
            return fail(
                CODE_BAD_REQUEST,
                f"plate_length must be a positive integer and state_code two uppercase "
                f"letters: {exc}",
                400,
            )
        try:
            answer = source.candidates(parsed)
        except OperationNotSupported as exc:
            # 501, not an empty 200. A source that cannot be asked has not told us there
            # are no candidates (`§14.2`, `D-012`).
            return fail(CODE_NOT_SUPPORTED, str(exc), 501)
        except SourceUnavailable as exc:
            return fail(CODE_SOURCE_UNAVAILABLE, str(exc), 503)
        return ok(
            answer,
            {
                HEADER_K_CAP: str(answer.k_cap),
                HEADER_TRUNCATED: "true" if answer.truncated else "false",
            },
        )

    if hasattr(source, "context"):
        context_source: ContextCapable = source  # type: ignore[assignment]

        @app.get("/context")
        def context(request: Request) -> Response:
            """Part C: this source's own PK/FK neighbourhood of the query (`common.context`).

            JSON on every wrapper, like `/health` and `/records`: the response nests rows,
            edges and entities, which a CSV body cannot carry, and it is read by the mediator
            and operator tools rather than being one of the four federated data operations.
            """
            params = _multi_params(request)
            unexpected = sorted(set(params) - CONTEXT_PARAMETERS)
            if unexpected:
                return _json_error(
                    CODE_BAD_REQUEST,
                    f"unexpected parameter(s) {unexpected}. /context takes "
                    f"{sorted(CONTEXT_PARAMETERS)} only — it is a bounded neighbourhood "
                    f"walk, not a query surface (§10.4).",
                    400,
                    envelope(),
                )
            try:
                parsed = _context_request(params)
            except ValidationError as exc:
                reasons = "; ".join(
                    str(error["msg"]).removeprefix("Value error, ")
                    for error in exc.errors(include_url=False)
                )
                return _json_error(
                    CODE_BAD_REQUEST, f"invalid context request: {reasons}", 400, envelope()
                )
            except (ValueError, TypeError) as exc:
                return _json_error(
                    CODE_BAD_REQUEST, f"invalid context request: {exc}", 400, envelope()
                )
            try:
                answer = context_source.context(parsed)
            except UnknownRelation as exc:
                return _json_error(CODE_UNKNOWN_RELATION, str(exc), 404, envelope())
            except SourceUnavailable as exc:
                # 503, never an empty context: silence is not "no neighbourhood" (§14.2).
                return _json_error(CODE_SOURCE_UNAVAILABLE, str(exc), 503, envelope())
            return Response(
                content=answer.model_dump_json(),
                media_type="application/json",
                headers=envelope().headers(),
            )

    @app.get("/health")
    def health() -> Response:
        """Always JSON, whatever this source's wire format is (`D-024`).

        Its consumers are `bin/setu status`, `bin/check`'s assertion that a wrapper owns
        the store it is supposed to own, and `§16`'s liveness probe — operator tools that
        must read all five wrappers the same way. `D-003`'s heterogeneity is demonstrated
        on the four federated data operations, which is where it is actually about
        communication between sources.

        The body is a bare `HealthResponse`, not the envelope: it already carries source
        id, schema version and server time, and the `X-Setu-*` headers go out regardless.
        """
        env = envelope()
        return Response(
            content=source.health().model_dump_json(indent=2),
            media_type="application/json",
            headers=env.headers(),
        )

    @app.get("/")
    def index() -> PlainTextResponse:
        return PlainTextResponse(
            f"{source.source_id} wrapper ({wire_format.value}). "
            "Operations: /descriptor /profile /query /candidates /health\n"
        )

    return app


CONTEXT_PARAMETERS = frozenset({"key", "term", "hops", "cap", "floor"})


class ContextCapable(Protocol):
    """A source that can answer `GET /context` (every real wrapper; a test double may not)."""

    def context(self, request: ContextRequest) -> ContextResponse: ...


def _once(params: dict[str, list[str]], name: str) -> str | None:
    values = params.get(name)
    if values is None:
        return None
    if len(values) != 1:
        raise ValueError(f"{name} may be given once")
    return values[0]


def _context_request(params: dict[str, list[str]]) -> ContextRequest:
    """The request, with its optional bounds. A repeated or non-numeric one is rejected."""
    hops, cap, floor = _once(params, "hops"), _once(params, "cap"), _once(params, "floor")
    return ContextRequest(
        keys=tuple(params.get("key", ())),
        terms=tuple(term.lower() for term in params.get("term", ())),
        max_hops=int(hops) if hops is not None else DEFAULT_HOPS,
        row_cap=int(cap) if cap is not None else DEFAULT_ROW_CAP,
        min_score=float(floor) if floor is not None else DEFAULT_MIN_SCORE,
    )


def _json_error(code: str, message: str, status: int, env: Envelope) -> Response:
    body = json.dumps({"code": code, "message": message, "source_id": env.source_id})
    return Response(
        content=body,
        media_type="application/json",
        status_code=status,
        headers=env.headers(),
    )


def _multi_params(request: Request) -> dict[str, list[str]]:
    """Every value for every key.

    ``request.query_params`` is a mapping that keeps only the last value for a repeated
    key. Reading it that way would make ``?fuel=PETROL&fuel=DIESEL`` silently mean
    ``fuel=DIESEL`` — a restriction the caller did not ask for, returning rows that look
    right. The parser rejects repeats; it can only do that if it can see them.
    """
    params: dict[str, list[str]] = {}
    for key, value in request.query_params.multi_items():
        params.setdefault(key, []).append(value)
    return params


__all__ = [
    "CODE_BAD_REQUEST",
    "CODE_NOT_SUPPORTED",
    "CODE_SOURCE_UNAVAILABLE",
    "CODE_UNKNOWN_RELATION",
    "HEADER_K_CAP",
    "HEADER_MATCHED_ROWS",
    "HEADER_TRUNCATED",
    "Serializer",
    "create_app",
]
