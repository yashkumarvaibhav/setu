"""Vehicle 360 context (`SETU-0040`, `§19.2`, `§14.2`, `§15`).

Maps a lookup document onto compact-density panels. Panel state is derived from
source chips plus the envelope: a silent source is `unavailable`, never `empty`.
"""

from __future__ import annotations

import re
from typing import Any

from gui.plate import MALFORMED_MESSAGE, ParsedPlate
from gui.search_view import SOURCE_TITLE, VERDICT_CHIP, VERDICT_HELP, source_chips

TABLE_PREVIEW_ROWS = 5

FIELD_HELP: dict[str, tuple[str, str]] = {
    "puc_valid_upto": (
        "PUC validity",
        "The date until which the vehicle's Pollution Under Control certificate is valid.",
    ),
    "hp_active": (
        "Hypothecation",
        "A lender's financial interest recorded against the vehicle.",
    ),
}

IDENTITY_FIELDS: tuple[tuple[str, str], ...] = (
    ("make", "Make"),
    ("model", "Model"),
    ("variant", "Variant"),
    ("fuel", "Fuel"),
    ("vehicle_class", "Class"),
    ("chassis_no", "Chassis"),
    ("engine_no", "Engine"),
    ("registered_on", "Registered on"),
    ("rto_code", "RTO code"),
)
OWNER_FIELDS: tuple[tuple[str, str], ...] = (
    ("owner_name", "Owner"),
    ("father_name", "Father's name"),
    ("address", "Address"),
    ("city", "City"),
    ("state", "State"),
    ("pincode", "Pincode"),
    ("mobile", "Mobile"),
)
LEGAL_FIELDS: tuple[tuple[str, str], ...] = (
    ("fitness_valid_upto", "Fitness valid until"),
    ("puc_valid_upto", "PUC valid until"),
    ("hp_active", "Hypothecation"),
    ("financier", "Financier"),
)

PANEL_COPY: dict[str, dict[str, str]] = {
    "identity": {
        "title": "Identity",
        "empty_title": "No registration on record",
        "empty_body": "The RTO answered. It holds no vehicle for this plate.",
        "unavailable_source": "RTO",
        "unavailable_body": (
            "The RTO did not answer. This is not an empty registration."
        ),
    },
    "owner": {
        "title": "Owner",
        "empty_title": "No owner on record",
        "empty_body": "The RTO answered. It holds no owner for this plate.",
        "unavailable_source": "RTO",
        "unavailable_body": "The RTO did not answer. This is not an empty owner record.",
    },
    "legal": {
        "title": "Legal",
        "empty_title": "No legal record",
        "empty_body": (
            "The RTO answered. Fitness, PUC and hypothecation are absent for this plate."
        ),
        "unavailable_source": "RTO",
        "unavailable_body": "The RTO did not answer. This is not an empty legal record.",
    },
    "insurance": {
        "title": "Insurance",
        "empty_title": "No policies on record",
        "empty_body": (
            "The insurance registry answered. It holds nothing for this plate."
        ),
        "unavailable_source": "Insurance registry",
        "unavailable_body": (
            "The insurance registry did not answer. This is not an empty policy list."
        ),
    },
    "adverse": {
        "title": "Theft or scrappage",
        "empty_title": "No theft or scrappage on record",
        "empty_body": (
            "The theft registry answered. It holds no adverse event for this plate."
        ),
        "unavailable_source": "Theft registry",
        "unavailable_body": (
            "The theft registry did not answer. This is not an empty adverse list."
        ),
    },
    "sightings": {
        "title": "Sightings",
        "empty_title": "No sightings in this window",
        "empty_body": "ANPR answered. It holds no reads for this plate.",
        "unavailable_source": "ANPR",
        "unavailable_body": "ANPR did not answer. This is not an empty sighting list.",
    },
}


def _display(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value)


def _chain(raw: object) -> str:
    if not isinstance(raw, list) or not raw:
        return "none"
    parts: list[str] = []
    for step in raw:
        if not isinstance(step, dict):
            continue
        op = str(step.get("op") or "")
        if not op:
            continue
        detail = str(step.get("detail") or "")
        parts.append(f"{op} ({detail})" if detail else op)
    return " → ".join(parts) if parts else "none"


