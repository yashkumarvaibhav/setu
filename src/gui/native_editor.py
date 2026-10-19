"""Native forms, explicit before/after review, and one-shot source writes (B§3-B§4)."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from gui.part_b import UNKNOWN_WRITE, RegistryError

EDITABLE = ("anpr", "rto", "insurance", "theft", "morth")
DATE_PATTERNS = {
    "anpr": "%Y-%m-%dT%H:%M:%SZ",
    "rto": "%Y-%m-%d",
    "insurance": "%d-%m-%Y",
    "theft": "%Y/%m/%d",
    "morth": "%d/%m/%Y",
}
NEW_DEFAULTS: dict[str, dict[str, Any]] = {
    "plate_reads": {"ocr_confidence": 0.9},
    "policy": {"pol_status": "A", "cover_type": "THIRD_PARTY"},
    "theft_report": {"recovery_status": "NOT_RECOVERED"},
    "enforcement_case": {
        "category": "UNINSURED",
        "severity": "MEDIUM",
        "status": "OPEN",
        "evidence_bundle": "{}",
    },
    "challan": {"paid": False},
}


def nested_values(state: dict[str, Any]) -> dict[str, Any]:
    """Editable values. MoRTH also edits its unprojected nested evidence_bundle as JSON."""
    values = dict(state["record"]["values"])
    document = state.get("document")
    if isinstance(document, dict) and "evidence_bundle" in document:
        bundle = document["evidence_bundle"]
        values["evidence_bundle"] = json.dumps(bundle, indent=2, sort_keys=True)
    return values


def install(app: FastAPI, rpc: Any, render: Any, form: Any, session: Any) -> None:
    pending: set[tuple[str, str, str, str]] = set()
    lock = threading.Lock()

    def path(source: str, kind: str, relation: str, key: str) -> str:
        return f"/registry/{source}/{kind}/{quote(relation, safe='')}/{quote(key, safe='')}"

    def url(source: str, relation: str, key: str | None = None, **extra: str) -> str:
        params = {"source": source, "relation": relation, **extra}
        if key is not None:
            params["key"] = key
        return "/data?" + urlencode(params)

    def schema(source: str, relation: str) -> tuple[dict[str, Any], dict[str, Any]]:
        if source not in EDITABLE:
            raise ValueError("Select ANPR, RTO, insurance, theft or MoRTH")
        description = rpc("GET", f"/registry/{source}/schema", None)
        if not relation:
            relation = "plate_reads" if source == "anpr" else description["relations"][0]["name"]
        selected = next((r for r in description["relations"] if r["name"] == relation), None)
        if selected is None:
            raise ValueError("Select a native relation")
        return description, selected

    def show(request: Request, **kw: Any) -> Response:
        response: Response = render(request, "data", native_editor=True, **kw)
        return response

    @app.get("/data")
    def data(
        request: Request,
        source: str = "anpr",
        relation: str = "",
        key: str | None = None,
        new: bool = False,
        page: int = 1,
    ) -> Response:
        try:
            description, spec = schema(source, relation)
            relation = spec["name"]
            configured = any(
                s["source_id"] == source and s["write_configured"]
                for s in rpc("GET", "/registry/sources", None)["sources"]
            )
            common = {
                "source": source,
                "relation": relation,
                "description": description,
                "spec": spec,
                "configured": configured,
                "list_url": url(source, relation),
                "new_url": url(source, relation, new="true"),
            }
            if key is not None:
                audit = rpc("GET", path(source, "history", relation, key), None)
                try:
                    state = rpc("GET", path(source, "state", relation, key), None)
                except RegistryError as exc:
                    if exc.status != 404:
                        raise
                    with lock:
                        pending.discard((session(request), source, relation, key))
                    return show(
                        request,
                        **common,
                        audit=audit,
                        message="Record absent; current absence and history reloaded.",
                    )
                with lock:
                    pending.discard((session(request), source, relation, key))
                values = nested_values(state)
                return show(
                    request,
                    **common,
                    state=state,
                    values=values,
                    key=key,
                    fields=spec["attributes"],
                    audit=audit,
                    expected_hash=state["record"]["content_hash"],
                    expected_children_hash=state["children_hash"],
                    action="update",
                )
            if new:
                now = datetime.now(UTC)
                values = {a["name"]: None for a in spec["attributes"]}
                for a in spec["attributes"]:
                    name = a["name"]
                    if a.get("date_format"):
                        values[name] = now.strftime(DATE_PATTERNS[source])
                values.update(NEW_DEFAULTS.get(relation, {}))
                return show(
                    request,
                    **common,
                    values=values,
                    fields=spec["attributes"],
                    action="insert",
                    expected_hash="",
                    expected_children_hash="",
                )
            listing = rpc("GET", f"/registry/{source}/records", None)
            rows = []
            if listing.get("snapshot"):
                for r in listing["snapshot"]["records"]:
                    if r["relation"] == relation:
                        rows.append(
                            {
                                "record": r,
                                "url": url(source, relation, str(next(iter(r["key"].values())))),
                            }
                        )
            total = len(rows)
            page = max(1, min(page, max(1, (total + 29) // 30)))
            return show(
                request,
                **common,
                listing=listing,
                rows=rows[(page - 1) * 30 : page * 30],
                list_page=page,
                total=total,
                previous_url=url(source, relation, page=str(page - 1)) if page > 1 else None,
                next_url=url(source, relation, page=str(page + 1)) if page * 30 < total else None,
            )
        except (ValueError, RegistryError) as exc:
            return show(
                request,
                source=source,
                relation=relation,
                error=str(exc),
                status=exc.status if isinstance(exc, RegistryError) else 400,
            )

    def values_from(data: dict[str, str], spec: dict[str, Any], action: str) -> dict[str, Any]:
        values: dict[str, Any] = {}
        if action == "delete":
            return values
        for a in spec["attributes"]:
            name = a["name"]
            if name == "image_ref":
                continue
            raw = data.get("v__" + name, "")
            if data.get("null__" + name) == "yes" and a["nullable"]:
                value: Any = None
            elif a["declared_type"] == "INTEGER":
                value = int(raw)
            elif a["declared_type"] == "FLOAT":
                value = float(raw)
            elif a["declared_type"] == "BOOLEAN":
                if raw not in {"true", "false"}:
                    raise ValueError(f"{name} requires true or false, or explicit NULL")
                value = raw == "true"
            else:
                value = raw
            values[name] = value
        return values

    def retained_draft(data: dict[str, str]) -> dict[str, Any]:
        try:
            body = json.loads(data.get("draft", "{}"))
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        values = body.get("values")
        if values is None:
            values = {
                name[3:]: (None if data.get("null__" + name[3:]) == "yes" else value)
                for name, value in data.items()
                if name.startswith("v__")
            }
        return {
            "values": values,
            "reason": body.get("reason", data.get("reason", "")),
            "action": data.get("action", ""),
        }

    @app.post("/data/review")
    async def review(request: Request) -> Response:
        data = await form(request)
        if data is None:
            return JSONResponse({"detail": "CSRF check failed"}, status_code=403)
        source, relation, key = (data.get(n, "") for n in ("source", "relation", "key"))
        try:
            _, spec = schema(source, relation)
            action = data.get("action", "update")
            if action not in {"insert", "update", "delete"}:
                raise ValueError("Invalid editor action")
            values = values_from(data, spec, action)
            if action == "insert":
                key = str(values[spec["primary_key"][0]])
            state = None
            if action != "insert":
                try:
                    state = rpc("GET", path(source, "state", relation, key), None)
                except RegistryError as exc:
                    if exc.status == 404:
                        raise RegistryError("Record changed; reload before saving", 409) from exc
                    raise
                if state["record"]["content_hash"] != data.get("expected_hash") or state[
                    "children_hash"
                ] != data.get("expected_children_hash"):
                    raise RegistryError("Record changed; reload before saving", 409)
            body = {
                "values": values,
                "reason": data.get("reason", ""),
                "actor": getattr(request.state, "operator", None) or "operator",
            }
            if action == "insert":
                body.update(
                    relation=relation,
                    expected_hash=None,
                    synthetic_image_plate=data.get("synthetic_image_plate") or None,
                )
            else:
                body.update(
                    expected_hash=data["expected_hash"],
                    expected_children_hash=data["expected_children_hash"],
                )
            if not body["reason"].strip():
                raise ValueError("A reason is required")
            return show(
                request,
                source=source,
                relation=relation,
                key=key,
                review=True,
                action=action,
                body=body,
                draft=json.dumps(body),
                state=state,
                reload_url=url(source, relation, key),
                list_url=url(source, relation),
            )
        except (ValueError, RegistryError) as exc:
            return show(
                request,
                source=source,
                relation=relation,
                error=str(exc),
                retained=retained_draft(data),
                reload_url=url(source, relation, key) if key else url(source, relation),
                status=exc.status if isinstance(exc, RegistryError) else 422,
            )

    @app.post("/data/save")
    async def save(request: Request) -> Response:
        data = await form(request)
        if data is None:
            return JSONResponse({"detail": "CSRF check failed"}, status_code=403)
        source, relation, key = (data.get(n, "") for n in ("source", "relation", "key"))
        try:
            schema(source, relation)
            action = data.get("action", "")
            if action not in {"insert", "update", "delete"} or data.get("confirmed") != "yes":
                raise ValueError("Review and confirm the before/after and affected children")
            body = json.loads(data["draft"])
            body["actor"] = getattr(request.state, "operator", None) or "operator"
            identity = (session(request), source, relation, key)
            with lock:
                if identity in pending:
                    raise RegistryError(UNKNOWN_WRITE, 409)
                pending.add(identity)
            method = {"insert": "POST", "update": "PATCH", "delete": "DELETE"}[action]
            target = (
                f"/registry/{source}/records"
                if action == "insert"
                else path(source, "native", relation, key)
            )
            rpc(method, target, body)
            # The redirect reads the current row (or absence) AND history before another action.
            current_key = (
                str(body["values"].get("registration_mark", key))
                if source == "rto" and relation == "registration" and action == "update"
                else key
            )
            return RedirectResponse(url(source, relation, current_key, saved="1"), status_code=303)
        except (ValueError, KeyError, TypeError, RegistryError) as exc:
            return show(
                request,
                source=source,
                relation=relation,
                error=str(exc),
                blocked=True,
                retained=retained_draft(data),
                reload_url=url(source, relation, key),
                status=exc.status if isinstance(exc, RegistryError) else 422,
            )
