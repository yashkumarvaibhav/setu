"""§4.5 document shape for `morth`. Keys and nesting are the assignment — do not flatten them.

The other four sources are relations; this one is JSON documents, and that structural
difference (`H8`) is what the wrapper's `/descriptor` has to flatten later. Two shapes
carry the heterogeneity and must survive: `vehicle_id` is compact uppercase, and
`reported_by` is a NESTED object with `first_name` and `last_name` — two fields where
`rto` has the single `owner_full_name` (`H4`). Dates are `DD/MM/YYYY`, the fourth format
in the inventory (`H3`); they are strings here and are not parsed into dates.

Because `§17` writes to this source and no other, a document id is a filename. It is
derived from the natural key and then checked against `DOC_ID_RE`, so a malformed
`case_ref` fails the load rather than resolving to a path outside the store.
"""

from __future__ import annotations

import re
from typing import Any, Final

ENFORCEMENT_CASE: Final[str] = "enforcement_case"
CHALLAN: Final[str] = "challan"
COLLECTIONS: tuple[str, ...] = (ENFORCEMENT_CASE, CHALLAN)

# Part C extension collections. A case is acted on by an officer; a challan can have a
# payment attempt. They reference the Part A documents by key — the document-store
# equivalent of a foreign key — and are optional in a corpus slice and in a retained store.
OFFICER: Final[str] = "officer"
CASE_ACTION: Final[str] = "case_action"
CHALLAN_PAYMENT: Final[str] = "challan_payment"
CONTEXT_COLLECTIONS: tuple[str, ...] = (OFFICER, CASE_ACTION, CHALLAN_PAYMENT)
ALL_COLLECTIONS: tuple[str, ...] = COLLECTIONS + CONTEXT_COLLECTIONS

# The natural key each collection is addressed by, and the field its documents nest under.
KEY_FIELD: dict[str, str] = {
    ENFORCEMENT_CASE: "case_ref",
    CHALLAN: "challan_no",
    OFFICER: "officer_id",
    CASE_ACTION: "action_id",
    CHALLAN_PAYMENT: "receipt_no",
}

ENFORCEMENT_CASE_KEYS: tuple[str, ...] = (
    "case_ref",
    "vehicle_id",
    "opened_on",
    "category",
    "severity",
    "status",
    "reported_by",
    "evidence_bundle",
)
CHALLAN_KEYS: tuple[str, ...] = (
    "challan_no",
    "vehicle_id",
    "issued_on",
    "section",
    "amount_inr",
    "paid",
)
OFFICER_KEYS: tuple[str, ...] = ("officer_id", "officer_name", "rank", "zone", "posted_on")
CASE_ACTION_KEYS: tuple[str, ...] = (
    "action_id",
    "case_ref",
    "officer_id",
    "action",
    "taken_on",
    "remarks",
)
CHALLAN_PAYMENT_KEYS: tuple[str, ...] = (
    "receipt_no",
    "challan_no",
    "attempted_on",
    "payment_mode",
    "amount_inr",
    "status",
)
# The document-store equivalent of foreign keys: child collection → {field → parent collection}.
# A document store enforces none of them; the wrapper's descriptor declares them so context
# discovery can walk them, and the ER diagram draws them.
REFERENCES: dict[str, dict[str, str]] = {
    CASE_ACTION: {"case_ref": ENFORCEMENT_CASE, "officer_id": OFFICER},
    CHALLAN_PAYMENT: {"challan_no": CHALLAN},
}

REQUIRED_KEYS: dict[str, tuple[str, ...]] = {
    ENFORCEMENT_CASE: ENFORCEMENT_CASE_KEYS,
    CHALLAN: CHALLAN_KEYS,
    OFFICER: OFFICER_KEYS,
    CASE_ACTION: CASE_ACTION_KEYS,
    CHALLAN_PAYMENT: CHALLAN_PAYMENT_KEYS,
}

REPORTED_BY_KEYS: tuple[str, ...] = ("first_name", "last_name")

# The JSON type each field actually holds, declared next to the checks in `validate`
# that enforce it. `bin/setu diagrams` reads this rather than guessing "string" for
# everything, which had drawn `amount_inr` and `paid` as text.
FIELD_TYPE: dict[str, str] = {
    "amount_inr": "number",
    "paid": "boolean",
    "reported_by": "object",
    "evidence_bundle": "object",
}
DEFAULT_FIELD_TYPE: Final[str] = "string"

CATEGORY: frozenset[str] = frozenset(
    {"UNINSURED", "STOLEN", "SCRAPPED_ON_ROAD", "DOCUMENT_SUSPICION"}
)
SEVERITY: frozenset[str] = frozenset({"LOW", "MEDIUM", "HIGH"})
STATUS: frozenset[str] = frozenset({"OPEN", "UNDER_REVIEW", "CLOSED"})
ENUMS: dict[str, frozenset[str]] = {
    "category": CATEGORY,
    "severity": SEVERITY,
    "status": STATUS,
}

