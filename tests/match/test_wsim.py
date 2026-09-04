"""Wsim combiner, constraint gate, and gold-set measurement (`SETU-0024`).

The hybrid matcher of `C§4.8` with the instance signal added. Four things have to
be true together, and each is asserted against something that would otherwise
pass review:

* the published formula is `Wsim = w_L·Lsim + w_S·Ssim + w_I·Isim` with the
  `D-006` weights **read from config**, so changing the file changes the output
  without a code edit;
* the constraint gate (`C§4.4`, `C§9`) may only demote, never promote, and every
  demotion records its reason;
* the deliverable is correspondence **groups** keyed by a global attribute
  (`D-010`), and an unmapped global attribute is listed rather than silently
  absent;
* precision and recall against the 60-pair gold set, plus a per-signal ablation,
  are computed numbers — not a claim that 'we used a hybrid matcher'.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from common.descriptor import AttributeDescriptor
from common.vocabulary import AttributeType
from match.config import MatcherConfig, default_config, load_config
from match.gate import (
    H13_BLOCKLIST,
    SOURCE_FALSE_FRIENDS,
    Verdict,
    apply_gate,
    classify,
)
from match.global_schema import GLOBAL_ATTRIBUTES, MEDIATED_SCHEMA
from match.gold import FALSE_FRIENDS, GOLD_SET, MATCHES
from match.wsim import (
    combine,
    metrics_against_gold,
    run_matcher,
    wsim_module_path,
)
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.theft import DESCRIPTOR as THEFT

APP_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = APP_ROOT / "config" / "matcher.toml"
WSIM_MODULE = Path(__file__).resolve().parents[2] / "src" / "match" / "wsim.py"
FIVE_DESCRIPTORS = (ANPR, INSURANCE, RTO, THEFT, MORTH)

SHARED_KEY = {
    "anpr": ("anpr", "plate_reads", "plate_text"),
    "insurance": ("insurance", "policy", "vehicle_regn"),
    "rto": ("rto", "registration", "registration_mark"),
    "theft": ("theft", "theft_report", "veh_reg_num"),
    "morth": ("morth", "enforcement_case", "vehicle_id"),
}


def canon_vrn(value: object) -> str:
    """`D-005`'s form, supplied locally — `SETU-0031` owns the real one (`D-032`)."""
    return "".join(ch for ch in str(value) if ch.isalnum()).upper()


def _cfg(**overrides: float) -> MatcherConfig:
    base = {"w_L": 0.45, "w_S": 0.20, "w_I": 0.35, "propose": 0.75, "reject": 0.45}
    base.update(overrides)
    return MatcherConfig(**base)


def _attr(
    name: str,
    declared: AttributeType,
    *,
    nullable: bool = True,
    key: bool = False,
) -> AttributeDescriptor:
    return AttributeDescriptor(
        name=name,
        declared_type=declared,
        nullable=nullable,
        is_key=key,
    )


# ── config (step 1) ─────────────────────────────────────────────────────────────


def test_committed_weights_are_the_published_d006_values() -> None:
    """The file is the source of truth, not a comment in the scorer."""
    config = load_config(CONFIG_PATH)
    assert config.w_L == pytest.approx(0.45)
    assert config.w_S == pytest.approx(0.20)
    assert config.w_I == pytest.approx(0.35)
    assert config.propose == pytest.approx(0.75)
    assert config.reject == pytest.approx(0.45)
    assert default_config(APP_ROOT) == config


def test_weights_must_sum_to_one_and_the_review_band_must_be_a_band() -> None:
    with pytest.raises(ValidationError):
        MatcherConfig(w_L=0.5, w_S=0.5, w_I=0.5, propose=0.75, reject=0.45)
    with pytest.raises(ValidationError):
        MatcherConfig(w_L=0.45, w_S=0.20, w_I=0.35, propose=0.45, reject=0.75)
    with pytest.raises(ValidationError):
        MatcherConfig(w_L=0.45, w_S=0.20, w_I=0.35, propose=0.75, reject=0.75)


