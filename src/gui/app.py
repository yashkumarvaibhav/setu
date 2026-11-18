"""The GUI process (`SETU-0038` to `SETU-0045`, `§19`, `§19.6`).

This application is the public landing page, the operator login, search,
Vehicle 360, the federation trace, schema match review, and the enforcement
dashboard. Brand-kit tokens, both themes, skip-link, focus rings, and the
shared components that keep `§14.2` visible — empty and unavailable are
different templates, not two captions on one box. A single shared operator
account gates the tool (`D-040`); there is no signup.

It holds no database credential. Lookup, trace, the match queue, the hot view
and the STP queue reach the mediator over HTTP (`ARCHITECTURE.md`); this
module does not import `mediator`, `sources`, or a driver. The 360 path does
not call `/matview`.
"""

from __future__ import annotations

import hashlib
import subprocess
import tomllib
from collections.abc import Awaitable, Callable
from datetime import date
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, urlencode

import httpx
from fastapi import FastAPI, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from common.apitoken import HEADER, TokenUnavailable, api_token
from gui import context_view, dashboard_view, review_view, trace_view, vehicle_view
from gui.auth import (
    COOKIE_NAME,
    DEFAULT_DESTINATION,
    SESSION_MAX_AGE,
    OperatorAuth,
    is_public_path,
    safe_next,
)
from gui.plate import MALFORMED_MESSAGE, parse_plate
from gui.search_view import (
    context_from_document,
    idle_context,
    malformed_context,
    unavailable_context,
)

PACKAGE = Path(__file__).resolve().parent
STATIC = PACKAGE / "static"
TEMPLATES = PACKAGE / "templates"
APP_ROOT = PACKAGE.parents[1]
LookupFn = Callable[[str], dict[str, Any]]
TraceFn = Callable[[str, str], dict[str, Any]]
ContextFn = Callable[[str], dict[str, Any]]
QueueFn = Callable[[], dict[str, Any]]
MatchActionFn = Callable[[str, dict[str, Any]], dict[str, Any]]
MatchRunFn = Callable[[], dict[str, Any]]
MatviewFn = Callable[[], dict[str, Any]]
MatviewRefreshFn = Callable[[str], dict[str, Any]]
StpQueueFn = Callable[[], dict[str, Any]]
StpActionFn = Callable[[str, dict[str, Any]], dict[str, Any]]
DemoResetFn = Callable[[], str]


class MediatorUnreachable(Exception):
    """The GUI asked the mediator and got no usable search document."""


class DemoResetError(RuntimeError):
    """The existing deterministic seed command did not complete."""


def static_versions(static_root: Path = STATIC) -> dict[str, str]:
    """Content hash per static asset, computed once at process start.

    The deployed site sits behind a CDN that caches `/static/*` for hours.
    Without a version in the URL, a deploy pairs new HTML with whatever
    stylesheet the edge still holds — which is how `/shell` shipped a
    redesign and the public site kept rendering it with the old CSS.
    """
    versions: dict[str, str] = {}
    for path in static_root.rglob("*"):
        if not path.is_file():
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:10]
        versions[path.relative_to(static_root).as_posix()] = digest
    return versions


def mediator_base_url(app_root: Path = APP_ROOT) -> str:
    path = app_root / "config" / "services.toml"
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    bind = raw.get("bind", "127.0.0.1")
    if not isinstance(bind, str):
        bind = "127.0.0.1"
    services = raw.get("services")
    if not isinstance(services, dict):
        raise RuntimeError(f"{path}: services table missing")
    mediator = services.get("mediator")
    if not isinstance(mediator, dict):
        raise RuntimeError(f"{path}: mediator service missing")
    port = mediator.get("port")
    if not isinstance(port, int):
        raise RuntimeError(f"{path}: mediator port missing")
    return f"http://{bind}:{port}"


def http_lookup(canon: str, *, base_url: str) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=30.0) as client:
            response = client.get(f"{base_url}/lookup", params={"vrn": canon})
            if response.status_code == 409:
                return {
                    "kind": "mapping_review",
                    "canonical": canon,
                    "message": _http_detail(response),
                }
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise MediatorUnreachable(
            "Setu could not reach the registry service. No empty result was inferred."
        ) from exc
    return _response_object(response, "The search response")


