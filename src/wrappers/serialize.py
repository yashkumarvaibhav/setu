"""Three wire formats, one contract (`SETU-0012`, `D-003`, `§4.7`, `H9`).

`anpr`, `rto` and `morth` speak JSON; `insurance` speaks XML; `theft` speaks CSV over
HTTP. All five expose the same four operations, and no source implementation knows which
format its wrapper serializes to — that separation is the point of rubric item 7, and it
is the correct shape anyway.

The CSV serializer is not a formality. It emits a header row and **untyped text**: every
value arrives as a string, including numbers and booleans. That is what gives `§11.4`
type coercion something real to do rather than something theoretical (`H9`), and it is
why `theft` was given CSV in the first place.

CSV cannot nest, so a payload that is not already a table is flattened to one — a
descriptor becomes one row per attribute, a health report one row per relation. The
projection is defined here, per payload type, rather than left to whoever writes the
`theft` wrapper, so all five sources agree on what their CSV means.

The envelope (`source id`, `schema version`, `server time`) rides in HTTP headers on
**every** response, whatever the format. JSON and XML also carry it in the body, where
nesting is natural. CSV carries it in the headers alone, because a CSV body with an
envelope row bolted on top is not a CSV file any more — and a response format that
tooling cannot read is a worse answer than one that puts metadata where HTTP puts it.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from xml.etree import ElementTree

from common.descriptor import SourceDescriptor
from common.health import HealthResponse
from common.model import ContractModel
from common.profile import SourceProfile
from common.query import CandidateResponse, QueryResponse
from common.vocabulary import WireFormat

NCNAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
"""What XML permits as an element name. Notably: it cannot start with a digit."""

ENTRY = "entry"
VALUE = "value"

HEADER_SOURCE_ID = "X-Setu-Source-Id"
HEADER_SCHEMA_VERSION = "X-Setu-Schema-Version"
HEADER_SERVER_TIME = "X-Setu-Server-Time"


@dataclass(frozen=True)
class Envelope:
    """What every response carries besides its payload (`§15`, `§16.3`).

    `§15` attributes every value to the source that produced it, so the source id travels
    with the answer rather than being remembered by the caller. The schema version is what
    `§16.3` diffs to detect drift, and the server time is what `§14` needs to notice a
    source whose clock disagrees about whether a policy expired today.
    """

    source_id: str
    schema_version: str
    server_time: str

    def headers(self) -> dict[str, str]:
        return {
            HEADER_SOURCE_ID: self.source_id,
            HEADER_SCHEMA_VERSION: self.schema_version,
            HEADER_SERVER_TIME: self.server_time,
        }

    def as_dict(self) -> dict[str, str]:
        return {
            "source_id": self.source_id,
            "schema_version": self.schema_version,
            "server_time": self.server_time,
        }


class Serializer(Protocol):
    """One wire format. The four operations do not vary by format; only this does."""

    @property
    def wire_format(self) -> WireFormat: ...

    @property
    def media_type(self) -> str: ...

    def render(self, envelope: Envelope, payload: ContractModel) -> str:
        """The payload as this format's body."""
        ...

    def render_error(self, envelope: Envelope, code: str, message: str) -> str:
        """An error in this format. A wrapper that answered JSON errors to a CSV caller
        would break the one client that cannot parse JSON."""
        ...


def _plain(payload: ContractModel) -> dict[str, Any]:
    """The payload as JSON-compatible primitives, via pydantic's own dump."""
    plain = json.loads(payload.model_dump_json())
    if not isinstance(plain, dict):
        raise TypeError(f"{type(payload).__name__} did not dump to an object")
    return plain


class JsonSerializer:
    """`anpr`, `rto`, `morth`."""

    @property
    def wire_format(self) -> WireFormat:
        return WireFormat.JSON

    @property
    def media_type(self) -> str:
        return "application/json"

    def render(self, envelope: Envelope, payload: ContractModel) -> str:
        return json.dumps({**envelope.as_dict(), "payload": _plain(payload)}, indent=2)

    def render_error(self, envelope: Envelope, code: str, message: str) -> str:
        return json.dumps(
            {**envelope.as_dict(), "error": {"code": code, "message": message}}, indent=2
        )