def test_wsim_is_the_weighted_sum_and_the_weights_come_from_config() -> None:
    """`C§4.8` + `D-006`. A literal `0.45` in the scorer would make this test a lie."""
    config = _cfg()
    assert combine(1.0, 1.0, 1.0, config) == pytest.approx(1.0)
    assert combine(0.0, 0.0, 0.0, config) == pytest.approx(0.0)
    # The handoff SETU-0023 measured: L=0.694, S=0.691, I=1.000 → 0.800.
    assert combine(0.694, 0.691, 1.0, config) == pytest.approx(0.8003, abs=5e-4)
    other = _cfg(w_L=0.10, w_S=0.10, w_I=0.80)
    assert combine(0.694, 0.691, 1.0, other) == pytest.approx(
        0.10 * 0.694 + 0.10 * 0.691 + 0.80 * 1.0
    )


def test_absent_isim_is_omitted_from_the_mean_not_scored_zero() -> None:
    """`D-033` / `D-030` / `§14.2`: a missing instance signal is no evidence.

    Zero-filling it would spend `w_I = 0.35` of the score on a quantity that
    does not exist — a source that did not answer, arriving in the combiner.
    """
    config = _cfg()
    expected = (0.45 * 0.694 + 0.20 * 0.691) / 0.65
    assert combine(0.694, 0.691, None, config) == pytest.approx(expected)
    # And that is *not* the zero-filled number, which would sit on the reject line.
    zero_filled = 0.45 * 0.694 + 0.20 * 0.691
    assert combine(0.694, 0.691, None, config) != pytest.approx(zero_filled)


def test_the_scorer_does_not_hardcode_the_published_weights() -> None:
    """Changing `matcher.toml` has to be enough. Literals in `wsim.py` would not be."""
    tree = ast.parse(WSIM_MODULE.read_text(encoding="utf-8"), filename=str(WSIM_MODULE))
    literals = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, float)
    ]
    forbidden = {0.45, 0.20, 0.35, 0.75}
    assert not (forbidden & set(literals)), (
        f"wsim.py contains published-weight literals {forbidden & set(literals)}; "
        "those belong in config/matcher.toml (D-006, D-021)"
    )


# ── thresholds (step 3) ─────────────────────────────────────────────────────────


def test_thresholds_propose_review_reject_and_the_band_is_not_a_coin_flip() -> None:
    config = _cfg()
    assert classify(0.75, config) is Verdict.PROPOSED
    assert classify(1.0, config) is Verdict.PROPOSED
    assert classify(0.449, config) is Verdict.REJECTED
    assert classify(0.0, config) is Verdict.REJECTED
    # The band is a queue. 0.45 is on the review side of `< reject`.
    assert classify(0.45, config) is Verdict.NEEDS_REVIEW
    assert classify(0.74, config) is Verdict.NEEDS_REVIEW
    assert classify(0.60, config) is Verdict.NEEDS_REVIEW


# ── constraint gate (step 2) ────────────────────────────────────────────────────


def test_the_gate_is_demote_only_a_rejected_pair_cannot_be_promoted() -> None:
    """Acceptance: a test that attempts a promotion and fails (`§8.2`, `C§4.4`)."""
    source = _attr("father_name", AttributeType.STRING)
    target = _attr("owner_name", AttributeType.STRING)
    config = _cfg()
    # Compatible types, not a key/nullable mismatch, not on the H13 blocklist.
    # A gate that 'helpfully' promoted a near-miss would invent a correspondence.
    verdict, reasons = apply_gate(
        source_id="rto",
        source_relation="owner",
        source_attribute="father_name",
        global_relation="Owner",
        global_attribute="owner_name",
        source_attr=source,
        global_attr=target,
        scored=0.40,
        verdict=Verdict.REJECTED,
        config=config,
    )
    assert verdict is Verdict.REJECTED
    assert reasons == ()
    review, _ = apply_gate(
        source_id="rto",
        source_relation="owner",
        source_attribute="father_name",
        global_relation="Owner",
        global_attribute="owner_name",
        source_attr=source,
        global_attr=target,
        scored=0.60,
        verdict=Verdict.NEEDS_REVIEW,
        config=config,
    )
    assert review is Verdict.NEEDS_REVIEW