def http_trace(query: str, vrn: str, *, base_url: str) -> dict[str, Any]:
    params: dict[str, str] = {"query": query}
    if vrn:
        params["vrn"] = vrn
    try:
        with httpx.Client(timeout=30.0) as client:
            response = client.get(f"{base_url}/trace", params=params)
            if response.status_code == 409:
                return {
                    "kind": "mapping_review",
                    "canonical": vrn,
                    "query": {"label": query},
                    "message": _http_detail(response),
                }
            if response.status_code == 400:
                raise ValueError(_http_detail(response))
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise MediatorUnreachable(
            "Setu could not load the trace. No empty plan was inferred."
        ) from exc
    return _response_object(response, "The trace response")


def http_context(q: str, *, base_url: str) -> dict[str, Any]:
    """Part C: the mediator's context document for one query line."""
    try:
        with httpx.Client(timeout=60.0) as client:
            response = client.get(f"{base_url}/context", params={"q": q})
            if response.status_code == 400:
                raise ValueError(_http_detail(response))
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise MediatorUnreachable(
            "Setu could not reach the registry service. No empty context was inferred."
        ) from exc
    return _response_object(response, "The context response")


def _http_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text or "The trace request was refused."
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, str) and detail:
            return detail
    return "The trace request was refused."


def _response_object(response: httpx.Response, label: str) -> dict[str, Any]:
    """Decode one mediator response without letting malformed JSON cross the GUI boundary."""
    try:
        payload = response.json()
    except ValueError as exc:
        raise MediatorUnreachable(f"{label} was not valid JSON.") from exc
    if not isinstance(payload, dict):
        raise MediatorUnreachable(f"{label} was not an object.")
    return payload


def http_queue(*, base_url: str) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=30.0) as client:
            response = client.get(f"{base_url}/match/queue")
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise MediatorUnreachable(
            "Setu could not load the match queue. No empty queue was inferred."
        ) from exc
    return _response_object(response, "The match queue response")


def _write_headers() -> dict[str, str]:
    """Header the mediator's state-changing routes require (`common.apitoken`).

    Derived, not stored: the GUI already reads the operator secret to sign its own
    cookies, so there is no second secret to distribute or keep in step. An install
    without one gets an empty mapping and the mediator's own gate decides — which,
    on an unconfigured install, is to refuse writes until credentials are restored.
    """
    try:
        return {HEADER: api_token(APP_ROOT)}
    except TokenUnavailable:
        return {}


def http_match_action(verb: str, body: dict[str, Any], *, base_url: str) -> dict[str, Any]:
    path = {"accept": "/match/accept", "reject": "/match/reject", "edit": "/match/edit"}[verb]
    try:
        with httpx.Client(timeout=15.0) as client:
            response = client.post(
                f"{base_url}{path}", json=body, headers=_write_headers()
            )
            if response.status_code == 400:
                raise ValueError(_http_detail(response))
            if response.status_code == 404:
                raise KeyError(_http_detail(response))
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise MediatorUnreachable(
            "Setu could not record the review decision. The queue was not changed."
        ) from exc
    return _response_object(response, "The review response")


def http_match_run(*, base_url: str) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=120.0) as client:
            response = client.post(f"{base_url}/match/run", headers=_write_headers())
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise MediatorUnreachable(
            "Setu could not re-run the matcher. Existing decisions were kept."
        ) from exc
    return _response_object(response, "The matcher re-run")


def http_matview(*, base_url: str) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=15.0) as client:
            response = client.get(f"{base_url}/matview")
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise MediatorUnreachable(
            "Setu could not load the count summary. This does not mean zero uninsured."
        ) from exc
    return _response_object(response, "The count summary")


def http_matview_refresh(mode: str, *, base_url: str) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=120.0) as client:
            response = client.post(
                f"{base_url}/matview/refresh", json={"mode": mode}, headers=_write_headers()
            )
            if response.status_code == 409:
                raise ValueError(_http_detail(response))
            if response.status_code == 503:
                raise MediatorUnreachable(_http_detail(response))
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise MediatorUnreachable(
            "Setu could not refresh the dashboard counts. Existing counts were kept."
        ) from exc
    return _response_object(response, "The refreshed count summary")


