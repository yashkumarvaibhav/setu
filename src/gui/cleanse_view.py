"""`/cleanse`: preview corrections and acquire RDR exceptions, over mediator HTTP only.

Nothing on this page writes to a registry. Publishing changes main's rule knowledge;
source records are untouched (Apply/Undo is a later task).
"""

from __future__ import annotations

import hmac
import json
import re
import threading
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urlencode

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
                "title": (
                    "Audit & Undo — Setu"
                    if page == "audit" or page.startswith("undo")
                    else "Cleanse — Setu"
                ),
                "csrf": csrf(request),
                "rows": range(ROWS),
                **context,
            },
            status_code=status,
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    async def form(request: Request) -> dict[str, str] | None:
        data = await request.form(max_part_size=8 * 1024 * 1024)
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

    pending: set[str] = set()
    pending_lock = threading.Lock()

    @app.post("/cleanse")
    async def cleanse_preview(request: Request) -> Response:
        data = await form(request)
        if data is None:
            return refused()
        scope = data.get("scope", "all")
        try:
            item_start = max(0, int(data.get("item_page", data.get("item_start", "0")) or 0))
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
            if data.get("full_scan") != "yes" or body.get("draft_id") or body.get("inputs"):
                result = rpc("POST", "/cleanse/preview", body)
            else:
                body.pop("inputs", None)
                body["image_start"] = int(data.get("image_start", "0") or 0)
                result = rpc("POST", "/cleanse/scan", body)
            proposals = result["proposals"]
            item_start = min(item_start, max(0, (len(proposals) - 1) // 50 * 50))
            item_end = min(item_start + 50, len(proposals))
            data["item_start"] = str(item_start)
            return render(
                request,
                "cleanse",
                preview=result,
                form=data,
                request_inputs=body.get("inputs", []),
                display_proposals=proposals[item_start:item_end],
                item_start=item_start,
                item_end=item_end,
                previous_start=max(0, item_start - 50),
                next_start=item_end if item_end < len(proposals) else None,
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

    @app.post("/cleanse/review")
    async def review(request: Request) -> Response:
        data = await form(request)
        if data is None:
            return refused()
        try:
            body = {"scan": json.loads(data["scan"])}
            if data.get("source"):
                body.update(
                    source=data["source"], relation=data["relation"], key=json.loads(data["key"])
                )
            result = rpc("POST", "/cleanse/review", body)
            # Review re-reads current row AND audit before enabling another source action.
            with pending_lock:
                pending.discard(csrf(request))
            return render(request, "apply-review", review=result)
        except (ValueError, KeyError):
            return render(request, "cleanse", error="Invalid review; scan afresh", status=422)
        except error_type as exc:
            text, status = message(exc)
            return render(request, "cleanse", error=text, status=status)

    @app.post("/cleanse/apply")
    async def apply(request: Request) -> Response:
        data = await form(request)
        if data is None:
            return refused()
        try:
            if data.get("confirmed") != "yes" or not data.get("reason", "").strip():
                raise ValueError("Review and confirm the before/after and enter a reason")
            items = json.loads(data["items"])
            with pending_lock:
                if csrf(request) in pending:
                    raise ValueError(
                        "Write outcome unknown: reload the record and audit before acting; "
                        "scan and review afresh"
                    )
                pending.add(csrf(request))
            result = rpc(
                "POST",
                "/cleanse/apply",
                {"items": items, "actor": actor(request), "reason": data["reason"]},
            )
            return render(request, "apply-result", result=result)
        except (ValueError, KeyError) as exc:
            return render(request, "cleanse", error=str(exc), status=409)
        except error_type as exc:
            text, status = message(exc)
            return render(request, "cleanse", error=text, status=status, write_error=status >= 500)

    @app.get("/audit")
    def audit(request: Request, source: str = "anpr", ref: int | None = None) -> Response:
        if source not in ("anpr", "rto", "insurance", "theft", "morth"):
            return render(
                request, "audit", error="Choose ANPR, RTO, insurance, theft or MoRTH", status=422
            )
        try:
            entries = rpc("GET", f"/registry/{source}/audit", None)["entries"]
            entry = (
                rpc("GET", f"/registry/{source}/audit-entry/{ref}", None)
                if ref is not None
                else None
            )
            state = None
            if entry:
                loc = entry.get("new_locator") or entry["old_locator"]
                key = str(next(iter(loc["key"].values())))
                try:
                    state = rpc(
                        "GET",
                        f"/registry/{source}/state/{quote(loc['relation'], safe='')}/"
                        f"{quote(key, safe='')}",
                        None,
                    )
                except error_type as exc:
                    if getattr(exc, "status", 0) != 404:
                        raise
                    state = {"record": None, "children": [], "current": "absent"}
                rpc(
                    "GET",
                    f"/registry/{source}/history/{quote(loc['relation'], safe='')}/"
                    f"{quote(key, safe='')}",
                    None,
                )
                with pending_lock:
                    pending.discard(csrf(request))
            return render(
                request, "audit", entries=entries, entry=entry, current=state, source=source
            )
        except error_type as exc:
            text, status = message(exc)
            return render(request, "audit", error=text, source=source, status=status)

    @app.post("/audit/{source}/{ref}/undo")
    async def undo(request: Request, source: str, ref: int) -> Response:
        data = await form(request)
        if data is None:
            return refused()
        try:
            if data.get("confirmed") != "yes" or not data.get("reason", "").strip():
                raise ValueError("Confirm Undo and enter a reason")
            with pending_lock:
                if csrf(request) in pending:
                    raise ValueError(
                        "Write outcome unknown: reload the record and audit before acting"
                    )
                pending.add(csrf(request))
            result = rpc(
                "POST",
                f"/registry/{source}/audit/{ref}/undo",
                {"reason": data["reason"], "actor": actor(request)},
            )
            return RedirectResponse(
                "/audit?" + urlencode({"source": source, "ref": result["audit_ref"]}),
                status_code=303,
            )
        except (ValueError, KeyError) as exc:
            return render(request, "audit", error=str(exc), source=source, status=409)
        except error_type as exc:
            text, status = message(exc)
            return render(
                request,
                "audit",
                error=text,
                source=source,
                status=status,
                write_error=status >= 500,
            )