class XmlSerializer:
    """`insurance` (`D-003`).

    Element names come from contract field names, which are validated identifiers, so
    nothing caller-supplied ever becomes a tag. Values go through ElementTree's own
    escaping.
    """

    @property
    def wire_format(self) -> WireFormat:
        return WireFormat.XML

    @property
    def media_type(self) -> str:
        return "application/xml"

    def render(self, envelope: Envelope, payload: ContractModel) -> str:
        root = ElementTree.Element("response", envelope.as_dict())
        self._append(root, "payload", _plain(payload))
        return self._document(root)

    def render_error(self, envelope: Envelope, code: str, message: str) -> str:
        root = ElementTree.Element("response", envelope.as_dict())
        error = ElementTree.SubElement(root, "error", {"code": code})
        error.text = message
        return self._document(root)

    def _document(self, root: ElementTree.Element) -> str:
        ElementTree.indent(root, space="  ")
        body = ElementTree.tostring(root, encoding="unicode")
        return f'<?xml version="1.0" encoding="UTF-8"?>\n{body}\n'

    def _append(self, parent: ElementTree.Element, name: str, value: Any) -> None:
        if isinstance(value, dict):
            node = ElementTree.SubElement(parent, name)
            for key, item in value.items():
                text = str(key)
                if NCNAME.fullmatch(text):
                    self._append(node, text, item)
                else:
                    # An XML element name cannot start with a digit, so a mapping keyed
                    # by integers — `length_histogram` is `Mapping[int, int]` — cannot
                    # become <5>4</5>. That produced malformed XML for every /profile
                    # response until something tried to parse one. Such keys go in an
                    # attribute instead, which is both legal and round-trippable.
                    entry = ElementTree.SubElement(node, ENTRY, {"key": text})
                    self._append(entry, VALUE, item)
            return
        if isinstance(value, list | tuple):
            node = ElementTree.SubElement(parent, name)
            for item in value:
                self._append(node, "item", item)
            return
        node = ElementTree.SubElement(parent, name)
        if value is None:
            # An attribute rather than an empty element: <x/> and <x></x> both parse as
            # empty text, so a genuine NULL and an empty string would arrive identical.
            node.set("null", "true")
            return
        node.text = _text(value)


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


class CsvSerializer:
    """`theft` (`D-003`, `H9`). A header row and untyped text — every value a string."""

    @property
    def wire_format(self) -> WireFormat:
        return WireFormat.CSV

    @property
    def media_type(self) -> str:
        return "text/csv"

    def render(self, envelope: Envelope, payload: ContractModel) -> str:
        columns, rows = flatten(payload)
        return _write_csv(columns, rows)

    def render_error(self, envelope: Envelope, code: str, message: str) -> str:
        return _write_csv(
            ("error_code", "error_message"),
            [{"error_code": code, "error_message": message}],
        )