def reset_demo_data(*, app_root: Path = APP_ROOT) -> str:
    """Use the established five-loader seed path; never open a source store here."""
    command = app_root / "bin" / "setu"
    try:
        result = subprocess.run(
            [str(command), "seed"],
            cwd=app_root,
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise DemoResetError(
            "The synthetic-data reset timed out. Check all five source services before retrying."
        ) from exc
    except OSError as exc:
        raise DemoResetError(
            "The synthetic-data reset could not start. Check the Setu installation."
        ) from exc
    if result.returncode != 0:
        raise DemoResetError(
            "Reset did not complete. One or more source stores may already have been replaced; "
            "check all five source services before retrying."
        )
    return result.stdout.strip()


def http_stp_queue(*, base_url: str) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=15.0) as client:
            response = client.get(f"{base_url}/stp/queue")
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise MediatorUnreachable(
            "Setu could not load the review queue. No empty queue was inferred."
        ) from exc
    return _response_object(response, "The review queue")


def http_stp_action(verb: str, body: dict[str, Any], *, base_url: str) -> dict[str, Any]:
    path = {"file": "/stp/file", "dismiss": "/stp/dismiss"}[verb]
    try:
        with httpx.Client(timeout=30.0) as client:
            response = client.post(
                f"{base_url}{path}", json=body, headers=_write_headers()
            )
            if response.status_code == 400:
                raise ValueError(_http_detail(response))
            if response.status_code == 404:
                raise KeyError(_http_detail(response))
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise MediatorUnreachable(
            "Setu could not record the case decision. The queue was not changed."
        ) from exc
    return _response_object(response, "The case action response")


def _signed_in(request: Request) -> dict[str, bool]:
    return {"signed_in": bool(getattr(request.state, "operator", None))}