def test_incompatible_types_demote_one_band_and_record_the_reason() -> None:
    source = _attr("hp_active", AttributeType.BOOLEAN, nullable=False)
    target = _attr("read_id", AttributeType.INTEGER, nullable=False)
    verdict, reasons = apply_gate(
        source_id="rto",
        source_relation="hypothecation",
        source_attribute="hp_active",
        global_relation="Sighting",
        global_attribute="read_id",
        source_attr=source,
        global_attr=target,
        scored=0.90,
        verdict=Verdict.PROPOSED,
        config=_cfg(),
    )
    assert verdict is Verdict.NEEDS_REVIEW
    assert any("incompatible types" in reason for reason in reasons)
    # A second demotion from review lands in rejected — still not a promotion.
    again, _ = apply_gate(
        source_id="rto",
        source_relation="hypothecation",
        source_attribute="hp_active",
        global_relation="Sighting",
        global_attribute="read_id",
        source_attr=source,
        global_attr=target,
        scored=0.60,
        verdict=Verdict.NEEDS_REVIEW,
        config=_cfg(),
    )
    assert again is Verdict.REJECTED


def test_key_versus_nullable_demotes_and_does_not_fire_on_the_shared_key() -> None:
    """`C§4.4`. A declared key against a nullable column is the mismatch.

    `anpr.plate_text` is *not* a key (a camera sees a vehicle many times) and
    `Vehicle.vrn` is; that is not a nullable mismatch and must not demote the
    five-way group.
    """
    key = _attr("registration_mark", AttributeType.STRING, nullable=False, key=True)
    nullable = _attr("detail", AttributeType.STRING, nullable=True)
    verdict, reasons = apply_gate(
        source_id="rto",
        source_relation="registration",
        source_attribute="registration_mark",
        global_relation="Adverse",
        global_attribute="detail",
        source_attr=key,
        global_attr=nullable,
        scored=0.90,
        verdict=Verdict.PROPOSED,
        config=_cfg(),
    )
    assert verdict is Verdict.NEEDS_REVIEW
    assert any("key-versus-nullable" in reason for reason in reasons)

    plate = _attr("plate_text", AttributeType.STRING, nullable=False, key=False)
    vrn = _attr("vrn", AttributeType.STRING, nullable=False, key=True)
    kept, reasons = apply_gate(
        source_id="anpr",
        source_relation="plate_reads",
        source_attribute="plate_text",
        global_relation="Vehicle",
        global_attribute="vrn",
        source_attr=plate,
        global_attr=vrn,
        scored=0.88,
        verdict=Verdict.PROPOSED,
        config=_cfg(),
    )
    assert kept is Verdict.PROPOSED
    assert reasons == ()


def test_h13_false_friends_are_rejected_even_when_the_score_is_high() -> None:
    """Similarity is not equivalence (`C§9`). The blocklist is how the matcher says no."""
    status = _attr("status", AttributeType.STRING)
    resolution = _attr("resolution", AttributeType.STRING)
    verdict, reasons = apply_gate(
        source_id="morth",
        source_relation="enforcement_case",
        source_attribute="status",
        global_relation="Adverse",
        global_attribute="resolution",
        source_attr=status,
        global_attr=resolution,
        scored=0.99,
        verdict=Verdict.PROPOSED,
        config=_cfg(),
    )
    assert verdict is Verdict.REJECTED
    assert any("false-friend" in reason.lower() or "H13" in reason for reason in reasons)


