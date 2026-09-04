"""Value normalization (`SETU-0031`, `§11`, `C§7.1` step 2, `C§4.3`).

Plates, four date formats, three status vocabularies and untyped CSV become
canonical — deterministically, and with every transformation recorded for `§15`.

This is the production home. Mapping rules *run* the same `canon_vrn` / `to_date`
so composition stays executable; they do not own the rules. `Isim` still takes a
normalizer as a parameter (`D-032`): matching and normalization stay separate
problems.

Formats are read from the wrapper descriptor and never guessed (`H3`). An
unmapped status is an error, never a silent pass-through (`H6`). A failed
coercion is a typed null with a reason, not a bare `None` (`H9`, `§11.4`).
`NO_RESPONSE` stays `NO_RESPONSE` — normalizing does not invent an empty answer
(`§14.2`).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final

_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from common.descriptor import (  # noqa: E402
    AttributeDescriptor,
    RelationDescriptor,
    SourceDescriptor,
)
from common.query import Cell, QueryResponse  # noqa: E402
from common.result import Answered, AnsweredEmpty, NoResponse, SourceResult  # noqa: E402
from common.vocabulary import (  # noqa: E402
    DATE_FORMAT_PATTERN,
    AttributeType,
    DateFormat,
    WireFormat,
)
from mapping.vocabs import (  # noqa: E402
    STATUS_DEFAULTS,
    VOCAB_VERSION,
    table_for,
)

TRUE_LITERALS: Final[frozenset[str]] = frozenset({"true", "t", "yes", "1"})
FALSE_LITERALS: Final[frozenset[str]] = frozenset({"false", "f", "no", "0"})


@dataclass(frozen=True)
class TransformStep:
    """One `§11` step actually applied, in the form `§15` will carry."""

    op: str
    detail: str
    input: str
    output: str


@dataclass(frozen=True)
class TypedNull:
    """A failed `§11.4` coercion. Not a silent `None` — `None` is a real null."""

    declared_type: AttributeType
    raw: object
    reason: str


@dataclass(frozen=True)
class UnmappedValue:
    """A vocabulary token the table has not been taught (`§11.3`). Not pass-through."""

    source_id: str
    relation: str
    attribute: str
    raw: str
    table_version: str = VOCAB_VERSION


@dataclass(frozen=True)
class NormalizedValue:
    """A source cell after `§11`, with the chain that produced it.

    `source_id` / `relation` / `attribute` / `retrieved_at` are stamped here so
    `§15` reads a real chain rather than reconstructing one after fusion.
    """

    value: object
    chain: tuple[TransformStep, ...]
    raw: object
    source_id: str = ""
    relation: str = ""
    attribute: str = ""
    retrieved_at: datetime | None = None

    @property
    def is_typed_null(self) -> bool:
        return isinstance(self.value, TypedNull)

    @property
    def is_unmapped(self) -> bool:
        return isinstance(self.value, UnmappedValue)


type NormalizedRows = tuple[dict[str, NormalizedValue], ...]


class UnmappedValueError(ValueError):
    """Surfaced to the operator / GUI. Never a silent pass-through (`§11.3`)."""

    def __init__(self, source_id: str, attribute: str, value: str) -> None:
        self.source_id = source_id
        self.attribute = attribute
        self.value = value
        super().__init__(
            f"unmapped {source_id} {attribute} value {value!r} "
            f"(vocabulary {VOCAB_VERSION})"
        )


def canon_vrn(value: object) -> str:
    """`D-005`, `§11.1`: strip non-alphanumerics, uppercase. No fuzzy correction.

    Total, deterministic, idempotent. OCR damage (`H12`) is left in place — that
    is `§12`'s job, and merging the two would let a formatter change a vehicle's
    identity.
    """
    return "".join(ch for ch in str(value) if ch.isalnum()).upper()


def parse_date(value: object, fmt: DateFormat) -> date:
    """Parse against a declared format and return a calendar date.

    Timestamps drop the clock. The pipeline uses :func:`parse_temporal` when the
    descriptor says `TIMESTAMP`, so the time is not thrown away there.
    """
    temporal = parse_temporal(value, fmt)
    if isinstance(temporal, datetime):
        return temporal.date()
    return temporal


def parse_temporal(value: object, fmt: DateFormat) -> date | datetime:
    """Parse against the descriptor's declared format. Never infer (`H3`, `§11.2`).

    `03-09-2026` and `09-03-2026` are both valid and mean different days. A guess
    here is a wrong enforcement date.
    """
    if isinstance(value, datetime):
        if fmt is DateFormat.ISO_TIMESTAMP_UTC:
            if value.tzinfo is None:
                return value.replace(tzinfo=UTC)
            return value.astimezone(UTC)
        return value.date()
    if isinstance(value, date):
        if fmt is DateFormat.ISO_TIMESTAMP_UTC:
            return datetime(value.year, value.month, value.day, tzinfo=UTC)
        return value
    pattern = DATE_FORMAT_PATTERN[fmt]
    parsed = datetime.strptime(str(value), pattern)
    if fmt is DateFormat.ISO_TIMESTAMP_UTC:
        return parsed.replace(tzinfo=UTC)
    return parsed.date()


def map_status(
    source_id: str,
    value: object,
    *,
    relation: str | None = None,
    attribute: str | None = None,
) -> str:
    """Look up a source status token. Unmapped values raise :class:`UnmappedValueError`."""
    rel, attr = _status_target(source_id, relation, attribute)
    table = table_for(source_id, rel, attr)
    if table is None:
        raise UnmappedValueError(source_id, attr, "" if value is None else str(value))
    key = "" if value is None else str(value)
    if key not in table:
        raise UnmappedValueError(source_id, attr, key)
    return table[key]


def coerce_cell(value: object, declared: AttributeType) -> object:
    """Coerce a wire value against the descriptor's declared type (`§11.4`, `H9`).

    Already-typed JSON/XML cells pass through. CSV text is the reason this exists.
    `bool` is checked before `int` because `bool` is an `int` in Python.
    Dates are not coerced here — :func:`parse_temporal` owns those, from the
    declared format, never from the digits.
    """
    match declared:
        case AttributeType.STRING:
            return "" if value is None else str(value)
        case AttributeType.BOOLEAN:
            if isinstance(value, bool):
                return value
            token = str(value).strip().lower()
            if token in TRUE_LITERALS:
                return True
            if token in FALSE_LITERALS:
                return False
            raise ValueError(f"{value!r} is not a boolean")
        case AttributeType.INTEGER:
            if isinstance(value, bool | float | Decimal):
                raise ValueError(f"{value!r} is not an integer")
            if isinstance(value, int):
                return value
            return int(str(value).strip())
        case AttributeType.FLOAT:
            if isinstance(value, bool):
                raise ValueError(f"{value!r} is not a float")
            if isinstance(value, float):
                return value
            if isinstance(value, int):
                return float(value)
            return float(str(value).strip())
        case AttributeType.DECIMAL:
            if isinstance(value, bool):
                raise ValueError(f"{value!r} is not a decimal")
            if isinstance(value, Decimal):
                return value
            try:
                return Decimal(str(value).strip())
            except InvalidOperation as exc:
                raise ValueError(f"{value!r} is not a decimal") from exc
        case AttributeType.DATE | AttributeType.TIMESTAMP:
            return value


def normalize_cell(
    value: object,
    *,
    descriptor: SourceDescriptor,
    relation: str,
    attribute: AttributeDescriptor | str,
) -> NormalizedValue:
    """Apply `§11` to one cell, recording every step that actually ran."""
    attr = (
        attribute
        if isinstance(attribute, AttributeDescriptor)
        else _attribute(descriptor.relation(relation), attribute)
    )
    csv = descriptor.wire_format is WireFormat.CSV

    def _cell(
        current_value: object,
        chain: tuple[TransformStep, ...] = (),
    ) -> NormalizedValue:
        return NormalizedValue(
            value=current_value,
            chain=chain,
            raw=value,
            source_id=descriptor.source_id,
            relation=relation,
            attribute=attr.name,
        )

    if _is_absent(value, csv=csv, nullable=attr.nullable):
        return _cell(None)

    chain: list[TransformStep] = []
    current: object = value

    if attr.date_format is not None:
        try:
            parsed = parse_temporal(current, attr.date_format)
        except ValueError as exc:
            reason = f"not a {attr.date_format.value}: {exc}"
            return _cell(TypedNull(declared_type=attr.declared_type, raw=value, reason=reason))
        chain.append(
            TransformStep(
                op="to_date",
                detail=attr.date_format.value,
                input=_render(current),
                output=_render(parsed),
            )
        )
        return _cell(parsed, tuple(chain))

    if _needs_coerce(current, attr.declared_type):
        try:
            coerced = coerce_cell(current, attr.declared_type)
        except (TypeError, ValueError) as exc:
            reason = f"not a {attr.declared_type.value}: {exc}"
            return _cell(TypedNull(declared_type=attr.declared_type, raw=value, reason=reason))
        chain.append(
            TransformStep(
                op="coerce",
                detail=attr.declared_type.value,
                input=_render(current),
                output=_render(coerced),
            )
        )
        current = coerced

    if _is_shared_key(descriptor, relation, attr.name):
        canonical = canon_vrn(current)
        chain.append(
            TransformStep(
                op="canon_vrn",
                detail="D-005",
                input=_render(current),
                output=canonical,
            )
        )
        current = canonical

    table = table_for(descriptor.source_id, relation, attr.name)
    if table is not None:
        key = "" if current is None else str(current)
        if key not in table:
            unmapped = UnmappedValue(
                source_id=descriptor.source_id,
                relation=relation,
                attribute=attr.name,
                raw=key,
            )
            return _cell(unmapped, tuple(chain))
        mapped = table[key]
        chain.append(
            TransformStep(
                op="lookup",
                detail=f"{VOCAB_VERSION} {descriptor.source_id}.{relation}.{attr.name}",
                input=key,
                output=mapped,
            )
        )
        current = mapped

    return _cell(current, tuple(chain))


def normalize_row(
    row: Mapping[str, Cell],
    *,
    descriptor: SourceDescriptor,
    relation: str,
) -> dict[str, NormalizedValue]:
    """Normalize every cell of one source row. Unknown attributes pass through."""
    declared = descriptor.relation(relation)
    by_name = {attr.name: attr for attr in declared.attributes}
    out: dict[str, NormalizedValue] = {}
    for name, value in row.items():
        attribute = by_name.get(name)
        if attribute is None:
            out[name] = NormalizedValue(
                value=value,
                chain=(),
                raw=value,
                source_id=descriptor.source_id,
                relation=relation,
                attribute=name,
            )
            continue
        out[name] = normalize_cell(
            value, descriptor=descriptor, relation=relation, attribute=attribute
        )
    return out


def normalize_result(
    result: SourceResult[QueryResponse],
    descriptor: SourceDescriptor,
) -> SourceResult[NormalizedRows]:
    """Normalize an answered payload. Silence and emptiness stay themselves (`§14.2`)."""
    if isinstance(result, Answered):
        rows = tuple(
            {
                name: replace(cell, retrieved_at=result.retrieved_at)
                for name, cell in normalize_row(
                    row, descriptor=descriptor, relation=result.payload.relation
                ).items()
            }
            for row in result.payload.rows
        )
        return Answered(
            source_id=result.source_id,
            retrieved_at=result.retrieved_at,
            latency_ms=result.latency_ms,
            payload=rows,
        )
    if isinstance(result, AnsweredEmpty):
        return result
    if isinstance(result, NoResponse):
        return result
    raise TypeError(f"unknown source result {type(result).__name__}")


def _status_target(
    source_id: str, relation: str | None, attribute: str | None
) -> tuple[str, str]:
    if relation is not None and attribute is not None:
        return relation, attribute
    default = STATUS_DEFAULTS.get(source_id)
    if default is None:
        raise UnmappedValueError(source_id, attribute or "status", "")
    return default


def _attribute(relation: RelationDescriptor, name: str) -> AttributeDescriptor:
    for attr in relation.attributes:
        if attr.name == name:
            return attr
    raise KeyError(f"{relation.name} declares no attribute {name!r}")


def _is_shared_key(descriptor: SourceDescriptor, relation: str, attribute: str) -> bool:
    key = descriptor.shared_key
    return attribute == key.attribute and relation in key.relations


def _is_absent(value: object, *, csv: bool, nullable: bool) -> bool:
    if value is None:
        return True
    return csv and value == "" and nullable


def _needs_coerce(value: object, declared: AttributeType) -> bool:
    if declared is AttributeType.STRING:
        return not isinstance(value, str)
    if declared is AttributeType.BOOLEAN:
        return not isinstance(value, bool)
    if declared is AttributeType.INTEGER:
        return not isinstance(value, int) or isinstance(value, bool)
    if declared is AttributeType.FLOAT:
        return not isinstance(value, float)
    if declared is AttributeType.DECIMAL:
        return not isinstance(value, Decimal)
    return False


def _render(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        stamp = value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.mediator.normalize",
        description="§11 value normalization — plates, dates, vocabularies, types.",
    )
    parser.add_argument("plate", nargs="?", help="a registration number in any source spelling")
    parser.add_argument(
        "--status",
        metavar="SOURCE:VALUE",
        help="look up a source status token (insurance:A, theft:RECOVERED, morth:OPEN)",
    )
    args = parser.parse_args(argv)

    if args.status is not None:
        source, _, raw = args.status.partition(":")
        if not source or not raw:
            sys.stderr.write("expected --status SOURCE:VALUE, e.g. insurance:Q\n")
            return 2
        try:
            mapped = map_status(source.strip(), raw)
        except UnmappedValueError as exc:
            sys.stderr.write(f"{exc}\n")
            return 1
        sys.stdout.write(f"{mapped}\n")
        return 0

    if args.plate is None:
        parser.print_help()
        return 2
    sys.stdout.write(f"{canon_vrn(args.plate)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