def create_app(
    *,
    lookup: LookupFn | None = None,
    trace: TraceFn | None = None,
    context: ContextFn | None = None,
    queue: QueueFn | None = None,
    match_action: MatchActionFn | None = None,
    match_run: MatchRunFn | None = None,
    matview: MatviewFn | None = None,
    matview_refresh: MatviewRefreshFn | None = None,
    stp_queue: StpQueueFn | None = None,
    stp_action: StpActionFn | None = None,
    demo_reset: DemoResetFn | None = None,
    mediator_url: str | None = None,
    require_login: bool = True,
    operator_auth: OperatorAuth | None = None,
    part_b_exchange: Callable[[str, str, dict[str, Any] | None], dict[str, Any]] | None = None,
    app_root: Path = APP_ROOT,
) -> FastAPI:
    templates = Jinja2Templates(
        directory=str(TEMPLATES),
        context_processors=[_signed_in],
    )
    versions = static_versions()
    gate = (
        operator_auth
        if operator_auth is not None
        else (
            OperatorAuth.from_env(require_login=True)
            if require_login
            else OperatorAuth.disabled()
        )
    )

    def static_url(name: str) -> str:
        version = versions.get(name)
        return f"/static/{name}?v={version}" if version else f"/static/{name}"

    templates.env.globals["static_url"] = static_url
    app = FastAPI(
        title="Setu",
        description="Operator GUI. No database credentials; sources via the mediator.",
        version="1",
    )
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

    @app.middleware("http")
    async def operator_gate(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        operator = gate.read(request.cookies.get(COOKIE_NAME))
        request.state.operator = operator
        if not gate.require_login or is_public_path(request.url.path):
            return await call_next(request)
        if operator:
            return await call_next(request)
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "Sign in is required."}, status_code=401)
        target = request.url.path
        if request.url.query:
            target = f"{target}?{request.url.query}"
        nxt = quote(target, safe="/?&=")
        return RedirectResponse(f"/login?next={nxt}", status_code=303)

    @app.middleware("http")
    async def static_cache_control(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            if request.query_params.get("v"):
                # Versioned URL: content change means URL change, so cache hard.
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                response.headers["Cache-Control"] = "public, max-age=300, must-revalidate"
        return response
    base = mediator_url if mediator_url is not None else mediator_base_url()
    held: LookupFn = lookup if lookup is not None else (
        lambda canon: http_lookup(canon, base_url=base)
    )
    held_trace: TraceFn = trace if trace is not None else (
        lambda query, vrn: http_trace(query, vrn, base_url=base)
    )
    held_context: ContextFn = context if context is not None else (
        lambda q: http_context(q, base_url=base)
    )
    held_queue: QueueFn = queue if queue is not None else (
        lambda: http_queue(base_url=base)
    )
    held_action: MatchActionFn = match_action if match_action is not None else (
        lambda verb, body: http_match_action(verb, body, base_url=base)
    )
    held_run: MatchRunFn = match_run if match_run is not None else (
        lambda: http_match_run(base_url=base)
    )
    held_matview: MatviewFn = matview if matview is not None else (
        lambda: http_matview(base_url=base)
    )
    held_matview_refresh: MatviewRefreshFn = (
        matview_refresh
        if matview_refresh is not None
        else lambda mode: http_matview_refresh(mode, base_url=base)
    )
    held_stp_queue: StpQueueFn = stp_queue if stp_queue is not None else (
        lambda: http_stp_queue(base_url=base)
    )
    held_stp_action: StpActionFn = stp_action if stp_action is not None else (
        lambda verb, body: http_stp_action(verb, body, base_url=base)
    )
    held_demo_reset: DemoResetFn = (
        demo_reset if demo_reset is not None else reset_demo_data
    )

    from gui.part_b import install
    install(app, templates, gate, app_root, base, part_b_exchange)

    @app.get("/health")
    def health() -> JSONResponse:
        return JSONResponse({"status": "HEALTHY", "source_id": "gui"})

    @app.get("/")
    def landing(request: Request) -> Response:
        return templates.TemplateResponse(
            request,
            "landing.html",
            {"page": "landing", "title": "Setu", "shell": "site"},
        )

    @app.get("/home")
    def overview(request: Request) -> Response:
        """The operator's starting point: every screen, by the job it does."""
        return templates.TemplateResponse(
            request,
            "overview.html",
            {"page": "home", "title": "Overview — Setu"},
        )

    @app.get("/search")
    def search(request: Request, q: str = "") -> Response:
        context = _page_context(q, held)
        return templates.TemplateResponse(
            request,
            "home.html",
            context,
            status_code=409 if context.get("state") == "mapping_review" else 200,
        )

    @app.get("/login")
    def login_form(request: Request, next: str = DEFAULT_DESTINATION) -> Response:
        destination = safe_next(next)
        if getattr(request.state, "operator", None):
            return RedirectResponse(destination, status_code=303)
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "page": "login",
                "title": "Log in — Setu",
                "shell": "login",
                "error": "",
                "username": "",
                "next_path": destination,
            },
        )

    @app.post("/login")
    def login_submit(
        request: Request,
        username: Annotated[str, Form()] = "",
        password: Annotated[str, Form()] = "",
        next: Annotated[str, Form()] = DEFAULT_DESTINATION,
    ) -> Response:
        destination = safe_next(next)
        if gate.accepted(username, password):
            response = RedirectResponse(destination, status_code=303)
            response.set_cookie(
                key=COOKIE_NAME,
                value=gate.issue(gate.username),
                httponly=True,
                samesite="lax",
                max_age=SESSION_MAX_AGE,
                path="/",
                secure=request.url.scheme == "https",
            )
            return response
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "page": "login",
                "title": "Log in — Setu",
                "shell": "login",
                "error": (
                    "Those details were not recognised. Check the username "
                    "and password, then try again."
                ),
                "username": username,
                "next_path": destination,
            },
            status_code=401,
        )

    @app.post("/logout")
    def logout() -> Response:
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie(COOKIE_NAME, path="/")
        return response

    @app.get("/api/search")
    def api_search(q: str = "") -> JSONResponse:
        parsed = parse_plate(q)
        if not parsed.well_formed:
            return JSONResponse(
                {
                    "kind": "malformed",
                    "canonical": parsed.canonical,
                    "message": MALFORMED_MESSAGE,
                },
                status_code=400,
            )
        try:
            document = held(parsed.canonical)
        except MediatorUnreachable as exc:
            return JSONResponse(
                {
                    "kind": "unavailable",
                    "canonical": parsed.canonical,
                    "message": str(exc),
                },
                status_code=502,
            )
        return JSONResponse(
            document, status_code=409 if document.get("kind") == "mapping_review" else 200
        )

    @app.get("/vehicle/{vrn}")
    def vehicle(request: Request, vrn: str) -> Response:
        parsed = parse_plate(vrn)
        if not parsed.well_formed:
            return templates.TemplateResponse(
                request,
                "vehicle.html",
                vehicle_view.malformed_vehicle_context(parsed),
                status_code=400,
            )
        try:
            document = held(parsed.canonical)
        except MediatorUnreachable as exc:
            return templates.TemplateResponse(
                request,
                "vehicle.html",
                vehicle_view.unavailable_vehicle_context(parsed.canonical, str(exc)),
                status_code=502,
            )
        context = vehicle_view.context_from_document(
            document, canonical=parsed.canonical
        )
        return templates.TemplateResponse(
            request,
            "vehicle.html",
            context,
            status_code=409 if context.get("kind") == "mapping_review" else 200,
        )

    @app.get("/context")
    def context_page(request: Request, q: str = "") -> Response:
        text = q.strip()
        if not text:
            return templates.TemplateResponse(
                request, "context.html", context_view.idle_context()
            )
        try:
            document = held_context(text)
        except ValueError as exc:
            return templates.TemplateResponse(
                request,
                "context.html",
                context_view.error_context(text, str(exc)),
                status_code=400,
            )
        except MediatorUnreachable as exc:
            return templates.TemplateResponse(
                request,
                "context.html",
                context_view.error_context(text, str(exc), kind="unavailable"),
                status_code=502,
            )
        return templates.TemplateResponse(
            request, "context.html", context_view.context_from_document(text, document)
        )

    @app.get("/trace")
    def trace_named(request: Request, query: str = "", vrn: str = "") -> Response:
        label = query.strip().upper()
        plate = vrn.strip()
        if not label and not plate:
            return templates.TemplateResponse(
                request, "trace.html", trace_view.idle_trace_context()
            )
        if not label:
            label = "Q1"
        return _trace_page(request, templates, held_trace, label, plate)

    @app.get("/trace/{vrn}")
    def trace_vehicle(request: Request, vrn: str, query: str = "Q1") -> Response:
        label = query.strip().upper() or "Q1"
        return _trace_page(request, templates, held_trace, label, vrn)

    @app.get("/review")
    def review(
        request: Request,
        band: str = "",
        correspondence: str = "",
        source: str = "",
        relation: str = "",
        attribute: str = "",
        global_relation: str = "",
        global_attribute: str = "",
        rule: str = "",
        notice: str = "",
        proposed_page: str = "1",
        needs_review_page: str = "1",
        rejected_page: str = "1",
        accepted_page: str = "1",
    ) -> Response:
        return _review_page(
            request,
            templates,
            held_queue,
            {
                "correspondence": correspondence,
                "source": source,
                "relation": relation,
                "attribute": attribute,
                "global_relation": global_relation,
                "global_attribute": global_attribute,
                "rule": rule,
            },
            notice,
            {
                "band": band,
                "proposed_page": proposed_page,
                "needs_review_page": needs_review_page,
                "rejected_page": rejected_page,
                "accepted_page": accepted_page,
            },
        )

    @app.post("/review/accept")
    def review_accept(
        request: Request,
        source_id: Annotated[str, Form()],
        source_relation: Annotated[str, Form()],
        source_attribute: Annotated[str, Form()],
        global_relation: Annotated[str, Form()],
        global_attribute: Annotated[str, Form()],
        actor: Annotated[str, Form()] = "operator",
    ) -> Response:
        body = {
            "source_id": source_id,
            "source_relation": source_relation,
            "source_attribute": source_attribute,
            "global_relation": global_relation,
            "global_attribute": global_attribute,
            "actor": actor or "operator",
        }
        return _review_action(request, templates, held_action, "accept", body)

    @app.post("/review/reject")
    def review_reject(
        request: Request,
        source_id: Annotated[str, Form()],
        source_relation: Annotated[str, Form()],
        source_attribute: Annotated[str, Form()],
        global_relation: Annotated[str, Form()],
        global_attribute: Annotated[str, Form()],
        actor: Annotated[str, Form()] = "operator",
    ) -> Response:
        body = {
            "source_id": source_id,
            "source_relation": source_relation,
            "source_attribute": source_attribute,
            "global_relation": global_relation,
            "global_attribute": global_attribute,
            "actor": actor or "operator",
        }
        return _review_action(request, templates, held_action, "reject", body)

    @app.post("/review/edit")
    def review_edit(
        request: Request,
        source_id: Annotated[str, Form()],
        source_relation: Annotated[str, Form()],
        source_attribute: Annotated[str, Form()],
        global_relation: Annotated[str, Form()],
        global_attribute: Annotated[str, Form()],
        actor: Annotated[str, Form()] = "operator",
        new_global_relation: Annotated[str, Form()] = "",
        new_global_attribute: Annotated[str, Form()] = "",
        note: Annotated[str, Form()] = "",
    ) -> Response:
        body: dict[str, Any] = {
            "source_id": source_id,
            "source_relation": source_relation,
            "source_attribute": source_attribute,
            "global_relation": global_relation,
            "global_attribute": global_attribute,
            "actor": actor or "operator",
        }
        if new_global_relation:
            body["new_global_relation"] = new_global_relation
        if new_global_attribute:
            body["new_global_attribute"] = new_global_attribute
        if note:
            body["note"] = note
        return _review_action(request, templates, held_action, "edit", body)

    @app.post("/review/run")
    def review_run(request: Request) -> Response:
        try:
            held_run()
        except MediatorUnreachable as exc:
            return templates.TemplateResponse(
                request,
                "review.html",
                review_view.unavailable_review_context(str(exc)),
                status_code=502,
            )
        except ValueError as exc:
            return templates.TemplateResponse(
                request,
                "review.html",
                review_view.error_review_context(str(exc)),
                status_code=400,
            )
        return RedirectResponse("/review?notice=rerun", status_code=303)

    @app.get("/dashboard")
    def dashboard(
        request: Request,
        camera: str = "",
        day_from: str = "",
        day_to: str = "",
        verdict: str = "",
        notice: str = "",
        counts_page: str = "1",
    ) -> Response:
        return _dashboard_page(
            request,
            templates,
            held_matview,
            held_stp_queue,
            {
                "camera": camera,
                "day_from": day_from,
                "day_to": day_to,
                "verdict": verdict,
            },
            notice,
            counts_page=counts_page,
        )

    @app.get("/api/dashboard/evidence")
    def dashboard_evidence(
        vrn: str,
        sighting_window: str,
        verdict: str,
    ) -> JSONResponse:
        try:
            document = held_stp_queue()
        except MediatorUnreachable as exc:
            return JSONResponse(
                {"kind": "unavailable", "message": str(exc)}, status_code=502
            )
        raw_items = document.get("items")
        items = raw_items if isinstance(raw_items, list) else []
        for item in items:
            if not isinstance(item, dict):
                continue
            if (
                str(item.get("vrn") or "") == vrn
                and str(item.get("sighting_window") or "") == sighting_window
                and str(item.get("verdict") or "") == verdict
            ):
                evidence = item.get("evidence")
                if isinstance(evidence, dict):
                    return JSONResponse(evidence)
                return JSONResponse(
                    {
                        "kind": "error",
                        "message": "No evidence envelope was recorded for this queue item.",
                    },
                    status_code=404,
                )
        return JSONResponse(
            {"kind": "error", "message": "The queue item no longer exists."},
            status_code=404,
        )

    @app.post("/dashboard/file")
    def dashboard_file(
        request: Request,
        vrn: Annotated[str, Form()],
        sighting_window: Annotated[str, Form()],
        verdict: Annotated[str, Form()] = "",
        actor: Annotated[str, Form()] = "operator",
    ) -> Response:
        body = {
            "vrn": vrn,
            "sighting_window": sighting_window,
            "verdict": verdict,
            "actor": actor or "operator",
        }
        return _dashboard_action(
            request,
            templates,
            held_matview,
            held_stp_queue,
            held_stp_action,
            "file",
            body,
        )

    @app.post("/dashboard/dismiss")
    def dashboard_dismiss(
        request: Request,
        vrn: Annotated[str, Form()],
        sighting_window: Annotated[str, Form()],
        verdict: Annotated[str, Form()] = "",
        actor: Annotated[str, Form()] = "operator",
    ) -> Response:
        body = {
            "vrn": vrn,
            "sighting_window": sighting_window,
            "verdict": verdict,
            "actor": actor or "operator",
        }
        return _dashboard_action(
            request,
            templates,
            held_matview,
            held_stp_queue,
            held_stp_action,
            "dismiss",
            body,
        )

    @app.get("/demo")
    def demo(request: Request) -> Response:
        return _demo_page(request, templates)

    @app.post("/demo/reset")
    def demo_reset_action(request: Request) -> Response:
        try:
            held_demo_reset()
        except DemoResetError as exc:
            return _demo_page(
                request,
                templates,
                action_kind="error",
                action_message=str(exc),
                status_code=502,
            )
        try:
            held_matview_refresh("demo-rebuild")
        except (MediatorUnreachable, ValueError) as exc:
            return _demo_page(
                request,
                templates,
                action_kind="error",
                action_message=(
                    "The source data was reset, but dashboard counts were not rebuilt. "
                    f"{exc}"
                ),
                status_code=502,
            )
        return RedirectResponse("/dashboard?notice=demo-reset", status_code=303)

    @app.get("/shell")
    def shell(request: Request) -> Response:
        return templates.TemplateResponse(
            request,
            "shell.html",
            {"page": "shell", "title": "Status guide — Setu"},
        )

    return app