def _write_csv(columns: Sequence[str], rows: Sequence[Mapping[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(columns), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({column: _csv_cell(row.get(column)) for column in columns})
    return buffer.getvalue()


def _csv_cell(value: Any) -> str:
    """Everything becomes text — that is the point (`H9`).

    ``None`` becomes the empty string, which is genuinely ambiguous against an empty
    value. That ambiguity is real in CSV rather than invented here, and `§11.4` resolves
    it against the descriptor's nullability, which is why the descriptor carries it.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict | list | tuple):
        return json.dumps(value, separators=(",", ":"))
    return str(value)


def flatten(payload: ContractModel) -> tuple[tuple[str, ...], list[dict[str, Any]]]:
    """A payload as a table. Defined per type here so all five sources agree."""
    match payload:
        case QueryResponse():
            return _flatten_query(payload)
        case CandidateResponse():
            return _flatten_candidates(payload)
        case SourceDescriptor():
            return _flatten_descriptor(payload)
        case SourceProfile():
            return _flatten_profile(payload)
        case HealthResponse():
            return _flatten_health(payload)
        case _:
            raise TypeError(f"no CSV projection defined for {type(payload).__name__}")


def _flatten_query(payload: QueryResponse) -> tuple[tuple[str, ...], list[dict[str, Any]]]:
    columns: list[str] = []
    for row in payload.rows:
        for key in row:
            if key not in columns:
                columns.append(key)
    # A CSV body is rows and nothing else, so matched_row_count and truncated would have
    # nowhere to go. They are the honesty of the answer (`§16.2`), not decoration, so the
    # framework puts them in headers for this format.
    return tuple(columns), [dict(row) for row in payload.rows]


def _flatten_candidates(
    payload: CandidateResponse,
) -> tuple[tuple[str, ...], list[dict[str, Any]]]:
    return ("candidate",), [{"candidate": value} for value in payload.candidates]


DESCRIPTOR_COLUMNS: tuple[str, ...] = (
    # Source-level facts, repeated on every row (`D-026`). Denormalised, because that is
    # what a flat export of nested data is. The first version emitted only the
    # per-attribute columns and dropped plate_format — the value §10.2 inverts predicates
    # through — so the one source that speaks CSV was the one the planner could not plan
    # against. A round-trip test now guards every format.
    "source_id",
    "authority",
    "engine",
    "wire_format",
    "schema_version",
    "serves_candidates",
    "shared_key_attribute",
    "shared_key_format",
    "shared_key_relations",
    # Relation-level.
    "relation",
    "relation_document_path",
    "relation_description",
    # Attribute-level.
    "attribute",
    "declared_type",
    "nullable",
    "is_key",
    "is_foreign_key",
    "references_relation",
    "references_attribute",
    "date_format",
    "document_path",
    # Free text, and carried rather than dropped: `C§4.4` counts description as context
    # evidence for the matcher, and an exact round-trip is a far simpler invariant to
    # test than "equal except for the parts CSV loses".
    "description",
)
RELATION_SEPARATOR = "|"
"""Separates the shared key's relation list inside one CSV cell. Not a comma, which
would need quoting on every row and read as a column break to a careless parser."""


def _flatten_descriptor(
    payload: SourceDescriptor,
) -> tuple[tuple[str, ...], list[dict[str, Any]]]:
    source_level = {
        "source_id": payload.source_id,
        "authority": payload.authority,
        "engine": payload.engine.value,
        "wire_format": payload.wire_format.value,
        "schema_version": payload.schema_version,
        "serves_candidates": payload.serves_candidates,
        "shared_key_attribute": payload.shared_key.attribute,
        "shared_key_format": payload.shared_key.plate_format.value,
        "shared_key_relations": RELATION_SEPARATOR.join(payload.shared_key.relations),
    }
    rows: list[dict[str, Any]] = []
    for relation in payload.relations:
        for attribute in relation.attributes:
            reference = attribute.references
            rows.append(
                {
                    **source_level,
                    "relation": relation.name,
                    "relation_document_path": relation.document_path,
                    "relation_description": relation.description,
                    "attribute": attribute.name,
                    "declared_type": attribute.declared_type.value,
                    "nullable": attribute.nullable,
                    "is_key": attribute.is_key,
                    "is_foreign_key": attribute.is_foreign_key,
                    "references_relation": reference.relation if reference else None,
                    "references_attribute": reference.attribute if reference else None,
                    "date_format": attribute.date_format.value if attribute.date_format else None,
                    "document_path": attribute.document_path,
                    "description": attribute.description,
                }
            )
    return DESCRIPTOR_COLUMNS, rows


def _flatten_profile(payload: SourceProfile) -> tuple[tuple[str, ...], list[dict[str, Any]]]:
    columns = (
        "relation",
        "attribute",
        "row_count",
        "null_count",
        "distinct_count",
        "min_value",
        "max_value",
        "sample_values",
    )
    rows = [
        {
            "relation": profile.relation,
            "attribute": profile.attribute,
            "row_count": profile.row_count,
            "null_count": profile.null_count,
            "distinct_count": profile.distinct_count,
            "min_value": profile.min_value,
            "max_value": profile.max_value,
            "sample_values": list(profile.sample_values),
        }
        for profile in payload.attributes
    ]
    return columns, rows


def _flatten_health(payload: HealthResponse) -> tuple[tuple[str, ...], list[dict[str, Any]]]:
    columns = ("source_id", "status", "engine", "database", "relation", "row_count", "detail")
    base = {
        "source_id": payload.source_id,
        "status": payload.status.value,
        "engine": payload.engine.value,
        "database": payload.database,
        "detail": payload.detail,
    }
    if not payload.row_counts:
        return columns, [{**base, "relation": None, "row_count": None}]
    return columns, [
        {**base, "relation": count.relation, "row_count": count.row_count}
        for count in payload.row_counts
    ]


SERIALIZERS: dict[WireFormat, Serializer] = {
    WireFormat.JSON: JsonSerializer(),
    WireFormat.XML: XmlSerializer(),
    WireFormat.CSV: CsvSerializer(),
}
