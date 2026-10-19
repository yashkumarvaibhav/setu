"""`/cleanse`: preview corrections and acquire RDR exceptions, over mediator HTTP only.

Nothing on this page writes to a registry. Publishing changes main's rule knowledge;
source records are untouched (Apply/Undo is a later task).
"""

from __future__ import annotations

import hmac
import json
import re
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

DRAFT = re.compile(r"[0-9a-f]{16}")
FIELDS = ("make", "model", "colour", "body")
ROWS = 4


def install(
    app: FastAPI,
    templates: Jinja2Templates,
    rpc: Callable[[str, str, dict[str, Any] | None], dict[str, Any]],
    csrf: Callable[[Request], str],
    error_type: type[Exception],
) -> None:
    def message(exc: Exception) -> tuple[str, int]:
        return str(getattr(exc, "message", "Cleansing service unavailable")), int(
            getattr(exc, "status", 502)
        )

    def render(request: Request, page: str, **context: Any) -> Response:
        status = context.pop("status", 200)
        if "knowledge" not in context:
            try:
                context["knowledge"] = rpc("GET", "/cleanse/knowledge", None)
            except error_type as exc:
                context["knowledge"] = None
                context.setdefault("knowledge_error", message(exc)[0])
        response = templates.TemplateResponse(
            request,
            "cleanse.html",
            {
                "page": page,
                "title": "Cleanse — Setu",
                "csrf": csrf(request),
                "rows": range(ROWS),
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
        return {k: v for k, v in data.items() if isinstance(v, str)}

    def refused() -> Response:
        return JSONResponse({"detail": "CSRF check failed"}, status_code=403)

    def actor(request: Request) -> str:
        return getattr(request.state, "operator", None) or "operator"

    def inputs(data: dict[str, str]) -> list[dict[str, Any]]:
        """Typed plate evidence plus OCR hypotheses the browser read from the stored image."""
        found: list[dict[str, Any]] = []
        raw = data.get("inputs_json", "").strip()
        if raw:
            parsed = json.loads(raw)
            if not isinstance(parsed, list) or len(parsed) > 32:
                raise ValueError("Select at most 32 plate readings")
            found.extend(item for item in parsed if isinstance(item, dict))
        typed = data.get("plate", "").strip()
        if typed:
            found.append({"text": typed, "origin": "typed"})
        return found

    def target(data: dict[str, str]) -> dict[str, Any]:
        source = data.get("source", "")
        held: dict[str, Any] = {"source": source, "field": data.get("field", "")}
        if source == "anpr":
            held["read_id"] = int(data.get("read_id", "0") or 0)
        else:
            held["registration_mark"] = data.get("registration_mark", "")
        return held

    @app.get("/cleanse")
    def cleanse(request: Request, notice: str = "") -> Response:
        notices = {"discarded": "Draft discarded; knowledge unchanged"}
        return render(request, "cleanse", notice=notices.get(notice, ""))

    @app.post("/cleanse")
    async def cleanse_preview(request: Request) -> Response:
        data = await form(request)
        if data is None:
            return refused()
        scope = data.get("scope", "all")
        try:
            body: dict[str, Any] = {
                "scope": scope,
                "inputs": inputs(data) if scope == "read" else [],
            }
            if scope == "read":
                body["read_id"] = int(data.get("read_id", "") or 0)
            if scope == "registration":
                body["registration_mark"] = data.get("registration_mark", "")
            if DRAFT.fullmatch(data.get("draft_id", "")):
                body["draft_id"] = data["draft_id"]
        except (ValueError, json.JSONDecodeError):
            return render(request, "cleanse", error="Invalid preview input", form=data, status=400)
        try:
            result = rpc("POST", "/cleanse/preview", body)
            return render(
                request, "cleanse", preview=result, form=data, request_inputs=body["inputs"]
            )
        except error_type as exc:
            text, status = message(exc)
            return render(request, "cleanse", error=text, form=data, status=status)

    @app.post("/cleanse/rule")
    async def cleanse_rule(request: Request) -> Response:
        data = await form(request)
        if data is None:
            return refused()
        try:
            body = {"target": target(data), "inputs": inputs(data)}
        except (ValueError, json.JSONDecodeError):
            return render(request, "cleanse", error="Invalid case reference", status=400)
        try:
            case = rpc("POST", "/cleanse/case", body)
        except error_type as exc:
            text, status = message(exc)
            return render(request, "cleanse", error=text, status=status)
        return render(
            request,
            "rule",
            case=case,
            target=body["target"],
            inputs_json=json.dumps(body["inputs"]),
        )

    @app.post("/cleanse/rule/draft")
    async def cleanse_add(request: Request) -> Response:
        data = await form(request)
        if data is None:
            return refused()
        predicates = []
        for i in range(ROWS):
            feature = data.get(f"feature_{i}", "")
            if not feature:
                continue
            op = data.get(f"op_{i}", "")
            row: dict[str, Any] = {"feature": feature, "op": op}
            value = data.get(f"value_{i}", "")
            if op in ("at_least", "at_most"):
                try:
                    row["value"] = float(value)
                except ValueError:
                    row["value"] = value
            elif op in ("same_as", "differs_from"):
                row["other"] = data.get(f"other_{i}", "")
            elif op not in ("is_missing", "is_present"):
                row["value"] = value
            predicates.append(row)
        action = data.get("action", "")
        conclusion: dict[str, Any] = {"action": action}
        if action == "propose_value":
            conclusion["value"] = data.get("conclusion_value", "")
        try:
            body = {
                "target": target(data),
                "inputs": inputs(data),
                "label": data.get("label", ""),
                "predicates": predicates,
                "conclusion": conclusion,
                "rationale": data.get("rationale", ""),
                "actor": actor(request),
            }
            draft = rpc("POST", "/cleanse/drafts", body)
        except (ValueError, json.JSONDecodeError):
            return render(request, "cleanse", error="Invalid exception input", status=400)
        except error_type as exc:
            text, status = message(exc)
            try:
                case = rpc(
                    "POST", "/cleanse/case", {"target": body["target"], "inputs": body["inputs"]}
                )
            except error_type:
                case = None
            return render(
                request,
                "rule",
                case=case,
                target=body["target"],
                inputs_json=data.get("inputs_json", "[]") or "[]",
                draft_form=data,
                error="Exception refused: " + text,
                status=status,
            )
        return RedirectResponse(f"/cleanse/drafts/{draft['id']}", status_code=303)

    def draft_page(request: Request, draft_id: str, **context: Any) -> Response:
        if not DRAFT.fullmatch(draft_id):
            return render(request, "cleanse", error="Draft not found", status=404)
        try:
            knowledge = rpc("GET", "/cleanse/knowledge", None)
        except error_type as exc:
            text, status = message(exc)
            return render(request, "cleanse", error=text, status=status)
        draft = next((d for d in knowledge["drafts"] if d["id"] == draft_id), None)
        if draft is None:
            return render(
                request,
                "cleanse",
                knowledge=knowledge,
                error="Draft not found; it may have been published or discarded",
                status=404,
            )
        return render(request, "draft", knowledge=knowledge, draft=draft, **context)

    @app.get("/cleanse/drafts/{draft_id}")
    def cleanse_draft(request: Request, draft_id: str) -> Response:
        return draft_page(request, draft_id)

    @app.post("/cleanse/drafts/{draft_id}/{verb}")
    async def cleanse_draft_action(request: Request, draft_id: str, verb: str) -> Response:
        data = await form(request)
        if data is None:
            return refused()
        if not DRAFT.fullmatch(draft_id) or verb not in ("check", "publish", "discard"):
            return render(request, "cleanse", error="Unknown draft action", status=404)
        body = {"actor": actor(request)} if verb == "publish" else None
        try:
            result = rpc("POST", f"/cleanse/drafts/{draft_id}/{verb}", body)
        except error_type as exc:
            text, status = message(exc)
            return draft_page(request, draft_id, error=text, status=status)
        if verb == "discard":
            return RedirectResponse("/cleanse?notice=discarded", status_code=303)
        if verb == "publish":
            return render(request, "published", version=result)
        return RedirectResponse(f"/cleanse/drafts/{draft_id}", status_code=303)