def _page_context(q: str, lookup: LookupFn) -> dict[str, Any]:
    if not q.strip():
        return idle_context()
    parsed = parse_plate(q)
    if not parsed.well_formed:
        return malformed_context(parsed, q)
    try:
        document = lookup(parsed.canonical)
    except MediatorUnreachable as exc:
        return unavailable_context(parsed, q, str(exc))
    return context_from_document(document, query=q, canonical=parsed.canonical)


def _trace_page(
    request: Request,
    templates: Jinja2Templates,
    held_trace: TraceFn,
    query_label: str,
    vrn: str,
) -> Response:
    if query_label == "Q1":
        parsed = parse_plate(vrn)
        if not parsed.well_formed:
            return templates.TemplateResponse(
                request,
                "trace.html",
                trace_view.malformed_trace_context(parsed),
                status_code=400,
            )
        plate = parsed.canonical
    else:
        plate = vrn
    try:
        document = held_trace(query_label, plate)
    except ValueError as exc:
        return templates.TemplateResponse(
            request,
            "trace.html",
            trace_view.error_trace_context(plate, str(exc), query_label),
            status_code=400,
        )
    except MediatorUnreachable as exc:
        return templates.TemplateResponse(
            request,
            "trace.html",
            trace_view.unavailable_trace_context(plate, str(exc), query_label),
            status_code=502,
        )
    context = trace_view.context_from_document(
        document, query_label=query_label, canonical=plate
    )
    return templates.TemplateResponse(
        request,
        "trace.html",
        context,
        status_code=409 if context.get("kind") == "mapping_review" else 200,
    )


