"""Mapping-rule transforms (`SETU-0026`, `§9.3`, `C§5.3`).

Correspondences are uninterpreted (`C§6`). A mapping is an operational rule, and the
rule's payload is a transform: identity, scaling, derived, plus the two the data
forces — `normalize` (`§11`) and `concat` (`H4`). They compose, `M₁₃ = M₂₃ ∘ M₁₂`,
and the composition is a transform, not a comment.

`canon_vrn` and `to_date` live here because a mapping that cannot *run* the theft
text→typed→canonical chain has not proven composition; it has asserted it. `SETU-0031`
owns the production normalizer (`D-005`, `D-032`) and will consolidate the copies.
Until then this is the mapping compiler's local transform, and it does no fuzzy
correction — an OCR-damaged plate stays damaged.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from common.vocabulary import DATE_FORMAT_PATTERN, DateFormat

SQL_DATE_TOKEN: Mapping[DateFormat, str] = {
    DateFormat.ISO_DATE: "YYYY-MM-DD",
    DateFormat.ISO_TIMESTAMP_UTC: "YYYY-MM-DDTHH:MM:SSZ",
    DateFormat.DMY_DASH: "DD-MM-YYYY",
    DateFormat.YMD_SLASH: "YYYY/MM/DD",
    DateFormat.DMY_SLASH: "DD/MM/YYYY",
}


class Transform(Protocol):
    """Anything a mapping rule can apply, locally, to a source value."""

    def apply(self, value: object, ctx: TransformContext | None = None) -> object: ...

    def describe(self) -> str: ...


@dataclass(frozen=True)
class TransformContext:
    """Row-level extras a transform may read — never a database.

    `asof` is a parameter of the mapping (`§9.8`), not `now()`. A missing `asof` is
    missing, not defaulted to today: defaulting would freeze a verdict to the moment
    of compilation.
    """

    row: Mapping[str, object]
    asof: date | None = None
    extras: tuple[object, ...] = ()


@dataclass(frozen=True)
class Identity:
    """`b = a` (`C§5.3`)."""

    def apply(self, value: object, ctx: TransformContext | None = None) -> object:
        del ctx
        return value

    def describe(self) -> str:
        return "identity"


@dataclass(frozen=True)
class Scale:
    """`b = a * c` (`C§5.3`). Unused by the seven views; present because the family is."""

    factor: float

    def apply(self, value: object, ctx: TransformContext | None = None) -> object:
        del ctx
        if value is None:
            return None
        return float(value) * self.factor  # type: ignore[arg-type]

    def describe(self) -> str:
        return f"scale({self.factor:g})"


@dataclass(frozen=True)
class Constant:
    """A derived constant — `'THEFT'`, `'SCRAPPAGE'`, scrappage `resolution = OPEN`."""

    value: str

    def apply(self, value: object, ctx: TransformContext | None = None) -> str:
        del value, ctx
        return self.value

    def describe(self) -> str:
        return f"derive({self.value!r})"


@dataclass(frozen=True)
class Lookup:
    """`lookup(table)` (`§9.3`). An unmapped key is an error, never a silent pass-through."""

    table: tuple[tuple[str, str], ...]

    def apply(self, value: object, ctx: TransformContext | None = None) -> str:
        del ctx
        key = "" if value is None else str(value)
        mapped = dict(self.table)
        if key not in mapped:
            raise ValueError(f"unmapped lookup key {key!r}")
        return mapped[key]

    def describe(self) -> str:
        return "lookup"


@dataclass(frozen=True)
class Concat:
    """`concat(a, b, sep)` (`§9.3`, `H4`, `C§5.4`).

    `value` is the first part; `ctx.extras` are the rest. Empty parts are dropped so a
    missing surname does not leave a trailing separator.
    """

    separator: str = " "

    def apply(self, value: object, ctx: TransformContext | None = None) -> str:
        parts = [_stringify(value)]
        if ctx is not None:
            parts.extend(_stringify(extra) for extra in ctx.extras)
        return self.separator.join(part for part in parts if part)

    def describe(self) -> str:
        return f"concat(sep={self.separator!r})"


@dataclass(frozen=True)
class Normalize:
    """`normalize(fn)` (`§9.3`). `canon_vrn` or `to_date` against a declared format."""

    fn: str
    date_format: DateFormat | None = None

    def apply(self, value: object, ctx: TransformContext | None = None) -> object:
        del ctx
        if value is None:
            return None
        if self.fn == "canon_vrn":
            return canon_vrn(value)
        if self.fn == "to_date":
            if self.date_format is None:
                raise ValueError("to_date requires a declared date format — never infer it")
            return parse_date(value, self.date_format)
        raise ValueError(f"unknown normalize function {self.fn!r}")

    def describe(self) -> str:
        if self.fn == "to_date" and self.date_format is not None:
            return f"normalize(to_date,{self.date_format.value})"
        return f"normalize({self.fn})"

    def sql_expr(self, source_sql: str) -> str:
        if self.fn == "canon_vrn":
            return f"canon_vrn({source_sql})"
        if self.fn == "to_date" and self.date_format is not None:
            token = SQL_DATE_TOKEN[self.date_format]
            return f"to_date({source_sql},'{token}')"
        return source_sql


@dataclass(frozen=True)
class CoverStatus:
    """`§9.8` derived cover_status. `:asof` is a parameter, never `now()`.

    `value` is `pol_status`. `start_dt` and `end_dt` come from `ctx.row`, still in the
    source's `DD-MM-YYYY` spelling — the date conversion is a local transform, applied
    here, not a SQL function the insurance wrapper does not have.
    """

    start_attr: str = "start_dt"
    end_attr: str = "end_dt"

    def apply(self, value: object, ctx: TransformContext | None = None) -> str:
        if ctx is None or ctx.asof is None:
            raise ValueError("cover_status requires the :asof parameter (§9.8)")
        return evaluate_cover_status(
            pol_status="" if value is None else str(value),
            start_dt=ctx.row.get(self.start_attr),
            end_dt=ctx.row.get(self.end_attr),
            asof=ctx.asof,
        )

    def describe(self) -> str:
        return "derive(cover_status, :asof)"


@dataclass(frozen=True)
class Composed:
    """`M₁₃ = M₂₃ ∘ M₁₂` — apply `inner` (M₁₂) then `outer` (M₂₃)."""

    outer: Transform
    inner: Transform

    def apply(self, value: object, ctx: TransformContext | None = None) -> object:
        return self.outer.apply(self.inner.apply(value, ctx), ctx)

    def describe(self) -> str:
        return f"{self.outer.describe()} ∘ {self.inner.describe()}"


def compose(outer: Transform, inner: Transform) -> Composed:
    """The composition operator `C§5.3` writes as `M₂₃ ∘ M₁₂`."""
    return Composed(outer=outer, inner=inner)


def canon_vrn(value: object) -> str:
    """`D-005`: strip non-alphanumerics, uppercase. No fuzzy correction.

    Temporary home — `SETU-0031` owns the production function and consolidates the
    copies `D-032` already counted. A mapping that cannot run this cannot prove
    the theft composition the task requires.
    """
    return "".join(ch for ch in str(value) if ch.isalnum()).upper()


def parse_date(value: object, fmt: DateFormat) -> date:
    """Parse against the descriptor's declared format. Never infer (`H3`, `§11.2`)."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    pattern = DATE_FORMAT_PATTERN[fmt]
    parsed = datetime.strptime(str(value), pattern)
    return parsed.date()


def evaluate_cover_status(
    *,
    pol_status: str,
    start_dt: object,
    end_dt: object,
    asof: date,
) -> str:
    """The `§9.8` CASE, runnable. `:asof` is an argument, not `date.today()`."""
    if pol_status != "A":
        return "INACTIVE"
    end = parse_date(end_dt, DateFormat.DMY_DASH)
    start = parse_date(start_dt, DateFormat.DMY_DASH)
    if end < asof:
        return "EXPIRED"
    if start > asof:
        return "NOT_STARTED"
    return "ACTIVE"


def split_name(full: str) -> tuple[str, str]:
    """Inverse of concat on a space — the `§9.7` / `§17` write direction (`H4`).

    First token is the first name; the rest is the last name. A single token writes
    a last name of `""` rather than inventing one.
    """
    cleaned = full.strip()
    if not cleaned:
        return "", ""
    parts = cleaned.split()
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def _stringify(value: object) -> str:
    if value is None:
        return ""
    return str(value)