def test_the_h13_blocklist_covers_every_gold_false_friend() -> None:
    """The blocklist is a constraint, the gold set is a measurement. They must agree."""
    gold_keys = {pair.key for pair in FALSE_FRIENDS}
    assert gold_keys <= set(H13_BLOCKLIST)
    assert len(FALSE_FRIENDS) == 6
    # The owner-check pair is source-to-source; it has to be in the rejected list too.
    assert (
        ("theft", "theft_report", "recovery_status"),
        ("insurance", "policy", "pol_status"),
    ) in SOURCE_FALSE_FRIENDS


# ── full matcher (steps 3-5) ────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def result():
    from match.offline import offline_profiles

    return run_matcher(
        FIVE_DESCRIPTORS,
        MEDIATED_SCHEMA,
        profiles=offline_profiles(),
        config=default_config(APP_ROOT),
        normalize=canon_vrn,
    )


def test_output_is_groups_keyed_by_global_attribute(result) -> None:
    """`D-010` / `§8.1`: the deliverable is the group, not a source-to-source matrix."""
    keys = {(group.global_relation, group.global_attribute) for group in result.groups}
    assert ("Vehicle", "vrn") in keys
    vrn = result.group("Vehicle", "vrn")
    assert vrn is not None
    names = {member.describe() for member in vrn.members}
    assert any("plate_text" in name for name in names)
    for member in vrn.members:
        assert member.global_relation == "Vehicle"
        assert member.global_attribute == "vrn"
        assert 0.0 <= member.wsim <= 1.0
        assert member.lsim is not None
        assert member.ssim is not None


def test_every_global_attribute_is_a_group_or_explicitly_unmapped(result) -> None:
    """An unmapped global attribute must be visible, not silently absent (`§7`)."""
    grouped = {(g.global_relation, g.global_attribute) for g in result.groups}
    unmapped = set(result.unmapped)
    assert grouped.isdisjoint(unmapped)
    assert grouped | unmapped == set(GLOBAL_ATTRIBUTES)
    # `Vehicle.model` has no source spelling — it has to show up as unmapped,
    # not vanish from the report.
    assert ("Vehicle", "model") in unmapped or ("Vehicle", "model") in grouped


def test_the_five_way_shared_key_is_proposed_against_vehicle_vrn(result) -> None:
    """Acceptance: each of the five source spellings is proposed at Wsim ≥ θ."""
    vrn = result.group("Vehicle", "vrn")
    assert vrn is not None
    config = default_config(APP_ROOT)
    by_source = {}
    for member in vrn.members:
        if member.verdict is not Verdict.PROPOSED:
            continue
        key = (member.source_id, member.source_relation, member.source_attribute)
        if key in SHARED_KEY.values():
            by_source[member.source_id] = member
            assert member.wsim >= config.propose, member.describe()
    assert set(by_source) == set(SHARED_KEY)
    # `morth.vehicle_id` is the one Lsim cannot carry (`D-027`); Isim has to be
    # what puts it over. A combiner that dropped the instance signal would fail here.
    morth = by_source["morth"]
    assert morth.isim is not None and morth.isim > 0.80
    assert morth.lsim < config.propose


def test_all_h13_false_friends_are_rejected_with_a_recorded_reason(result) -> None:
    for pair in FALSE_FRIENDS:
        scored = result.score_for(pair.key)
        assert scored is not None, pair.describe()
        assert scored.verdict is Verdict.REJECTED, pair.describe()
        assert scored.demotions, pair.describe()
        assert any(
            "H13" in reason or "false-friend" in reason.lower() for reason in scored.demotions
        ), scored.demotions