_NOTICES: dict[str, str] = {
    "accepted": "Decision recorded as accepted. A matcher re-run keeps human decisions.",
    "rejected": "Decision recorded as rejected. A matcher re-run keeps human decisions.",
    "edited": "Correspondence edited. The previous pairing is kept as a rejected decision.",
    "rerun": "Matcher re-ran. Human accept and reject decisions were preserved.",
    "filed": "Case filed through MoRTH. The queue records the operator decision.",
    "dismissed": "Item dismissed. Nothing was filed. The decision persists across reload.",
    "demo-reset": "Synthetic demo data was reset and dashboard counts rebuilt.",
}


def _demo_page(
    request: Request,
    templates: Jinja2Templates,
    *,
    action_kind: str = "",
    action_message: str = "",
    status_code: int = 200,
) -> Response:
    return templates.TemplateResponse(
        request,
        "demo.html",
        {
            "page": "demo",
            "title": "Demo controls — Setu",
            "action_kind": action_kind,
            "action_message": action_message,
        },
        status_code=status_code,
    )


def _review_page(
    request: Request,
    templates: Jinja2Templates,
    held_queue: QueueFn,
    focus: dict[str, str],
    notice: str,
    pages: dict[str, str],
) -> Response:
    try:
        document = held_queue()
    except MediatorUnreachable as exc:
        return templates.TemplateResponse(
            request,
            "review.html",
            review_view.unavailable_review_context(str(exc)),
            status_code=502,
        )
    except ValueError as exc:
        return templates.TemplateResponse(
            request,
            "review.html",
            review_view.error_review_context(str(exc)),
            status_code=400,
        )
    ctx = review_view.context_from_document(
        document,
        focus=focus,
        pages=pages,
        notice=_NOTICES.get(notice, notice),
    )
    return templates.TemplateResponse(request, "review.html", ctx)


