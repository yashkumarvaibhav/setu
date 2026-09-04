"""Reading what the five wrappers say, in three formats (`SETU-0018`, `D-003`, `§4.7`).

The mediator holds no database credential (`D-009`) and no dialect knowledge (`§10.4`),
but it does have to *parse* — `anpr`, `rto` and `morth` answer JSON, `insurance` answers
XML, `theft` answers CSV. That asymmetry is rubric item 7 made real: five identical JSON
calls would demonstrate nothing about communication between sources.

This module is the whole of the mediator's format knowledge, kept in one place so that
the planner, the resolver and the verdict engine never see a wire format at all. What
leaves here is a contract type.

Two rules it holds to.

**A response that cannot be parsed is `PROTOCOL`, never empty.** `common.result` calls
that out: a wrapper answering something this contract cannot read is what schema drift
looks like from the caller's side, and returning an empty result instead would report a
source as holding nothing when in fact nobody understood it (`§14.2`).

**Nothing here guesses a type.** CSV carries no types at all (`H9`), so a `QueryResponse`
parsed from CSV holds strings, and `§11.4` coerces them against the descriptor's declared
types. A parser that helpfully turned ``"41.5"`` into a float would be normalizing without
recording that it had, and `§15` would then describe a value nobody produced.
"""

from __future__ import annotations

import csv
import io
import json
from typing import Any
from xml.etree import ElementTree

from common.descriptor import (
    AttributeDescriptor,
    AttributeReference,
    RelationDescriptor,
    SharedKeyDescriptor,
    SourceDescriptor,
)
from common.query import CandidateResponse, Cell, QueryResponse
from common.vocabulary import (
    AttributeType,
    DateFormat,
    PlateFormat,
    StorageEngine,
    WireFormat,
)

RELATION_SEPARATOR = "|"
TRUE = "true"
ENTRY = "entry"
VALUE = "value"


class WireError(ValueError):
    """A wrapper answered something this contract cannot read (`PROTOCOL`, `§16.3`)."""


def payload_of(text: str, wire_format: WireFormat) -> Any:
    """The payload out of an enveloped JSON or XML body. CSV has no envelope (`D-024`)."""
    if wire_format is WireFormat.JSON:
        body = _json(text)
        if "payload" not in body:
            raise WireError("JSON response carries no payload")
        return body["payload"]
    if wire_format is WireFormat.XML:
        root = _xml(text)
        payload = root.find("payload")
        if payload is None:
            raise WireError("XML response carries no <payload>")
        return _from_xml(payload)
    raise WireError(f"{wire_format} has no generic payload shape; parse it per operation")


def parse_descriptor(text: str, wire_format: WireFormat) -> SourceDescriptor:
    """`GET /descriptor` in any of the three formats."""
    if wire_format is WireFormat.CSV:
        return _descriptor_from_csv(text)
    try:
        return SourceDescriptor.model_validate(payload_of(text, wire_format))
    except WireError:
        raise
    except Exception as exc:
        raise WireError(f"descriptor did not validate: {exc}".split("\n")[0]) from exc


def parse_query(text: str, wire_format: WireFormat, relation: str) -> QueryResponse:
    """`GET /query`.

    CSV needs the relation and the matched count from outside the body: a CSV document is
    rows and nothing else, so the framework puts completeness in headers (`§16.2`). The
    caller supplies what it read there.
    """
    if wire_format is WireFormat.CSV:
        rows = _csv_rows(text)
        return QueryResponse(
            relation=relation,
            rows=tuple(rows),
            matched_row_count=len(rows),
            truncated=False,
        )
    try:
        payload = payload_of(text, wire_format)
        if isinstance(payload, dict):
            payload = _query_payload(payload)
        return QueryResponse.model_validate(payload)
    except WireError:
        raise
    except Exception as exc:
        raise WireError(f"query response did not validate: {exc}".split("\n")[0]) from exc


def _query_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """XML encodes an empty list as `<rows />`, which `_from_xml` reads as `""`.

    That is not a failed parse and it is not a missing payload. Treating it as
    PROTOCOL would turn insurance answering 'no policy' into silence (`§14.2`).
    """
    rows = raw.get("rows")
    if rows == "" or rows is None:
        rows = []
    elif not isinstance(rows, list):
        raise WireError("query rows are not a list")
    truncated = raw.get("truncated", False)
    if isinstance(truncated, str):
        truncated = truncated.strip().lower() == TRUE
    count = raw.get("matched_row_count", len(rows))
    if isinstance(count, str):
        try:
            count = int(count)
        except ValueError as exc:
            raise WireError(f"matched_row_count is not an integer: {count!r}") from exc
    return {**raw, "rows": rows, "truncated": truncated, "matched_row_count": count}


