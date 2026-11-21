"""`bin/setu diagrams` — five diagrams, never one (`SETU-0011`, `§4`, `§6.3`).

The assertion that carries this task is the negative one: **no diagram may name a
relation belonging to another source.** A combined ER drawing would put an edge
between `rto.registration` and `insurance.policy`, and that constraint does not
exist — integrity holds inside a source and is violated across them (`§6.3`). That
is the misconception the assignment is testing, so it is pinned in a test rather
than left to whoever reviews the next diagram change.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from manage.diagrams import DIAGRAM_RELATIVE, build, render
from manage.inspect import KEY_ATTRIBUTE, SOURCE_ORDER
from sources.anpr.load import load_app as load_anpr
from sources.insurance.load import load_app as load_insurance
from sources.morth.load import load_app as load_morth
from sources.provision import provision
from sources.rto.load import load_app as load_rto
from sources.settings import load_settings
from sources.theft.load import load_app as load_theft

APP_ROOT = Path(__file__).resolve().parents[2]

# Each source's own relations, and therefore every relation name that must NOT
# appear on any other source's diagram.
RELATIONS: dict[str, frozenset[str]] = {
    "anpr": frozenset(
        {"plate_reads", "cameras", "observed_vehicle", "speed_violation", "violation_notice"}
    ),
    "insurance": frozenset(
        {"policy", "insurer", "claim", "surveyor", "claim_assessment"}
    ),
    "rto": frozenset(
        {"registration", "owner", "fitness", "hypothecation", "ownership_transfer"}
    ),
    "theft": frozenset(
        {"theft_report", "scrappage", "theft_investigation", "recovery_event", "scrap_inspection"}
    ),
    "morth": frozenset(
        {"enforcement_case", "challan", "officer", "case_action", "challan_payment"}
    ),
}
WORD = re.compile(r"[a-z_]+")


@pytest.fixture(scope="module")
def seeded() -> Any:
    provision(APP_ROOT)
    for load_one in (load_anpr, load_insurance, load_rto, load_theft, load_morth):
        load_one(APP_ROOT)
    return load_settings(APP_ROOT)


@pytest.fixture(scope="module")
def written(seeded: Any, tmp_path_factory: Any) -> list[Path]:
    return build(APP_ROOT, seeded, output_dir=tmp_path_factory.mktemp("diagrams"))


def _mermaid_body(text: str) -> str:
    inside = text.split("```mermaid", 1)[1]
    return inside.split("```", 1)[0]


def test_there_are_five_diagrams_one_per_source(written: list[Path]) -> None:
    assert len(written) == len(SOURCE_ORDER)
    names = {path.stem for path in written}
    assert names == set(SOURCE_ORDER)
    for path in written:
        assert path.is_file()
        assert path.parent != APP_ROOT / DIAGRAM_RELATIVE


def test_no_diagram_names_another_source_s_relation(written: list[Path]) -> None:
    """The whole point. One combined diagram would fail this on every line."""
    for path in written:
        source = path.stem
        foreign = set().union(*(RELATIONS[s] for s in SOURCE_ORDER if s != source))
        # `registration` is a substring of nothing here, but check whole words anyway
        # so a column named `registration_mark` never trips the assertion.
        words = set(WORD.findall(_mermaid_body(path.read_text(encoding="utf-8"))))
        intruders = words & foreign
        assert not intruders, f"{path.name} names {sorted(intruders)} from another source"


def test_the_committed_diagrams_on_disk_are_also_clean() -> None:
    """Read the files as they are, without regenerating them first.

    The test above regenerates and so only proves the GENERATOR is honest. A diagram
    is a committed artifact an examiner opens, and it can be hand-edited after
    generation — which is exactly how a tempting combined diagram would arrive. This
    reads what is actually in the repository.
    """
    directory = APP_ROOT / DIAGRAM_RELATIVE
    assert directory.is_dir(), "run: bin/setu diagrams"
    on_disk = sorted(directory.glob("*.md"))
    assert {path.stem for path in on_disk} == set(SOURCE_ORDER)
    for path in on_disk:
        foreign = set().union(*(RELATIONS[s] for s in SOURCE_ORDER if s != path.stem))
        words = set(WORD.findall(_mermaid_body(path.read_text(encoding="utf-8"))))
        intruders = words & foreign
        assert not intruders, (
            f"{path.name} names {sorted(intruders)} from another source — "
            "no diagram draws a cross-source relationship (§6.3)"
        )


def test_each_diagram_declares_its_own_relations(written: list[Path]) -> None:
    for path in written:
        words = set(WORD.findall(_mermaid_body(path.read_text(encoding="utf-8"))))
        assert RELATIONS[path.stem] <= words, path.name


def test_each_diagram_names_its_own_spelling_of_the_shared_key(written: list[Path]) -> None:
    """`§4.6` appears as an annotation, never as a relationship line."""
    for path in written:
        text = path.read_text(encoding="utf-8")
        assert KEY_ATTRIBUTE[path.stem] in text
        assert "§4.6" in text
        # A relationship arrow to another source is the shape that must never appear.
        for line in _mermaid_body(text).splitlines():
            if "||--" in line or "}o--" in line:
                for other in SOURCE_ORDER:
                    if other != path.stem:
                        assert other not in line, f"{path.name}: {line.strip()}"


def test_morth_draws_declared_key_references(written: list[Path]) -> None:
    generated = next(path for path in written if path.stem == "morth")
    committed = APP_ROOT / DIAGRAM_RELATIVE / "morth.md"
    for path in (generated, committed):
        text = path.read_text(encoding="utf-8")
        body = _mermaid_body(text)
        assert {line.strip() for line in body.splitlines() if "||--" in line} == {
            'enforcement_case ||--o{ case_action : "case_ref"',
            'officer ||--o{ case_action : "officer_id"',
            'challan ||--o{ challan_payment : "challan_no"',
        }
        assert "reported_by" in body
        assert "EMBEDDED" in text


def test_diagrams_come_from_the_live_schema_not_a_hand_written_copy(seeded: Any) -> None:
    """`registered_on` is a DATE only because the database says so (`H3`)."""
    from manage.diagrams import _MODEL

    model = _MODEL["rto"](APP_ROOT, seeded)
    registration = next(r for r in model.relations if r.name == "registration")
    registered_on = next(c for c in registration.columns if c.name == "registered_on")
    assert registered_on.type_name == "date"
    mark = next(c for c in registration.columns if c.name == "registration_mark")
    assert mark.key == "PK"
    text = render(model)
    assert "date registered_on" in text


def test_every_diagram_says_why_there_is_no_combined_one(written: list[Path]) -> None:
    for path in written:
        text = path.read_text(encoding="utf-8")
        assert "five separate diagrams" in text
        assert "§6.3" in text


def test_postgres_dual_pk_fk_is_stable_in_any_constraint_order(monkeypatch):
    import sources.rto.store
    from manage.diagrams import _rto_model

    constraints = [
        {
            "constraint_type": kind,
            "table_name": "fitness",
            "column_name": "registration_mark",
            "parent": "registration" if kind == "FOREIGN KEY" else None,
        }
        for kind in ("PRIMARY KEY", "FOREIGN KEY")
    ]

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, sql):
            self.columns = "information_schema.columns" in sql

        def fetchall(self):
            return (
                [{"table_name": "fitness", "column_name": "registration_mark", "data_type": "text"}]
                if self.columns
                else list(constraints)
            )

    class Connection:
        def cursor(self):
            return Cursor()

        def close(self):
            pass

    monkeypatch.setattr(sources.rto.store, "connect", lambda _: Connection())
    first = _rto_model(APP_ROOT, None)
    constraints.reverse()
    second = _rto_model(APP_ROOT, None)
    assert render(first) == render(second)
    assert first.relations[0].columns[0].key == "PK, FK"