def _review_action(
    request: Request,
    templates: Jinja2Templates,
    held_action: MatchActionFn,
    verb: str,
    body: dict[str, Any],
) -> Response:
    try:
        held_action(verb, body)
    except MediatorUnreachable as exc:
        return templates.TemplateResponse(
            request,
            "review.html",
            review_view.unavailable_review_context(str(exc)),
            status_code=502,
        )
    except (ValueError, KeyError) as exc:
        return templates.TemplateResponse(
            request,
            "review.html",
            review_view.error_review_context(str(exc)),
            status_code=400,
        )
    notice = {"accept": "accepted", "reject": "rejected", "edit": "edited"}[verb]
    anchor = review_view.pair_id(body)
    query = urlencode(
        {
            "notice": notice,
            "source": body["source_id"],
            "relation": body["source_relation"],
            "attribute": body["source_attribute"],
            "global_relation": body["global_relation"],
            "global_attribute": body["global_attribute"],
        }
    )
    return RedirectResponse(f"/review?{query}#{anchor}", status_code=303)


def _dashboard_page(
    request: Request,
    templates: Jinja2Templates,
    held_matview: MatviewFn,
    held_stp_queue: StpQueueFn,
    filters: dict[str, str],
    notice: str,
    *,
    counts_page: object = 1,
    action_kind: str = "",
    action_message: str = "",
    status_code: int = 200,
) -> Response:
    filter_error = _dashboard_filter_error(filters)
    if filter_error:
        ctx = dashboard_view.error_dashboard_context(filter_error)
        ctx["filters"] = filters
        return templates.TemplateResponse(
            request, "dashboard.html", ctx, status_code=400
        )
    matview_doc: dict[str, Any] | None = None
    queue_doc: dict[str, Any] | None = None
    matview_error: str | None = None
    queue_error: str | None = None
    try:
        matview_doc = held_matview()
    except MediatorUnreachable as exc:
        matview_error = str(exc)
    try:
        queue_doc = held_stp_queue()
    except MediatorUnreachable as exc:
        queue_error = str(exc)
    ctx = dashboard_view.context_from_documents(
        matview_doc,
        queue_doc,
        filters=filters,
        notice=_NOTICES.get(notice, notice),
        matview_error=matview_error,
        queue_error=queue_error,
        action_kind=action_kind,
        action_message=action_message,
        counts_page=counts_page,
    )
    return templates.TemplateResponse(
        request, "dashboard.html", ctx, status_code=status_code
    )