def _field(
    name: str,
    label: str,
    env: object,
    panel_id: str,
) -> dict[str, Any] | None:
    if not isinstance(env, dict):
        return None
    alternatives_raw = env.get("alternatives")
    alternatives: list[dict[str, str]] = []
    if isinstance(alternatives_raw, list):
        for item in alternatives_raw:
            if not isinstance(item, dict):
                continue
            alternatives.append(
                {
                    "value": _display(item.get("value")),
                    "source_id": str(item.get("source_id") or ""),
                    "source_relation": str(item.get("source_relation") or ""),
                    "mapping_rule_id": str(item.get("mapping_rule_id") or ""),
                }
            )
    contested = bool(env.get("contested"))
    definition = FIELD_HELP.get(name)
    return {
        "name": name,
        "label": label,
        "definition_term": definition[0] if definition else "",
        "definition": definition[1] if definition else "",
        "definition_help_id": f"help-field-{panel_id}-{name}",
        "display": _display(env.get("value")),
        "source_id": str(env.get("source_id") or ""),
        "source_relation": str(env.get("source_relation") or ""),
        "source_attribute": str(env.get("source_attribute") or ""),
        "mapping_rule_id": str(env.get("mapping_rule_id") or ""),
        "retrieved_at": str(env.get("retrieved_at") or ""),
        "transform_chain": _chain(env.get("transform_chain")),
        "contested": contested,
        "alternatives": alternatives,
        "contested_count": max(len(alternatives), 1 if contested else 0),
        "tip_id": f"prov-{panel_id}-{name}",
    }


def _fields_from(
    table: object,
    spec: tuple[tuple[str, str], ...],
    panel_id: str,
) -> list[dict[str, Any]]:
    if not isinstance(table, dict):
        return []
    out: list[dict[str, Any]] = []
    for name, label in spec:
        field = _field(name, label, table.get(name), panel_id)
        if field is not None:
            out.append(field)
    return out


def _cell(
    label: str,
    env: object,
    *,
    panel_id: str,
    row_index: int,
    field_name: str,
) -> dict[str, Any]:
    field = _field(
        f"row-{row_index}-{field_name}",
        label,
        env,
        panel_id,
    )
    if field is not None:
        field["has_provenance"] = True
        return field
    return {
        "label": label,
        "display": _display(env),
        "has_provenance": False,
        "contested": False,
    }


def _source_state(sources: list[dict[str, Any]], source_id: str) -> str:
    for item in sources:
        if item.get("source_id") == source_id:
            return str(item.get("state") or "no-response")
    return "no-response"


def _panel_state(source_state: str, has_rows: bool) -> str:
    if source_state == "no-response":
        return "unavailable"
    if source_state == "pending":
        return "loading"
    if source_state in {"empty", "pruned"}:
        return "empty"
    if source_state == "answered":
        return "ok" if has_rows else "empty"
    return "error"


def _has_fields(fields: list[dict[str, Any]]) -> bool:
    return any(item["display"] != "—" for item in fields)


def _panel_shell(panel_id: str, state: str, canonical: str) -> dict[str, Any]:
    copy = PANEL_COPY[panel_id]
    return {
        "id": panel_id,
        "title": copy["title"],
        "state": state,
        "fields": [],
        "table": None,
        "empty_title": copy["empty_title"],
        "empty_body": copy["empty_body"],
        "unavailable_source": copy["unavailable_source"],
        "unavailable_body": copy["unavailable_body"],
        "error_title": f"{copy['title']} could not be shown",
        "error_fix": "Reload the vehicle. This is not an empty answer.",
        "retry_href": f"/vehicle/{canonical}",
    }


def _table(
    columns: list[str], rows: list[dict[str, Any]], *, more_label: str
) -> dict[str, Any]:
    return {
        "columns": columns,
        "rows": rows[:TABLE_PREVIEW_ROWS],
        "remaining_rows": rows[TABLE_PREVIEW_ROWS:],
        "remaining_count": max(0, len(rows) - TABLE_PREVIEW_ROWS),
        "more_label": more_label,
    }


def _policy_alts(policies: list[object]) -> list[dict[str, str]]:
    extra: list[dict[str, str]] = []
    for item in policies:
        if not isinstance(item, dict):
            continue
        number = item.get("policy_no")
        rule = ""
        if isinstance(number, dict):
            rule = str(number.get("mapping_rule_id") or "")
            value = _display(number.get("value"))
        else:
            value = _display(number)
        extra.append(
            {
                "value": value,
                "source_id": "insurance",
                "source_relation": "policy",
                "mapping_rule_id": rule,
            }
        )
    return extra


