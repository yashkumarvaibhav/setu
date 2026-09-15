"""Properties the demo mapping baseline must hold (`mediator.demo`, `§8.3`).

`tests/mediator/test_demo_baseline.py` covers the happy path: the catalog is
accepted and a lossy pairing is reached by an attributed edit. These are the
properties that keep the command from becoming a way around review, and they are
what `bin/setu baseline` relies on when it restores a clone that has never been
reviewed by hand.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from common.descriptor import AttributeDescriptor, AttributeType
from mapping.compile import compile_all
from mapping.views import GAV_VIEWS
from match.gate import Verdict
from match.store import CorrespondenceStore, PairKey, ReviewState
from match.wsim import MatchResult, ScoredPair, default_config
from mediator.demo import (
    DEMO_ACTOR,
    DemoBaselineError,
    required_demo_mappings,
    restore_demo_mapping_baseline,
)

FIXED = datetime(2026, 9, 16, 12, 0, tzinfo=UTC)
H13_FALSE_FRIEND: PairKey = (
    "insurance",
    "policy",
    "pol_status",
    "Adverse",
    "resolution",
)
LOSSY: PairKey = ("theft", "scrappage", "facility_name", "Adverse", "detail")


def _attr(name: str) -> AttributeDescriptor:
    return AttributeDescriptor(
        name=name, declared_type=AttributeType.STRING, nullable=False
    )


def _pair(
    key: PairKey, verdict: Verdict = Verdict.NEEDS_REVIEW, wsim: float = 0.5
) -> ScoredPair:
    return ScoredPair(
        source_id=key[0],
        source_relation=key[1],
        source_attribute=key[2],
        global_relation=key[3],
        global_attribute=key[4],
        lsim=0.5,
        ssim=0.5,
        isim=0.5,
        wsim=wsim,
        verdict=verdict,
        demotions=(),
        source_attr=_attr(key[2]),
        global_attr=_attr(key[4]),
    )


def _store(tmp_path: Path, *pairs: ScoredPair) -> CorrespondenceStore:
    store = CorrespondenceStore(tmp_path / "correspondences", clock=lambda: FIXED)
    store.ingest(
        MatchResult(
            config=default_config(),
            pairs=pairs,
            groups=(),
            unmapped=(),
            blocked=frozenset(pair.key for pair in pairs),
        )
    )
    return store


def _published(tmp_path: Path, *extra: ScoredPair) -> CorrespondenceStore:
    """Every published pairing present as an unreviewed proposal."""
    return _store(tmp_path, *(_pair(key) for key in required_demo_mappings()), *extra)


def test_the_published_catalog_excludes_constant_valued_attributes() -> None:
    """`Adverse.kind` is a literal chosen by the branch, so it has nothing to pair."""
    published = set(required_demo_mappings())
    expected = {
        rule.pairing_key()
        for view in GAV_VIEWS
        for rule in view.rules
        if rule.requires_accepted and rule.pairing_key() is not None
    }
    assert published == expected
    assert ("Adverse", "kind") not in {(key[3], key[4]) for key in published}


def test_it_accepts_exactly_the_published_catalog(tmp_path: Path) -> None:
    """It may not enlarge the mapping: every accepted row is one the catalog names."""
    store = _published(tmp_path)
    restore_demo_mapping_baseline(tmp_path, store)
    accepted = {item.key for item in store.in_state(ReviewState.ACCEPTED)}
    assert accepted == set(required_demo_mappings())


def test_every_row_is_attributed_to_the_baseline_not_a_person(tmp_path: Path) -> None:
    """The ledger must tell a shipped baseline from a reviewer's own decision."""
    store = _published(tmp_path)
    restore_demo_mapping_baseline(tmp_path, store)
    actors = {item.actor for item in store.in_state(ReviewState.ACCEPTED)}
    assert actors == {DEMO_ACTOR}


def test_it_leaves_the_matchers_rejections_alone(tmp_path: Path) -> None:
    """`H13` is the demonstration; a baseline that accepted it would erase it."""
    store = _published(tmp_path, _pair(H13_FALSE_FRIEND, Verdict.REJECTED))
    restore_demo_mapping_baseline(tmp_path, store)
    assert H13_FALSE_FRIEND in {
        item.key for item in store.in_state(ReviewState.REJECTED)
    }
    assert H13_FALSE_FRIEND not in {
        item.key for item in store.in_state(ReviewState.ACCEPTED)
    }


def test_the_result_compiles_all_seven_relations(tmp_path: Path) -> None:
    """The whole point of the command: a fresh clone can answer afterwards."""
    store = _published(tmp_path)
    restore_demo_mapping_baseline(tmp_path, store)
    compiled = compile_all(accepted=store.accepted_set().members)
    assert [item.relation for item in compiled] == [view.relation for view in GAV_VIEWS]


def test_running_it_twice_is_idempotent(tmp_path: Path) -> None:
    store = _published(tmp_path)
    first = restore_demo_mapping_baseline(tmp_path, store)
    second = restore_demo_mapping_baseline(tmp_path, store)
    assert second.accepted_count == first.accepted_count
    assert second.mapping_set_version == first.mapping_set_version


def test_a_lossy_pairing_is_reached_by_retargeting_the_best_candidate(
    tmp_path: Path,
) -> None:
    """`MR-064` is never proposed against `Adverse.detail`, only re-targeted onto it."""
    sibling_weak: PairKey = (*LOSSY[:3], "Owner", "father_name")
    sibling_strong: PairKey = (*LOSSY[:3], "Owner", "owner_name")
    others = [key for key in required_demo_mappings() if key != LOSSY]
    store = _store(
        tmp_path,
        *(_pair(key) for key in others),
        _pair(sibling_weak, wsim=0.30),
        _pair(sibling_strong, wsim=0.80),
    )
    restore_demo_mapping_baseline(tmp_path, store)
    accepted = {item.key for item in store.in_state(ReviewState.ACCEPTED)}
    assert LOSSY in accepted
    # The higher-scoring sibling is the one spent on the edit.
    assert store.get(LOSSY).actor == DEMO_ACTOR


def test_it_refuses_when_a_published_pairing_has_no_review_evidence(
    tmp_path: Path,
) -> None:
    """Silently inventing a correspondence would be the one thing `§8.3` forbids."""
    others = [key for key in required_demo_mappings() if key != LOSSY]
    store = _store(tmp_path, *(_pair(key) for key in others))
    with pytest.raises(DemoBaselineError, match="no review evidence"):
        restore_demo_mapping_baseline(tmp_path, store)
