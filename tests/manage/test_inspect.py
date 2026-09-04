"""`bin/setu inspect` — the §4.6 table made live (`SETU-0011`, `§4.6`, `§14.2`, `H10`).

The assertions that matter here are the two states an outsider would merge. A source
that answered and holds nothing is `absent`; a source that could not be reached is
`unavailable`. Any refactor that collapses them — the natural
`LEFT JOIN ... WHERE x IS NULL` shape, or a bare `if not rows` — turns a database
outage into a citizen's fine (`§14.2`), so it is pinned here rather than left to review.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest

from manage.inspect import (
    KEY_ATTRIBUTE,
    SOURCE_ORDER,
    _spell,
    format_inspection,
    inspect,
)
from sources.anpr.load import load_app as load_anpr
from sources.generator import (
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    FIXTURE_SIGHTED_NOT_IN_RTO,
    Plate,
)
from sources.insurance.load import load_app as load_insurance
from sources.morth.load import load_app as load_morth
from sources.provision import provision
from sources.rto.load import load_app as load_rto
from sources.settings import load_settings
from sources.theft.load import load_app as load_theft

APP_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def seeded() -> Any:
    """The five stores as `bin/setu seed` leaves them — each via its own loader."""
    provision(APP_ROOT)
    for load_one in (load_anpr, load_insurance, load_rto, load_theft, load_morth):
        load_one(APP_ROOT)
    return load_settings(APP_ROOT)


def _by_source(result: Any) -> dict[str, Any]:
    return {answer.source: answer for answer in result.answers}


def test_each_source_is_asked_in_its_own_spelling() -> None:
    plate = "ZZ0AAA0005"
    assert _spell(plate, "anpr") == "ZZ 0A AA 0005"
    assert _spell(plate, "insurance") == "ZZ0AAA0005"
    assert _spell(plate, "rto") == "ZZ-0A-AA-0005"
    assert _spell(plate, "theft") == "zz0aaa0005"
    assert _spell(plate, "morth") == "ZZ0AAA0005"
    # Five names for one column is the §4.6 claim; a shared name would delete H1.
    assert len(set(KEY_ATTRIBUTE.values())) == len(SOURCE_ORDER)


def test_one_vehicle_appears_in_five_sources_in_five_formats(seeded: Any) -> None:
    result = inspect(APP_ROOT, FIXTURE_SCRAPPED_STILL_SIGHTED, settings=seeded)
    answers = _by_source(result)
    assert set(answers) == set(SOURCE_ORDER)
    for source, answer in answers.items():
        assert answer.state == "present", f"{source}: {answer.detail}"
        assert answer.stored_value == _spell(FIXTURE_SCRAPPED_STILL_SIGHTED, source)
        assert answer.attribute == KEY_ATTRIBUTE[source]
    # No two sources spell it the same way, except the two that share compact (§4.6).
    spellings = {answer.stored_value for answer in answers.values()}
    assert len(spellings) == 4


def test_a_source_that_holds_nothing_is_absent_not_unavailable(seeded: Any) -> None:
    """`H10` — a gap is coverage. This vehicle is deliberately not registered."""
    result = inspect(APP_ROOT, FIXTURE_SIGHTED_NOT_IN_RTO, settings=seeded)
    answers = _by_source(result)
    assert answers["rto"].state == "absent"
    assert answers["rto"].rows == 0
    assert answers["rto"].stored_value is None
    assert "no row" in answers["rto"].detail
    # It IS sighted, so anpr answering nothing would mean the corpus changed.
    assert answers["anpr"].state == "present"
    assert not result.unavailable


def test_a_source_that_did_not_answer_is_unavailable_not_absent(seeded: Any) -> None:
    """`§14.2` — the distinction the whole design turns on.

    Point `morth` at a directory that does not exist. The vehicle IS in `morth`, so a
    system that reported `absent` here would be claiming the Ministry holds no case
    against a vehicle it has an open case against.
    """
    broken = dataclasses.replace(seeded, morth_relpath="var/db/does-not-exist")
    result = inspect(APP_ROOT, FIXTURE_SCRAPPED_STILL_SIGHTED, settings=broken)
    answers = _by_source(result)
    assert answers["morth"].state == "unavailable"
    assert answers["morth"].state != "absent"
    assert answers["morth"].rows == 0
    assert answers["morth"].detail
    assert result.unavailable == ["morth"]
    # And the vehicle is genuinely there when the store is reachable — so this is a
    # silence, not an emptiness.
    healthy = _by_source(inspect(APP_ROOT, FIXTURE_SCRAPPED_STILL_SIGHTED, settings=seeded))
    assert healthy["morth"].state == "present"


def test_one_unreachable_source_does_not_stop_the_other_four(seeded: Any) -> None:
    broken = dataclasses.replace(seeded, morth_relpath="var/db/does-not-exist")
    result = inspect(APP_ROOT, FIXTURE_SCRAPPED_STILL_SIGHTED, settings=broken)
    answers = _by_source(result)
    assert len(answers) == len(SOURCE_ORDER)
    for source in ("anpr", "insurance", "rto", "theft"):
        assert answers[source].state == "present", source


def test_the_two_states_read_differently_on_screen(seeded: Any) -> None:
    """An examiner reads the output, not the dataclass."""
    broken = dataclasses.replace(seeded, morth_relpath="var/db/does-not-exist")
    unavailable = format_inspection(
        inspect(APP_ROOT, FIXTURE_SCRAPPED_STILL_SIGHTED, settings=broken)
    )
    absent = format_inspection(inspect(APP_ROOT, FIXTURE_SIGHTED_NOT_IN_RTO, settings=seeded))
    assert "did not answer" in unavailable
    assert "did not answer" not in absent
    assert "holds no record" in absent
    assert "§14.2" in unavailable
    # Never colour or a marker alone — each state carries words too.
    assert "[!]" in unavailable
    assert "[ ]" in absent


def test_output_shows_five_attribute_names_unnormalized(seeded: Any) -> None:
    text = format_inspection(inspect(APP_ROOT, FIXTURE_SCRAPPED_STILL_SIGHTED, settings=seeded))
    for source in SOURCE_ORDER:
        assert KEY_ATTRIBUTE[source] in text
    plate = Plate(FIXTURE_SCRAPPED_STILL_SIGHTED)
    for spelling in (plate.spaced, plate.hyphenated, plate.compact, plate.lower):
        assert spelling in text
