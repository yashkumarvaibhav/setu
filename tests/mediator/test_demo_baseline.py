"""The one-click demo reset restores a complete, attributed mapping baseline."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from mapping.compile import compile_all
from mapping.views import GAV_VIEWS
from match.store import Correspondence, CorrespondenceStore, ReviewState
from mediator.demo import DEMO_ACTOR, required_demo_mappings, restore_demo_mapping_baseline


def _proposed(key: tuple[str, str, str, str, str]) -> Correspondence:
    return Correspondence(
        source_id=key[0],
        source_relation=key[1],
        source_attribute=key[2],
        global_relation=key[3],
        global_attribute=key[4],
        lsim=0.8,
        ssim=0.9,
        isim=0.7,
        wsim=0.81,
        matcher_verdict="proposed",
        constraint_reasons=(),
        source_samples=(),
        state=ReviewState.PROPOSED,
        actor=None,
        decided_at=None,
    )


def test_restore_accepts_only_the_published_demo_catalog_and_supports_an_edit(
    tmp_path: Path,
) -> None:
    required = required_demo_mappings()
    rows = {key: _proposed(key) for key in required}
    missing = ("theft", "scrappage", "facility_name", "Adverse", "detail")
    original = rows.pop(missing)
    candidate = replace(
        original,
        global_relation="Owner",
        global_attribute="father_name",
    )
    rows[candidate.key] = candidate
    store = CorrespondenceStore(
        tmp_path,
        clock=lambda: datetime(2026, 9, 15, tzinfo=UTC),
        _items=rows,
    )

    result = restore_demo_mapping_baseline(tmp_path, store)

    accepted = store.for_compiler()
    assert result.accepted_count == len(required)
    assert {item.key for item in accepted} == set(required)
    assert {item.actor for item in accepted} == {DEMO_ACTOR}
    assert store.get(candidate.key).state is ReviewState.REJECTED
    assert store.get(missing).note
    assert len(compile_all(accepted=accepted)) == len(GAV_VIEWS)