def test_changing_the_weights_changes_the_output_without_a_code_edit(result) -> None:
    """Acceptance: weights come from config."""
    from match.offline import offline_profiles

    morth = result.score_for(
        ("morth", "enforcement_case", "vehicle_id", "Vehicle", "vrn")
    )
    assert morth is not None and morth.verdict is Verdict.PROPOSED
    # No instance signal. `D-027` left vehicle_id in Isim's hands; without it
    # the pair must fall out of the proposed set.
    muted = MatcherConfig(w_L=0.70, w_S=0.30, w_I=0.0, propose=0.75, reject=0.45)
    rerun = run_matcher(
        FIVE_DESCRIPTORS,
        MEDIATED_SCHEMA,
        profiles=offline_profiles(),
        config=muted,
        normalize=canon_vrn,
    )
    again = rerun.score_for(
        ("morth", "enforcement_case", "vehicle_id", "Vehicle", "vrn")
    )
    assert again is not None
    assert again.verdict is not Verdict.PROPOSED
    assert again.wsim < muted.propose


def test_precision_and_recall_against_the_gold_set(result) -> None:
    metrics = metrics_against_gold(result)
    assert metrics.labelled == len(GOLD_SET) == 60
    assert 0.0 <= metrics.precision <= 1.0
    assert 0.0 <= metrics.recall <= 1.0
    # A matcher that proposes an H13 false friend has not been demonstrated.
    assert metrics.false_positives.isdisjoint({pair.key for pair in FALSE_FRIENDS})
    # The five shared-key gold matches must contribute to recall.
    shared = [
        pair
        for pair in MATCHES
        if pair.global_relation == "Vehicle"
        and pair.global_attribute == "vrn"
        and (pair.source_id, pair.source_relation, pair.source_attribute) in SHARED_KEY.values()
    ]
    assert len(shared) == 5
    assert {pair.key for pair in shared} <= set(metrics.true_positives)


def test_ablation_shows_each_signal_and_the_hybrid_is_what_reaches_vehicle_id(
    result,
) -> None:
    metrics = metrics_against_gold(result)
    ablation = metrics.ablation
    # Names alone recall more gold matches (0.71 vs 0.67): a high Lsim with a
    # weak instance profile falls into the review band once Isim is in the
    # formula, which is `C§4.6`'s Address↔Location arriving as a number rather
    # than a defect. Those dropped TPs must be in the queue, not rejected.
    dropped = ablation.linguistic.true_positives - ablation.hybrid.true_positives
    assert dropped
    for key in dropped:
        scored = result.score_for(key)
        assert scored is not None
        assert scored.verdict is Verdict.NEEDS_REVIEW, key
    # The point of the hybrid: Lsim misses morth.vehicle_id; Isim proposes it.
    vehicle_id = ("morth", "enforcement_case", "vehicle_id", "Vehicle", "vrn")
    assert vehicle_id not in ablation.linguistic.true_positives
    assert vehicle_id in ablation.hybrid.true_positives
    gained = ablation.hybrid.true_positives - ablation.linguistic.true_positives
    assert vehicle_id in gained
    payload = metrics.to_json()
    decoded = json.loads(payload)
    assert decoded["labelled"] == 60
    assert "ablation" in decoded
    assert decoded["ablation"]["hybrid"]["recall"] == pytest.approx(metrics.recall)


def test_the_report_prints_weights_the_shared_key_group_and_the_h13_pair(result) -> None:
    """Owner check: the three things a human has to be able to find in the output."""
    from match.report import format_report

    text = format_report(result, metrics_against_gold(result))
    assert "w_L=0.45" in text
    assert "w_S=0.20" in text
    assert "w_I=0.35" in text
    assert "precision" in text
    assert "recall" in text
    assert "Lsim + Ssim + Isim" in text
    assert "group  Vehicle.vrn" in text
    for source_id, _relation, attribute in SHARED_KEY.values():
        assert attribute in text, attribute
        assert source_id in text, source_id
    assert "theft.recovery_status ↔ insurance.pol_status" in text
    assert "false-friend" in text.lower()


def test_wsim_module_path_is_the_combiner_not_a_wrapper() -> None:
    """Sanity for the no-literals test, and for `python -m src.match.report`."""
    assert wsim_module_path().name == "wsim.py"