def _insurance_panel(
    q1: dict[str, Any],
    sources: list[dict[str, Any]],
    canonical: str,
) -> dict[str, Any]:
    policies_raw = q1.get("policies")
    policies = policies_raw if isinstance(policies_raw, list) else []
    cover = q1.get("cover")
    cover_value = cover.get("value") if isinstance(cover, dict) else None
    has_rows = bool(policies) or cover_value is not None
    state = _panel_state(_source_state(sources, "insurance"), has_rows)
    panel = _panel_shell("insurance", state, canonical)
    if state != "ok":
        return panel
    cover_field = (
        _field("cover_status", "Cover", cover, "insurance")
        if isinstance(cover, dict)
        else None
    )
    if cover_field is not None:
        extra = _policy_alts(policies)
        if cover_field["contested"]:
            if extra:
                cover_field["alternatives"] = extra
            cover_field["contested_count"] = max(
                int(cover_field["contested_count"]),
                len(extra),
                len(cover_field["alternatives"]),
            )
        panel["fields"] = [cover_field]
    if policies:
        rows: list[dict[str, Any]] = []
        for row_index, item in enumerate(policies):
            if not isinstance(item, dict):
                continue
            rows.append(
                {
                    "cells": [
                        _cell(
                            label,
                            item.get(field_name),
                            panel_id="insurance",
                            row_index=row_index,
                            field_name=field_name,
                        )
                        for field_name, label in (
                            ("policy_no", "Policy"),
                            ("insurer_name", "Insurer"),
                            ("cover_type", "Type"),
                            ("valid_from", "From"),
                            ("valid_to", "To"),
                            ("cover_status", "Status"),
                        )
                    ]
                }
            )
        panel["table"] = _table(
            ["Policy", "Insurer", "Type", "From", "To", "Status"],
            rows,
            more_label="policies",
        )
    return panel


def _row_panel(
    panel_id: str,
    source_id: str,
    q1_key: str,
    columns: tuple[tuple[str, str], ...],
    q1: dict[str, Any],
    sources: list[dict[str, Any]],
    canonical: str,
) -> dict[str, Any]:
    raw = q1.get(q1_key)
    items = raw if isinstance(raw, list) else []
    state = _panel_state(_source_state(sources, source_id), bool(items))
    panel = _panel_shell(panel_id, state, canonical)
    if state != "ok":
        return panel
    rows: list[dict[str, Any]] = []
    for row_index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        rows.append(
            {
                "cells": [
                    _cell(
                        label,
                        item.get(key),
                        panel_id=panel_id,
                        row_index=row_index,
                        field_name=key,
                    )
                    for key, label in columns
                ]
            }
        )
    panel["table"] = _table(
        [label for _key, label in columns],
        rows,
        more_label="sightings" if panel_id == "sightings" else "adverse records",
    )
    return panel


def _attr_panel(
    panel_id: str,
    source_id: str,
    table_key: str,
    spec: tuple[tuple[str, str], ...],
    q1: dict[str, Any],
    sources: list[dict[str, Any]],
    canonical: str,
) -> dict[str, Any]:
    fields = _fields_from(q1.get(table_key), spec, panel_id)
    state = _panel_state(_source_state(sources, source_id), _has_fields(fields))
    panel = _panel_shell(panel_id, state, canonical)
    if state == "ok":
        panel["fields"] = fields
    return panel


def _banner_view(doc: dict[str, Any]) -> dict[str, Any]:
    raw = doc.get("banner")
    if isinstance(raw, dict):
        verdict = str(raw.get("verdict") or "")
        confidence = raw.get("confidence")
        completeness = raw.get("completeness")
        reason = _public_text(str(raw.get("reason") or ""))
        hint = _public_text(str(raw.get("resolution_hint") or ""))
        days = raw.get("days_since_lapse")
        partial = bool(raw.get("partial"))
        reconstructed = bool(raw.get("partially_reconstructed"))
        failed = raw.get("failed_sources")
    else:
        verdict = str(doc.get("verdict") or "")
        confidence = None
        completeness = None
        reason = ""
        hint = ""
        days = None
        partial = False
        reconstructed = False
        failed = []
    status, label = VERDICT_CHIP.get(verdict, ("", verdict.replace("_", " ").title()))
    conf_text = "" if confidence is None else f"{float(confidence):.2f}"
    comp_text = "" if completeness is None else f"{float(completeness):.2f}"
    failed_names = [str(item) for item in failed] if isinstance(failed, list) else []
    return {
        "verdict": verdict,
        "status": status,
        "label": label,
        "help": VERDICT_HELP.get(verdict, ""),
        "confidence": conf_text,
        "completeness": comp_text,
        "reason": reason,
        "resolution_hint": hint,
        "days_since_lapse": None if days is None else int(days),
        "partial": partial,
        "partially_reconstructed": reconstructed,
        "failed_sources": failed_names,
        "is_expired": verdict == "EXPIRED",
        "is_not_covered": verdict == "NOT_COVERED",
        "is_insufficient": verdict == "INSUFFICIENT_EVIDENCE",
    }


