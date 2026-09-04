"""Transform families and composition (`SETU-0026`, `§9.3`, `C§5.3`).

The property that has to be true, and that a docstring cannot prove: `M₁₃ = M₂₃ ∘ M₁₂`
on the real theft chain — CSV text → typed value → canonical `vrn`.
"""

from __future__ import annotations

from datetime import date

import pytest

from common.vocabulary import DateFormat
from mapping.transforms import (
    Concat,
    Constant,
    CoverStatus,
    Identity,
    Lookup,
    Normalize,
    Scale,
    TransformContext,
    canon_vrn,
    compose,
    evaluate_cover_status,
    parse_date,
    split_name,
)


def test_identity_scale_lookup_concat_and_constant_are_the_c53_families() -> None:
    assert Identity().apply("DL-8C-AB-1234") == "DL-8C-AB-1234"
    assert Scale(0.1).apply(100) == pytest.approx(10.0)
    assert Lookup((("A", "ACTIVE"), ("L", "LAPSED"))).apply("A") == "ACTIVE"
    ctx = TransformContext(row={}, extras=("RECOVERED",))
    assert Concat(" / ").apply("PS-ZZ-01", ctx) == "PS-ZZ-01 / RECOVERED"
    assert Constant("THEFT").apply(None) == "THEFT"


def test_lookup_refuses_an_unmapped_key() -> None:
    with pytest.raises(ValueError, match="unmapped lookup key"):
        Lookup((("A", "ACTIVE"),)).apply("Q")


def test_canon_vrn_strips_non_alphanumerics_and_uppercases() -> None:
    """`D-005`. Five spellings, one value — and an OCR-damaged plate stays damaged."""
    assert canon_vrn("DL 8C AB 1234") == "DL8CAB1234"
    assert canon_vrn("DL-8C-AB-1234") == "DL8CAB1234"
    assert canon_vrn("dl8cab1234") == "DL8CAB1234"
    assert canon_vrn("DL8CAB1234") == "DL8CAB1234"
    # I/1 confusion is §12's job. A formatter that "fixed" it would change identity.
    assert canon_vrn("DL 8C AB I234") == "DL8CABI234"
    assert canon_vrn(canon_vrn("dl-8c-ab-1234")) == canon_vrn("dl-8c-ab-1234")


def test_theft_text_to_typed_to_canonical_vrn_is_composition() -> None:
    """The real chain `§9.3` names, not a toy `f(g(x))` on integers.

    theft stores compact lowercase CSV text (`H1`, `H9`). M₁₂ is identity (the CSV
    cell is already the typed string the wrapper emits). M₂₃ is `canon_vrn`.
    M₁₃ = M₂₃ ∘ M₁₂, and applying the composition equals applying the parts.
    """
    csv_text = "dl8cab1234"
    m12 = Identity()
    m23 = Normalize("canon_vrn")
    m13 = compose(m23, m12)
    typed = m12.apply(csv_text)
    assert typed == "dl8cab1234"
    canonical = m23.apply(typed)
    assert canonical == "DL8CAB1234"
    assert m13.apply(csv_text) == canonical
    assert m13.apply(csv_text) == m23.apply(m12.apply(csv_text))
    assert "∘" in m13.describe()


def test_theft_date_conversion_is_a_local_to_date_not_sql() -> None:
    """`§9.6`: theft is SQLite behind CSV and has no `to_date`."""
    raw = "2026/03/15"
    typed = Identity().apply(raw)
    as_date = Normalize("to_date", date_format=DateFormat.YMD_SLASH).apply(typed)
    composed = compose(
        Normalize("to_date", date_format=DateFormat.YMD_SLASH), Identity()
    )
    assert as_date == date(2026, 3, 15)
    assert composed.apply(raw) == as_date
    assert parse_date(raw, DateFormat.YMD_SLASH) == date(2026, 3, 15)


def test_to_date_never_infers_a_format() -> None:
    with pytest.raises(ValueError, match="declared date format"):
        Normalize("to_date").apply("2026-03-15")
    # Same digits, different day, once the format is declared (`H3`).
    assert parse_date("03-09-2026", DateFormat.DMY_DASH) == date(2026, 9, 3)
    assert parse_date("2026/03/09", DateFormat.YMD_SLASH) == date(2026, 3, 9)
    assert parse_date("09/03/2026", DateFormat.DMY_SLASH) == date(2026, 3, 9)


def test_cover_status_takes_asof_and_is_not_now() -> None:
    """Same policy, two `:asof` values, two verdicts (`§9.8`)."""
    start, end = "01-06-2026", "31-08-2026"
    before = evaluate_cover_status(
        pol_status="A", start_dt=start, end_dt=end, asof=date(2026, 1, 1)
    )
    after = evaluate_cover_status(
        pol_status="A", start_dt=start, end_dt=end, asof=date(2026, 9, 1)
    )
    during = evaluate_cover_status(
        pol_status="A", start_dt=start, end_dt=end, asof=date(2026, 7, 1)
    )
    lapsed = evaluate_cover_status(
        pol_status="L", start_dt=start, end_dt=end, asof=date(2026, 7, 1)
    )
    assert before == "NOT_STARTED"
    assert after == "EXPIRED"
    assert during == "ACTIVE"
    assert lapsed == "INACTIVE"

    transform = CoverStatus()
    ctx_jan = TransformContext(
        row={"start_dt": start, "end_dt": end}, asof=date(2026, 1, 1)
    )
    ctx_sep = TransformContext(
        row={"start_dt": start, "end_dt": end}, asof=date(2026, 9, 1)
    )
    assert transform.apply("A", ctx_jan) == "NOT_STARTED"
    assert transform.apply("A", ctx_sep) == "EXPIRED"
    with pytest.raises(ValueError, match=":asof"):
        transform.apply("A", TransformContext(row={"start_dt": start, "end_dt": end}))


def test_concat_and_split_are_inverses_on_the_h4_name() -> None:
    """`C§5.4`'s FirstName+LastName, both directions (`§9.7`)."""
    full = Concat(" ").apply("Asha", TransformContext(row={}, extras=("Devi",)))
    assert full == "Asha Devi"
    first, last = split_name(full)
    assert (first, last) == ("Asha", "Devi")
    assert Concat(" ").apply(first, TransformContext(row={}, extras=(last,))) == full
