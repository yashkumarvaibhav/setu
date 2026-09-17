"""Correspondence store and review gate (`SETU-0025`, `§8.3`, `C§4.11`, `C§6`).

The matcher proposes; a human decides; only accepted pairings compile. Each
assertion below is one of those claims against a case that would otherwise
pass review — a compiler that saw a `PROPOSED` pair, a re-run that dropped a
human rejection, a content hash that moved because a score did.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from common.descriptor import AttributeDescriptor
from common.profile import AlphabetComposition, AttributeProfile
from common.vocabulary import AttributeType
from match.gate import Verdict
from match.global_schema import MEDIATED_SCHEMA
from match.review import ProbeDelta, probe_set_delta, queue_document
from match.store import (
    CorrespondenceStore,
    IncompleteMapping,
    QueueMetrics,
    ReviewState,
    content_hash_of,
    members_from,
)
from match.wsim import MatchResult, ScoredPair, default_config
from mediator.app import create_app

FIXED = datetime(2026, 9, 4, 18, 0, tzinfo=UTC)

RTO_VRN = (
    "rto",
    "registration",
    "registration_mark",
    "Vehicle",
    "vrn",
)
THEFT_STATUS = (
    "theft",
    "theft_report",
    "recovery_status",
    "InsuranceCover",
    "cover_status",
)
ANPR_PLATE = (
    "anpr",
    "plate_reads",
    "plate_text",
    "Vehicle",
    "vrn",
)
INSURANCE_VALID_TO = (
    "insurance",
    "policy",
    "end_dt",
    "InsuranceCover",
    "valid_to",
)
INSURANCE_POLICY_NO = (
    "insurance",
    "policy",
    "policy_no",
    "InsuranceCover",
    "policy_no",
)
INSURANCE_COVER_TYPE = (
    "insurance",
    "policy",
    "cover_type",
    "InsuranceCover",
    "cover_type",
)
MORTH_OPENED_ON = (
    "morth",
    "challan",
    "issued_on",
    "Enforcement",
    "opened_on",
)


def _attr(name: str) -> AttributeDescriptor:
    return AttributeDescriptor(
        name=name, declared_type=AttributeType.STRING, nullable=False
    )


def _scored(
    key: tuple[str, str, str, str, str] = RTO_VRN,
    *,
    lsim: float = 0.90,
    ssim: float = 0.80,
    isim: float | None = 0.95,
    wsim: float = 0.89,
    verdict: Verdict = Verdict.PROPOSED,
    demotions: tuple[str, ...] = (),
) -> ScoredPair:
    source_id, source_relation, source_attribute, global_relation, global_attribute = key
    return ScoredPair(
        source_id=source_id,
        source_relation=source_relation,
        source_attribute=source_attribute,
        global_relation=global_relation,
        global_attribute=global_attribute,
        lsim=lsim,
        ssim=ssim,
        isim=isim,
        wsim=wsim,
        verdict=verdict,
        demotions=demotions,
        source_attr=_attr(source_attribute),
        global_attr=_attr(global_attribute),
    )


def _result(*pairs: ScoredPair) -> MatchResult:
    return MatchResult(
        config=default_config(),
        pairs=pairs,
        groups=(),
        unmapped=(),
        blocked=frozenset(pair.key for pair in pairs),
    )


def _store(tmp_path: Path) -> CorrespondenceStore:
    return CorrespondenceStore(tmp_path, clock=lambda: FIXED)


def _profile(relation: str, attribute: str, samples: tuple[str, ...]) -> AttributeProfile:
    lengths = {len(value): 1 for value in samples}
    # histogram must cover every non-null value
    counted: dict[int, int] = {}
    for value in samples:
        counted[len(value)] = counted.get(len(value), 0) + 1
    del lengths
    return AttributeProfile(
        relation=relation,
        attribute=attribute,
        row_count=len(samples),
        null_count=0,
        distinct_count=len(set(samples)),
        min_value=min(samples) if samples else None,
        max_value=max(samples) if samples else None,
        length_histogram=counted,
        alphabet=AlphabetComposition(
            digits=0.5, letters_upper=0.5, letters_lower=0.0, whitespace=0.0, other=0.0
        ),
        sample_values=samples,
    )


# ── model ───────────────────────────────────────────────────────────────────────


def test_a_correspondence_carries_the_three_scores_the_verdict_and_samples(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    profiles = {
        ("rto", "registration", "registration_mark"): _profile(
            "registration", "registration_mark", ("DL-8C-AB-1234", "DL-8C-AB-1235")
        )
    }
    store.ingest(
        _result(_scored(demotions=("H13 false-friend blocklist: status",))),
        profiles=profiles,
    )
    item = store.get(RTO_VRN)
    assert item.lsim == pytest.approx(0.90)
    assert item.ssim == pytest.approx(0.80)
    assert item.isim == pytest.approx(0.95)
    assert item.wsim == pytest.approx(0.89)
    assert item.matcher_verdict == Verdict.PROPOSED.value
    assert item.constraint_reasons == ("H13 false-friend blocklist: status",)
    assert item.source_samples == ("DL-8C-AB-1234", "DL-8C-AB-1235")
    assert item.state is ReviewState.PROPOSED
    assert item.actor is None
    assert item.decided_at is None


def test_matcher_thresholds_become_review_states(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.ingest(
        _result(
            _scored(RTO_VRN, verdict=Verdict.PROPOSED),
            _scored(ANPR_PLATE, verdict=Verdict.NEEDS_REVIEW),
            _scored(THEFT_STATUS, verdict=Verdict.REJECTED, demotions=("H13",)),
        )
    )
    assert store.get(RTO_VRN).state is ReviewState.PROPOSED
    assert store.get(ANPR_PLATE).state is ReviewState.NEEDS_REVIEW
    assert store.get(THEFT_STATUS).state is ReviewState.REJECTED


def test_review_queue_prioritizes_impact_and_relation_evidence_without_promoting(
    tmp_path: Path,
) -> None:
    """Triage decides what a person sees first; the compiler still needs accept."""
    store = _store(tmp_path)
    store.ingest(
        _result(
            _scored(
                INSURANCE_VALID_TO,
                lsim=0.20,
                ssim=0.80,
                isim=0.76,
                wsim=0.736,
                verdict=Verdict.NEEDS_REVIEW,
            ),
            _scored(INSURANCE_POLICY_NO, wsim=0.94),
            _scored(INSURANCE_COVER_TYPE, wsim=0.91),
            _scored(
                MORTH_OPENED_ON,
                lsim=0.68,
                ssim=0.68,
                isim=0.68,
                wsim=0.736,
                verdict=Verdict.NEEDS_REVIEW,
            ),
        )
    )

    queue = queue_document(store)
    first = queue["needs_review"][0]
    assert first["source_attribute"] == "end_dt"
    assert float(first["review_priority"]) > 0.0
    assert any("Q2" in reason for reason in first["priority_reasons"])
    assert any("sibling" in reason for reason in first["priority_reasons"])
    assert store.get(INSURANCE_VALID_TO).state is ReviewState.NEEDS_REVIEW
    assert store.for_compiler() == ()


# ── compiler visibility ─────────────────────────────────────────────────────────


def test_only_accepted_correspondences_are_visible_to_the_compiler(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    store.ingest(
        _result(
            _scored(RTO_VRN, verdict=Verdict.PROPOSED),
            _scored(THEFT_STATUS, verdict=Verdict.REJECTED, demotions=("H13",)),
        )
    )
    assert store.for_compiler() == ()
    store.accept(RTO_VRN, "owner")
    visible = store.for_compiler()
    assert len(visible) == 1
    assert visible[0].key == RTO_VRN
    assert visible[0].state is ReviewState.ACCEPTED
    assert all(item.state is ReviewState.ACCEPTED for item in visible)
    assert THEFT_STATUS not in {item.key for item in visible}


# ── versioned accepted set ──────────────────────────────────────────────────────


def test_accepted_set_is_content_addressed_and_stable_under_rescore(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    store.ingest(_result(_scored(RTO_VRN)))
    empty_hash = store.accepted_set().content_hash
    assert empty_hash == content_hash_of(())
    store.accept(RTO_VRN, "owner")
    first = store.accepted_set()
    assert first.content_hash != empty_hash
    assert first.members[0].key == RTO_VRN
    version = store.load_version(first.content_hash)
    assert version.content_hash == first.content_hash

    store.ingest(_result(_scored(RTO_VRN, wsim=0.99, lsim=0.99)))
    assert store.accepted_set().content_hash == first.content_hash
    assert store.get(RTO_VRN).wsim == pytest.approx(0.99)
    assert store.get(RTO_VRN).state is ReviewState.ACCEPTED


def test_accepting_mints_a_new_addressable_version(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.ingest(_result(_scored(RTO_VRN), _scored(ANPR_PLATE)))
    store.accept(RTO_VRN, "owner")
    first = store.accepted_set().content_hash
    store.accept(ANPR_PLATE, "owner")
    second = store.accepted_set().content_hash
    assert first != second
    hashes = {row["content_hash"] for row in store.versions()}
    assert first in hashes
    assert second in hashes
    assert (tmp_path / "var" / "correspondences" / "HEAD").read_text(
        encoding="utf-8"
    ).strip() == second


# ── review transitions ──────────────────────────────────────────────────────────


def test_every_transition_records_actor_and_timestamp(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.ingest(_result(_scored(RTO_VRN), _scored(THEFT_STATUS)))
    accepted = store.accept(RTO_VRN, "yash")
    rejected = store.reject(THEFT_STATUS, "yash")
    assert accepted.actor == "yash"
    assert accepted.decided_at == FIXED
    assert accepted.state is ReviewState.ACCEPTED
    assert rejected.actor == "yash"
    assert rejected.decided_at == FIXED
    assert rejected.state is ReviewState.REJECTED
    with pytest.raises(ValueError, match="actor"):
        store.accept(RTO_VRN, "   ")


def test_edit_keeps_the_old_pairing_as_a_rejected_decision(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.ingest(_result(_scored(RTO_VRN)))
    revised = store.edit(
        RTO_VRN,
        "yash",
        global_attribute="chassis_no",
        note="wrong target",
    )
    assert revised.global_attribute == "chassis_no"
    assert revised.state is ReviewState.ACCEPTED
    assert revised.actor == "yash"
    assert revised.note == "wrong target"
    old = store.get(RTO_VRN)
    assert old.state is ReviewState.REJECTED
    assert "chassis_no" in old.note
    assert old.actor == "yash"


def test_decisions_survive_reload(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.ingest(_result(_scored(RTO_VRN), _scored(THEFT_STATUS)))
    store.accept(RTO_VRN, "owner")
    store.reject(THEFT_STATUS, "owner")
    digest = store.accepted_set().content_hash
    reloaded = CorrespondenceStore(tmp_path, clock=lambda: FIXED)
    assert reloaded.get(RTO_VRN).state is ReviewState.ACCEPTED
    assert reloaded.get(THEFT_STATUS).state is ReviewState.REJECTED
    assert reloaded.get(RTO_VRN).actor == "owner"
    assert reloaded.accepted_set().content_hash == digest


# ── matcher re-run is a diff ────────────────────────────────────────────────────


def test_re_run_is_a_diff_and_no_human_decision_is_lost(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.ingest(_result(_scored(RTO_VRN), _scored(THEFT_STATUS, verdict=Verdict.REJECTED)))
    store.accept(RTO_VRN, "owner")
    store.reject(THEFT_STATUS, "owner")

    # Matcher now disagrees: drops the accepted pair's score into review,
    # flips the rejected pair to proposed, and adds a new candidate.
    diff = store.ingest(
        _result(
            _scored(RTO_VRN, wsim=0.50, verdict=Verdict.NEEDS_REVIEW),
            _scored(THEFT_STATUS, verdict=Verdict.PROPOSED),
            _scored(ANPR_PLATE, verdict=Verdict.PROPOSED),
        )
    )
    assert ANPR_PLATE in diff.added
    assert RTO_VRN in diff.preserved
    assert THEFT_STATUS in diff.preserved
    assert RTO_VRN in diff.score_changed
    assert store.get(RTO_VRN).state is ReviewState.ACCEPTED
    assert store.get(THEFT_STATUS).state is ReviewState.REJECTED
    assert store.get(ANPR_PLATE).state is ReviewState.PROPOSED
    assert {item.key for item in store.for_compiler()} == {RTO_VRN}


def test_a_disappeared_attribute_stays_in_the_accepted_set(tmp_path: Path) -> None:
    """Schema drift must not silently unmap. `§16.3` names the broken rule."""
    store = _store(tmp_path)
    store.ingest(_result(_scored(RTO_VRN)))
    store.accept(RTO_VRN, "owner")
    diff = store.ingest(_result(_scored(ANPR_PLATE)))
    assert RTO_VRN in diff.disappeared
    assert store.get(RTO_VRN).state is ReviewState.ACCEPTED
    assert RTO_VRN in {item.key for item in store.for_compiler()}


# ── completeness ────────────────────────────────────────────────────────────────


def test_completeness_names_unmapped_attributes_per_relation(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.ingest(_result(_scored(RTO_VRN)))
    store.accept(RTO_VRN, "owner")
    report = store.completeness()
    vehicle = report.relation("Vehicle")
    assert "vrn" in vehicle.mapped
    assert "make" in vehicle.unmapped
    assert vehicle.complete is False
    assert report.complete is False
    owner = report.relation("Owner")
    assert owner.mapped == ()
    assert "owner_name" in owner.unmapped
    with pytest.raises(IncompleteMapping, match=r"Vehicle\.make"):
        report.require("Vehicle")


def test_completeness_is_the_accepted_set_not_the_matcher_groups(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    store.ingest(_result(_scored(RTO_VRN, verdict=Verdict.PROPOSED)))
    vehicle = store.completeness().relation("Vehicle")
    assert "vrn" in vehicle.unmapped
    store.accept(RTO_VRN, "owner")
    assert "vrn" in store.completeness().relation("Vehicle").mapped


def test_every_global_relation_appears_in_the_completeness_report(
    tmp_path: Path,
) -> None:
    report = _store(tmp_path).completeness()
    names = {item.relation for item in report.relations}
    assert names == {relation.name for relation in MEDIATED_SCHEMA.relations}


# ── metrics on the queue ────────────────────────────────────────────────────────


def test_unmeasured_precision_is_absent_not_zero(tmp_path: Path) -> None:
    """`§14.2` arriving in the review header: not run ≠ measured-and-failed."""
    store = _store(tmp_path)
    document = queue_document(store)
    assert document["precision"] is None
    assert document["recall"] is None
    assert document["probe_set_delta"] is None
    assert document["precision"] != 0.0


def test_queue_surfaces_precision_recall_and_the_probe_delta(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.ingest(
        _result(_scored(RTO_VRN)),
        metrics=QueueMetrics(precision=1.0, recall=0.667, labelled=60),
        probe=ProbeDelta(raw=0.0, normalized=0.96, pairs=()).to_dict(),
    )
    document = queue_document(store)
    assert document["precision"] == pytest.approx(1.0)
    assert document["recall"] == pytest.approx(0.667)
    assert document["labelled"] == 60
    assert document["probe_set_delta"] is not None
    assert document["probe_set_delta"]["raw"] == pytest.approx(0.0)
    assert document["probe_set_delta"]["normalized"] == pytest.approx(0.96)
    assert document["proposed"][0]["lsim"] == pytest.approx(0.90)
    assert document["proposed"][0]["ssim"] == pytest.approx(0.80)
    assert document["proposed"][0]["isim"] == pytest.approx(0.95)


def test_probe_set_delta_is_the_setu_0023_number() -> None:
    from match.offline import offline_profiles

    delta = probe_set_delta(offline_profiles())
    assert delta is not None
    assert delta.raw is not None
    assert delta.normalized is not None
    assert delta.raw < 0.30
    assert delta.normalized > 0.95
    assert delta.gain == pytest.approx(delta.normalized - delta.raw)
    aligned = [pair for pair in delta.pairs if pair.already_aligned]
    assert len(aligned) == 1
    assert aligned[0].gain == pytest.approx(0.0)


def test_probe_set_delta_is_none_when_the_shared_key_did_not_answer() -> None:
    """A missing profile is not an overlap of zero (`§14.2`)."""
    assert probe_set_delta({}) is None
    only_rto = {
        ("rto", "registration", "registration_mark"): _profile(
            "registration", "registration_mark", ("DL-8C-AB-1234",)
        )
    }
    assert probe_set_delta(only_rto) is None


def test_accepted_payload_excludes_scores_from_the_hash() -> None:
    store_a = members_from(())
    assert content_hash_of(store_a) == content_hash_of(())


# ── review API ──────────────────────────────────────────────────────────────────


def _client(tmp_path: Path, store: CorrespondenceStore | None = None) -> TestClient:
    held = store if store is not None else _store(tmp_path)
    return TestClient(create_app(tmp_path, store=held, autorun=False, require_token=False))


def test_queue_endpoint_returns_proposed_pairs_with_three_sub_scores(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    store.ingest(
        _result(_scored(RTO_VRN), _scored(THEFT_STATUS, verdict=Verdict.REJECTED)),
        metrics=QueueMetrics(precision=1.0, recall=0.667, labelled=60),
    )
    response = _client(tmp_path, store).get("/match/queue")
    assert response.status_code == 200
    body = response.json()
    assert body["precision"] == pytest.approx(1.0)
    assert body["recall"] == pytest.approx(0.667)
    assert body["proposed"][0]["source_id"] == "rto"
    assert "lsim" in body["proposed"][0]
    assert "ssim" in body["proposed"][0]
    assert "isim" in body["proposed"][0]
    assert "wsim" in body["proposed"][0]


def test_accept_and_reject_through_the_api_survive_a_re_run(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.ingest(_result(_scored(RTO_VRN), _scored(THEFT_STATUS, verdict=Verdict.REJECTED)))
    client = _client(tmp_path, store)
    accepted = client.post(
        "/match/accept",
        json={
            "source_id": "rto",
            "source_relation": "registration",
            "source_attribute": "registration_mark",
            "global_relation": "Vehicle",
            "global_attribute": "vrn",
            "actor": "owner",
        },
    )
    rejected = client.post(
        "/match/reject",
        json={
            "source_id": "theft",
            "source_relation": "theft_report",
            "source_attribute": "recovery_status",
            "global_relation": "InsuranceCover",
            "global_attribute": "cover_status",
            "actor": "owner",
        },
    )
    assert accepted.status_code == 200
    assert accepted.json()["state"] == ReviewState.ACCEPTED.value
    assert rejected.status_code == 200
    assert rejected.json()["state"] == ReviewState.REJECTED.value

    store.ingest(
        _result(
            _scored(RTO_VRN, verdict=Verdict.NEEDS_REVIEW, wsim=0.5),
            _scored(THEFT_STATUS, verdict=Verdict.PROPOSED),
        )
    )
    queue = client.get("/match/queue").json()
    assert queue["accepted"][0]["source_attribute"] == "registration_mark"
    assert queue["rejected"][0]["source_attribute"] == "recovery_status"
    compiler = client.get("/match/accepted").json()
    assert compiler["members"][0]["source_attribute"] == "registration_mark"
    assert all(
        row["source_attribute"] != "recovery_status" for row in compiler["members"]
    )


def test_accepted_endpoint_hides_proposed_and_rejected(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.ingest(_result(_scored(RTO_VRN), _scored(THEFT_STATUS, verdict=Verdict.REJECTED)))
    store.accept(RTO_VRN, "owner")
    body = _client(tmp_path, store).get("/match/accepted").json()
    assert body["content_hash"] == store.accepted_set().content_hash
    assert [row["source_attribute"] for row in body["members"]] == ["registration_mark"]


def test_completeness_endpoint_is_the_compiler_gate(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.ingest(_result(_scored(RTO_VRN)))
    store.accept(RTO_VRN, "owner")
    body = _client(tmp_path, store).get("/match/completeness").json()
    assert body["complete"] is False
    vehicle = next(item for item in body["relations"] if item["relation"] == "Vehicle")
    assert "vrn" in vehicle["mapped"]
    assert "make" in vehicle["unmapped"]


def test_unknown_pair_is_not_found(tmp_path: Path) -> None:
    response = _client(tmp_path).post(
        "/match/accept",
        json={
            "source_id": "rto",
            "source_relation": "registration",
            "source_attribute": "no_such_column",
            "global_relation": "Vehicle",
            "global_attribute": "vrn",
            "actor": "owner",
        },
    )
    assert response.status_code == 404


def test_mediator_health_is_a_liveness_ping(tmp_path: Path) -> None:
    response = _client(tmp_path).get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "HEALTHY"
    assert response.json()["source_id"] == "mediator"
    assert "engine" not in response.json()