def parse_candidates(
    text: str,
    wire_format: WireFormat,
    *,
    k_cap: int | None = None,
    truncated: bool = False,
) -> CandidateResponse:
    """`GET /candidates`. CSV carries identities as a `candidate` column; the cap
    and truncation flags live in headers, same honesty as a CSV `/query` (`§16.2`).
    """
    if wire_format is WireFormat.CSV:
        if k_cap is None:
            raise WireError("CSV candidates need k_cap from X-Setu-K-Cap")
        rows = _csv_rows(text)
        return CandidateResponse(
            candidates=tuple(str(row.get("candidate") or "") for row in rows),
            k_cap=k_cap,
            truncated=truncated,
        )
    try:
        return CandidateResponse.model_validate(payload_of(text, wire_format))
    except WireError:
        raise
    except Exception as exc:
        raise WireError(
            f"candidates response did not validate: {exc}".split("\n")[0]
        ) from exc


def _json(text: str) -> dict[str, Any]:
    try:
        body = json.loads(text)
    except json.JSONDecodeError as exc:
        raise WireError(f"not JSON: {exc}") from exc
    if not isinstance(body, dict):
        raise WireError("JSON response is not an object")
    return body


def _xml(text: str) -> ElementTree.Element:
    try:
        return ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise WireError(f"not XML: {exc}") from exc


def _from_xml(node: ElementTree.Element) -> Any:
    """XML back to primitives, mirroring `wrappers.serialize.XmlSerializer`.

    A ``null="true"`` attribute is a real NULL. Without it ``<x/>`` and ``<x></x>`` both
    read as empty text, and a missing value would arrive as an empty string — which
    downstream is a value, not an absence.
    """
    if node.get("null") == TRUE:
        return None
    children = list(node)
    if not children:
        return node.text if node.text is not None else ""
    if all(child.tag == "item" for child in children):
        return [_from_xml(child) for child in children]
    if all(child.tag == ENTRY for child in children):
        # A mapping whose keys are not legal XML element names — `length_histogram` is
        # keyed by integers — is serialized as <entry key="5"><value>4</value></entry>.
        return {
            child.get("key", ""): _from_xml(value)
            for child in children
            for value in (child.find(VALUE),)
            if value is not None
        }
    return {child.tag: _from_xml(child) for child in children}


def _csv_rows(text: str) -> list[dict[str, Cell]]:
    """Every value stays a string (`H9`). `§11.4` coerces, not this."""
    reader = csv.DictReader(io.StringIO(text))
    return [{key: value for key, value in row.items() if key is not None} for row in reader]


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() == TRUE


def _or_none(value: str | None) -> str | None:
    return value if value else None


def _descriptor_from_csv(text: str) -> SourceDescriptor:
    """`D-026` — the source-level facts are repeated on every row, so any row has them."""
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise WireError("CSV descriptor has no rows")
    head = rows[0]
    required = (
        "source_id",
        "authority",
        "engine",
        "wire_format",
        "schema_version",
        "shared_key_attribute",
        "shared_key_format",
        "shared_key_relations",
        "relation",
        "attribute",
    )
    missing = [column for column in required if column not in head]
    if missing:
        raise WireError(f"CSV descriptor is missing column(s): {', '.join(missing)}")

    grouped: dict[str, list[AttributeDescriptor]] = {}
    relation_paths: dict[str, str | None] = {}
    relation_notes: dict[str, str | None] = {}
    order: list[str] = []
    try:
        for row in rows:
            relation = row["relation"]
            if relation not in grouped:
                grouped[relation] = []
                order.append(relation)
                relation_paths[relation] = _or_none(row.get("relation_document_path"))
                relation_notes[relation] = _or_none(row.get("relation_description"))
            reference = None
            if _flag(row.get("is_foreign_key")):
                reference = AttributeReference(
                    relation=row["references_relation"],
                    attribute=row["references_attribute"],
                )
            date_format = row.get("date_format")
            grouped[relation].append(
                AttributeDescriptor(
                    name=row["attribute"],
                    declared_type=AttributeType(row["declared_type"]),
                    nullable=_flag(row.get("nullable")),
                    is_key=_flag(row.get("is_key")),
                    is_foreign_key=_flag(row.get("is_foreign_key")),
                    references=reference,
                    date_format=DateFormat(date_format) if date_format else None,
                    document_path=_or_none(row.get("document_path")),
                    description=_or_none(row.get("description")),
                )
            )
        relations = tuple(
            RelationDescriptor(
                name=name,
                attributes=tuple(grouped[name]),
                primary_key=tuple(a.name for a in grouped[name] if a.is_key),
                document_path=relation_paths[name],
                description=relation_notes[name],
            )
            for name in order
        )
        return SourceDescriptor(
            source_id=head["source_id"],
            authority=head["authority"],
            engine=StorageEngine(head["engine"]),
            wire_format=WireFormat(head["wire_format"]),
            schema_version=head["schema_version"],
            serves_candidates=_flag(head.get("serves_candidates")),
            relations=relations,
            shared_key=SharedKeyDescriptor(
                attribute=head["shared_key_attribute"],
                plate_format=PlateFormat(head["shared_key_format"]),
                relations=tuple(head["shared_key_relations"].split(RELATION_SEPARATOR)),
            ),
        )
    except WireError:
        raise
    except Exception as exc:
        raise WireError(f"CSV descriptor did not validate: {exc}".split("\n")[0]) from exc
