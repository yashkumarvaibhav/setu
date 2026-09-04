"""`docs/05-matching-mapping.md` must not drift from the GAV compiler (`SETU-0027`).

The seven global relations, their explanatory SQL, the `§9.2` table and the
`D-011` claim that the SQL is not executed are checked here against
`mapping.views` and `mapping.lossy`. A report that paraphrases `§9` while the
compiler emits something else is worse than no report.
"""

from __future__ import annotations

from pathlib import Path

from mapping.compile import EXPLANATORY_HEADER, compile_relation
from mapping.lossy import assert_not_lossy, lossy_table
from mapping.views import GAV_VIEWS
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.theft import DESCRIPTOR as THEFT

APP_ROOT = Path(__file__).resolve().parents[2]
DOC = APP_ROOT / "docs" / "05-matching-mapping.md"
FIVE = (ANPR, INSURANCE, RTO, THEFT, MORTH)


def test_all_seven_global_relations_are_listed_with_their_generated_sql() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert len(GAV_VIEWS) == 7
    for view in GAV_VIEWS:
        assert view.relation in text, view.relation
        assert view.sql in text, view.relation


def test_the_sql_is_labelled_explanatory_and_matches_the_compiler() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert EXPLANATORY_HEADER in text
    assert "not executed" in text
    assert "D-011" in text
    for view in GAV_VIEWS:
        compiled = compile_relation(view.relation)
        assert compiled.sql.executable is False
        assert compiled.sql.text.startswith(EXPLANATORY_HEADER)
        assert compiled.sql.text.split("\n", 1)[1] == view.sql
        fetch = compiled.plan.branches[0].fetches[0]
        assert f"fetch  {fetch.source_id} / relation={fetch.relation}" in text, (
            view.relation
        )


def test_adverse_is_the_union_and_cover_status_is_parameterised() -> None:
    text = DOC.read_text(encoding="utf-8")
    adverse = compile_relation("Adverse")
    assert adverse.plan.kind == "union"
    assert "UNION ALL" in text
    assert "theft_report" in text and "scrappage" in text
    insurance = compile_relation("InsuranceCover")
    assert "asof" in insurance.parameters
    assert ":asof" in text
    assert "now()" in text  # named as what the mapping is not


def test_section_92_table_matches_the_lossy_check() -> None:
    """Per-source verdict, against the test that would fail if a source lost the key."""
    text = DOC.read_text(encoding="utf-8")
    rows = assert_not_lossy(FIVE)
    assert all(row.lossy is False for row in rows)
    for row in lossy_table(FIVE):
        assert f"`{row.source_id}`" in text
        for name in row.global_relations:
            assert f"`{name}`" in text
    # The Lossy column is No on every row — including rto, the only span.
    assert "| `rto` |" in text
    rto_line = next(line for line in text.splitlines() if line.startswith("| `rto` |"))
    assert rto_line.rstrip().endswith("| No |")
    for source in ("anpr", "insurance", "theft", "morth"):
        line = next(line for line in text.splitlines() if line.startswith(f"| `{source}` |"))
        assert line.rstrip().endswith("| No |"), source
    assert "F32" in text
    assert "D-004" in text
    assert "No source is there now" in text


def test_owner_join_to_the_key_is_visible() -> None:
    """The join, not the owner table, is what answers F32."""
    text = DOC.read_text(encoding="utf-8")
    assert "o.owner_id = r.owner_id" in text
    assert "does **not** carry the shared key" in text
    assert RTO.shared_key.attribute not in RTO.relation("owner").attribute_names