# `DD/MM/YYYY` (`H3`). Held as a string: this source does not type its dates.
DATE_RE: Final[re.Pattern[str]] = re.compile(r"^\d{2}/\d{2}/\d{4}$")
DATE_FIELD: dict[str, str] = {
    ENFORCEMENT_CASE: "opened_on",
    CHALLAN: "issued_on",
    OFFICER: "posted_on",
    CASE_ACTION: "taken_on",
    CHALLAN_PAYMENT: "attempted_on",
}

CONTEXT_ENUMS: dict[str, dict[str, frozenset[str]]] = {
    CASE_ACTION: {
        "action": frozenset({"NOTICE_ISSUED", "FIELD_CHECK", "ESCALATED", "FILE_NOTE"}),
    },
    CHALLAN_PAYMENT: {
        "status": frozenset({"FAILED", "PENDING", "SUCCESS"}),
        "payment_mode": frozenset({"UPI", "CARD", "COUNTER"}),
    },
}

# A document id is a filename. One path segment, no separators, no dots.
DOC_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z0-9][A-Z0-9-]{0,62}$")

SCHEMA_VERSION: Final[str] = "1"


class SchemaError(ValueError):
    """A document does not match `§4.5`."""


def _validate_context(collection: str, document: dict[str, Any]) -> None:
    """Part C collections: text keys and references, a `DD/MM/YYYY` date, closed enums."""
    for name in REQUIRED_KEYS[collection]:
        value = document[name]
        if name == "amount_inr":
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise SchemaError(f"{collection} amount_inr is not a number: {value!r}")
        elif not isinstance(value, str) or not value:
            raise SchemaError(f"{collection} {name} must be nonempty text")
    date_field = DATE_FIELD[collection]
    if not DATE_RE.fullmatch(document[date_field]):
        raise SchemaError(f"{collection} {date_field} is not DD/MM/YYYY: {document[date_field]!r}")
    for field, allowed in CONTEXT_ENUMS.get(collection, {}).items():
        if document[field] not in allowed:
            raise SchemaError(f"{collection} {field}={document[field]!r} is outside the vocabulary")


def document_id(collection: str, document: dict[str, Any]) -> str:
    """Derive the stable on-disk id from the natural key.

    `case_ref` is `MORTH/2026/000148`; a slash cannot be a filename, so it becomes
    `MORTH-2026-000148`. The mapping is injective over the seeded key space because
    the key's own segments never contain a hyphen.
    """
    field = KEY_FIELD[collection]
    raw = document.get(field)
    if not isinstance(raw, str) or not raw:
        raise SchemaError(f"{collection} document has no {field}")
    doc_id = raw.replace("/", "-")
    if not DOC_ID_RE.fullmatch(doc_id):
        raise SchemaError(f"{collection} {field}={raw!r} does not yield a safe document id")
    return doc_id


def validate(collection: str, document: dict[str, Any]) -> None:
    """Raise unless the document matches `§4.5`. Checks shape, not cross-document rules."""
    if collection not in REQUIRED_KEYS:
        raise SchemaError(f"unknown morth collection: {collection}")
    missing = [key for key in REQUIRED_KEYS[collection] if key not in document]
    if missing:
        raise SchemaError(f"{collection} document missing {', '.join(missing)}")
    if collection in CONTEXT_COLLECTIONS:
        _validate_context(collection, document)
        return

    vehicle_id = document["vehicle_id"]
    # B§3: keep noisy/non-reserved spellings representable; validate shape only.
    if not isinstance(vehicle_id, str) or not vehicle_id or len(vehicle_id) > 128:
        raise SchemaError(f"{collection} vehicle_id must be nonempty text of at most 128 chars")

    date_field = DATE_FIELD[collection]
    date_value = document[date_field]
    if not isinstance(date_value, str) or not DATE_RE.fullmatch(date_value):
        raise SchemaError(f"{collection} {date_field} is not DD/MM/YYYY: {date_value!r}")

    if collection == ENFORCEMENT_CASE:
        for field, allowed in ENUMS.items():
            value = document[field]
            if value not in allowed:
                raise SchemaError(f"{collection} {field}={value!r} is outside §4.5")
        reported_by = document["reported_by"]
        if not isinstance(reported_by, dict):
            raise SchemaError("reported_by must be a nested object (§4.5, H4)")
        for key in REPORTED_BY_KEYS:
            if not isinstance(reported_by.get(key), str) or not reported_by[key]:
                raise SchemaError(f"reported_by.{key} is missing — H4 needs both halves")
        # H4 is the point of this source: never let a writer collapse the two names
        # into rto's single-column spelling.
        if "full_name" in reported_by or "owner_full_name" in reported_by:
            raise SchemaError("reported_by carries a single-name field — that is rto's shape")
        if not isinstance(document["evidence_bundle"], dict):
            raise SchemaError("evidence_bundle must be an object (§15 embeds the envelope)")
    else:
        if not isinstance(document["paid"], bool):
            raise SchemaError(f"challan paid is not a boolean: {document['paid']!r}")
        if not isinstance(document["amount_inr"], int | float):
            raise SchemaError(f"challan amount_inr is not a number: {document['amount_inr']!r}")