def _dashboard_filter_error(filters: dict[str, str]) -> str | None:
    parsed: dict[str, date] = {}
    for key, label in (("day_from", "From"), ("day_to", "To")):
        raw = filters.get(key, "").strip()
        if not raw:
            continue
        try:
            parsed[key] = date.fromisoformat(raw)
        except ValueError:
            return f"{label} must be a valid date in YYYY-MM-DD form."
    if (
        parsed.get("day_from")
        and parsed.get("day_to")
        and parsed["day_from"] > parsed["day_to"]
    ):
        return "From date must be on or before To date."
    return None


def _dashboard_action(
    request: Request,
    templates: Jinja2Templates,
    held_matview: MatviewFn,
    held_stp_queue: StpQueueFn,
    held_action: StpActionFn,
    verb: str,
    body: dict[str, Any],
) -> Response:
    try:
        held_action(verb, body)
    except MediatorUnreachable as exc:
        return _dashboard_page(
            request,
            templates,
            held_matview,
            held_stp_queue,
            {},
            "",
            action_kind="unavailable",
            action_message=str(exc),
            status_code=502,
        )
    except KeyError as exc:
        return _dashboard_page(
            request,
            templates,
            held_matview,
            held_stp_queue,
            {},
            "",
            action_kind="error",
            action_message=str(exc),
            status_code=404,
        )
    except ValueError as exc:
        return _dashboard_page(
            request,
            templates,
            held_matview,
            held_stp_queue,
            {},
            "",
            action_kind="error",
            action_message=str(exc),
            status_code=400,
        )
    notice = {"file": "filed", "dismiss": "dismissed"}[verb]
    anchor = dashboard_view.pair_id(body)
    return RedirectResponse(f"/dashboard?notice={notice}#{anchor}", status_code=303)