def idle_vehicle_context(canonical: str = "") -> dict[str, Any]:
    return {
        "page": "vehicle",
        "title": "Vehicle 360 — Setu",
        "canonical": canonical,
        "kind": "idle",
        "message": "",
        "sources": [],
        "banner": _banner_view({}),
        "panels": [],
        "unavailable_source": "A registry",
        "query": canonical,
    }


def malformed_vehicle_context(parsed: ParsedPlate) -> dict[str, Any]:
    ctx = idle_vehicle_context(parsed.canonical)
    ctx.update(
        {
            "kind": "malformed",
            "message": MALFORMED_MESSAGE,
            "title": "Plate not well-formed — Setu",
        }
    )
    return ctx


def error_vehicle_context(canonical: str, message: str) -> dict[str, Any]:
    ctx = idle_vehicle_context(canonical)
    ctx.update(
        {
            "kind": "error",
            "message": message,
            "title": f"{canonical} — Setu" if canonical else "Vehicle 360 — Setu",
        }
    )
    return ctx


def unavailable_vehicle_context(canonical: str, message: str) -> dict[str, Any]:
    ctx = idle_vehicle_context(canonical)
    ctx.update(
        {
            "kind": "unavailable",
            "message": message,
            "unavailable_source": "Setu",
            "title": f"{canonical} — Setu" if canonical else "Vehicle 360 — Setu",
        }
    )
    return ctx


def context_from_document(doc: dict[str, Any], *, canonical: str) -> dict[str, Any]:
    ctx = idle_vehicle_context(canonical)
    kind = str(doc.get("kind") or "error")
    sources = source_chips(doc)
    held_canon = str(doc.get("canonical") or canonical)
    q1_raw = doc.get("q1")
    q1 = q1_raw if isinstance(q1_raw, dict) else {}
    silent = next(
        (item["source_id"] for item in sources if item["state"] == "no-response"),
        None,
    )
    ctx.update(
        {
            "canonical": held_canon,
            "kind": kind,
            "sources": sources,
            "banner": _banner_view(doc),
            "unavailable_source": SOURCE_TITLE.get(silent or "", "A registry"),
            "title": f"{held_canon} — Setu",
            "query": held_canon,
        }
    )
    if kind == "error":
        ctx["message"] = _public_text(
            str(doc.get("message") or "Setu could not load this vehicle.")
        )
        return ctx
    if kind != "found":
        return ctx
    ctx["panels"] = [
        _attr_panel("identity", "rto", "vehicle", IDENTITY_FIELDS, q1, sources, held_canon),
        _insurance_panel(q1, sources, held_canon),
        _attr_panel("owner", "rto", "owner", OWNER_FIELDS, q1, sources, held_canon),
        _attr_panel("legal", "rto", "legal", LEGAL_FIELDS, q1, sources, held_canon),
        _row_panel(
            "adverse",
            "theft",
            "adverse",
            (
                ("kind", "Kind"),
                ("reference", "Reference"),
                ("occurred_on", "Occurred on"),
                ("detail", "Detail"),
                ("resolution", "Resolution"),
            ),
            q1,
            sources,
            held_canon,
        ),
        _row_panel(
            "sightings",
            "anpr",
            "sightings",
            (
                ("seen_at", "Seen at"),
                ("location", "Location"),
                ("camera_id", "Camera"),
                ("body_type_seen", "Body type"),
            ),
            q1,
            sources,
            held_canon,
        ),
    ]
    return ctx


def _public_text(value: str) -> str:
    text = re.sub(
        r"\s*\([^)]*(?:C?§\d|F\d|SETU-\d)[^)]*\)",
        "",
        value,
    )
    text = re.sub(r"(?:C?§\d+(?:\.\d+)?|\bF\d+\b|\bSETU-\d+\b)", "", text)
    text = re.sub(r"\bmediator\b", "Setu", text, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", text).strip(" ·—")
