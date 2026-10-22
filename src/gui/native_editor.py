"""Native forms, explicit before/after review, and one-shot source writes (B§3-B§4)."""

from __future__ import annotations

import json
import math
import re
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from gui.part_b import UNKNOWN_WRITE, RegistryError
from gui.plate import RESERVED_STATE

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
OCR_TEXT = re.compile(r"[A-Z0-9]{4,16}")  # what plate-ocr-v1 can emit after its whitelist
OUTSIDE_RESERVED_BLOCK = (
    f"Refused: only an OCR reading that starts with the reserved test code {RESERVED_STATE} "
    "and has no BH immediately after it can become an ANPR read. "
    "A photo of a real vehicle stays a transient search input and "
    "is never written to a registry or audit."
)


def ocr_prefill(
    text: str,
    confidence: str,
    variant: str,
    load_snapshot: Callable[[], dict[str, Any] | None],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Insert-form values and notices for a new ANPR read taken from one OCR reading.

    Only a suggestion: the operator still reviews every value, and the transient photo
    is not stored, so the new read honestly has no reconstructible image evidence.

    B§2.2, D-049, D-068: a photo can show a real vehicle, so only a reading from the
    reserved synthetic block may enter the store. The prefix, not the full reserved
    pattern, is the gate, so a noisy read of a printed synthetic plate (ZZOABA006O) still
    qualifies. Refuse ZZBH too: a Bharat plate's year can be misread as ZZ, whereas
    a generated reserved plate's third character is a digit. Refusals never echo the reading.
    """
    if not OCR_TEXT.fullmatch(text):
        raise ValueError("Invalid OCR reading: expected 4-16 uppercase letters or digits")
    if not text.startswith(RESERVED_STATE) or text.startswith(RESERVED_STATE + "BH"):
        raise ValueError(OUTSIDE_RESERVED_BLOCK)
    try:
        engine = float(confidence or 0)
    except ValueError as exc:
        raise ValueError("Invalid OCR confidence") from exc
    if not math.isfinite(engine):
        raise ValueError("Invalid OCR confidence")
    variant = variant if re.fullmatch(r"[a-z0-9-]{1,40}", variant) else "unknown variant"
    # Tesseract word confidence is 0-100 and uncalibrated; the native column is 0-1.
    values: dict[str, Any] = {
        "plate_text": text,
        "ocr_confidence": round(min(100.0, max(0.0, engine)) / 100, 4),
    }
    cameras: list[str] = []
    snapshot = load_snapshot()  # only after the reading passed the reserved-block gate
    if snapshot:
        reads = [
            r["key"].get("read_id")
            for r in snapshot.get("records", [])
            if r.get("relation") == "plate_reads"
        ]
        numeric = [int(k) for k in reads if isinstance(k, int)]
        if numeric:
            values["read_id"] = max(numeric) + 1
        cameras = sorted(
            str(r["key"].get("camera_id"))
            for r in snapshot.get("records", [])
            if r.get("relation") == "cameras"
        )
        if cameras:
            values["camera_id"] = cameras[0]
    # No photo hash: the photo is never kept, so an audited hash could not be checked.
    extra = {
        "reason_default": f"New ANPR read from plate-ocr-v1 {variant} reading {text}",
        "synthetic_default": "",
        "message": (
            f"Pre-filled from OCR reading {text} of a transient photo. The photo is not "
            "stored, so this read has no image evidence. Check read_id, camera_id "
            f"({', '.join(cameras[:8]) or 'no cameras listed'}) and captured_at, then review."
        ),
    }
    return values, extra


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
        ocr_text: str = "",
        ocr_confidence: str = "",
        ocr_variant: str = "",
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
                extra: dict[str, Any] = {}
                if ocr_text and (source, relation) == ("anpr", "plate_reads"):

                    def anpr_snapshot() -> dict[str, Any] | None:
                        try:
                            listing = rpc("GET", "/registry/anpr/records", None)
                        except RegistryError:
                            return None  # suggestions only; the form still opens
                        snapshot: dict[str, Any] | None = listing.get("snapshot")
                        return snapshot

                    suggested, extra = ocr_prefill(
                        ocr_text, ocr_confidence, ocr_variant, anpr_snapshot
                    )
                    values.update(suggested)
                return show(
                    request,
                    **common,
                    **extra,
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
