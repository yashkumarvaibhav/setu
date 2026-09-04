"""`docs/05-matching-mapping.md` must not drift from the matcher (`SETU-0027`).

A rubric document is the one artifact nobody re-reads once it is written, and
it is graded. Weights, precision, recall, the ablation, the C§4.6 scores and
the H13 rejections are checked here against the running matcher. If the
config, the gold set or the combiner changes, this fails instead of the
document quietly becoming wrong.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from match.config import default_config
from match.gate import H13_BLOCKLIST, SOURCE_FALSE_FRIENDS
from match.global_schema import MEDIATED_SCHEMA
from match.gold import GOLD_SET
from match.lsim import jaccard, lsim, token_set_similarity
from match.offline import FIVE_DESCRIPTORS, offline_profiles
from match.report import format_report
from match.review import probe_set_delta
from match.tokens import drop_stops, expand, token_set, tokenize
from match.wsim import metrics_against_gold, run_matcher

APP_ROOT = Path(__file__).resolve().parents[2]
DOC = APP_ROOT / "docs" / "05-matching-mapping.md"


def _lecture_tokens(name: str) -> frozenset[str]:
    rewritten = tuple("customer" if token == "cust" else token for token in tokenize(name))
    return drop_stops(expand(rewritten))


def _interim_canon_vrn(value: object) -> str:
    return "".join(ch for ch in str(value) if ch.isalnum()).upper()


@pytest.fixture(scope="module")
def text() -> str:
    return DOC.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def result():
    return run_matcher(
        FIVE_DESCRIPTORS,
        MEDIATED_SCHEMA,
        profiles=offline_profiles(),
        config=default_config(APP_ROOT),
        normalize=_interim_canon_vrn,
    )


@pytest.fixture(scope="module")
def metrics(result):
    return metrics_against_gold(result)


def test_the_document_states_rubric_item_5_on_the_first_line(text: str) -> None:
    """A TA grading item 5 should not have to search for where matching is described."""
    assert text.splitlines()[0] == (
        "**Rubric item 5 — schema matching / mapping algorithm.**"
    )


def test_the_document_contains_the_published_formula(text: str) -> None:
    assert "Wsim(a, b) = w_L·Lsim(a, b) + w_S·Ssim(a, b) + w_I·Isim(a, b)" in text
    assert "w_L + w_S + w_I = 1" in text


def test_the_weights_in_the_document_equal_the_weights_in_the_config(text: str) -> None:
    """Owner check step 2. The scorer reads the file; the report must quote it."""
    config = default_config(APP_ROOT)
    for line in (
        f"w_L = {config.w_L:.2f}",
        f"w_S = {config.w_S:.2f}",
        f"w_I = {config.w_I:.2f}",
        f"propose = {config.propose:.2f}",
        f"reject = {config.reject:.2f}",
    ):
        assert line in text
        assert line in (APP_ROOT / "config" / "matcher.toml").read_text(encoding="utf-8")


def test_precision_and_recall_match_the_running_matcher(text: str, metrics) -> None:
    assert f"precision  {metrics.precision:.3f}" in text
    assert f"recall     {metrics.recall:.3f}" in text
    assert metrics.labelled == len(GOLD_SET) == 60


def test_the_ablation_table_matches_the_running_matcher(text: str, metrics) -> None:
    ablation = metrics.ablation
    assert (
        f"| `Lsim` | {ablation.linguistic.precision:.3f} | "
        f"{ablation.linguistic.recall:.3f} |"
    ) in text
    assert (
        f"| `Lsim + Ssim` | {ablation.plus_structural.precision:.3f} | "
        f"{ablation.plus_structural.recall:.3f} |"
    ) in text
    assert (
        f"| `Lsim + Ssim + Isim` | {ablation.hybrid.precision:.3f} | "
        f"{ablation.hybrid.recall:.3f} |"
    ) in text


def test_the_owner_check_command_is_the_one_that_exists(text: str, result, metrics) -> None:
    assert "uv run python -m src.match.report" in text
    report = format_report(result, metrics)
    assert "group  Vehicle.vrn" in report
    for _source_id, _relation, attribute in (
        ("anpr", "plate_reads", "plate_text"),
        ("insurance", "policy", "vehicle_regn"),
        ("rto", "registration", "registration_mark"),
        ("theft", "theft_report", "veh_reg_num"),
        ("morth", "enforcement_case", "vehicle_id"),
    ):
        assert attribute in text


def test_cs46_worked_example_uses_the_measured_numbers_not_the_slide(text: str) -> None:
    """`D-029`: the slide is pedagogical; the document quotes what Lsim actually scores."""
    cust = token_set_similarity(
        _lecture_tokens("CustID"), _lecture_tokens("CustomerNumber")
    )
    name = lsim("Name", "FullName")
    address = lsim("Address", "Location")
    assert f"**{cust:.3f}**" in text
    assert f"**{name:.3f}**" in text
    assert f"**{address:.3f}**" in text
    assert jaccard(token_set("Address"), token_set("Location")) == 0.0
    assert "D-029" in text
    assert "Address" in text and "Location" in text


def test_the_normalization_delta_matches_the_probe_set(text: str) -> None:
    delta = probe_set_delta(offline_profiles())
    assert delta is not None
    assert delta.raw is not None and delta.normalized is not None
    assert f"{delta.raw:.3f}" in text
    assert f"{delta.normalized:.3f}" in text
    assert "0.000 → 0.992" in text
    aligned = [pair for pair in delta.pairs if pair.already_aligned]
    assert len(aligned) == 1
    assert f"{aligned[0].raw:.3f}" in text
    assert "gain 0.000" in text


def test_the_document_shows_an_accepted_and_a_rejected_correspondence(text: str) -> None:
    assert "rto.registration.registration_mark → Vehicle.vrn" in text
    assert "examiner` accepted" in text
    assert "insurance.policy.pol_status → Adverse.resolution" in text
    assert "examiner` rejected" in text


def test_h13_false_friends_appear_with_reasons(text: str, result) -> None:
    """Owner check step 3: the rejected status pairs, with reasons, not just a count."""
    for pair in H13_BLOCKLIST:
        assert pair[2] in text, pair
        assert pair[4] in text, pair
        scored = result.score_for(pair)
        assert scored is not None
        assert scored.demotions
        assert "H13" in scored.demotions[0]
    assert "three columns called status, none equivalent" in text
    assert "theft.recovery_status ↔ insurance.pol_status" in text
    for left, right in SOURCE_FALSE_FRIENDS:
        assert left[0] in text and right[0] in text
    spectacular = result.score_for(
        ("morth", "enforcement_case", "status", "Adverse", "resolution")
    )
    assert spectacular is not None
    assert f"{spectacular.wsim:.3f}" in text
    assert "morth.enforcement_case.status" in text
    assert "Adverse.resolution" in text


def test_vehicle_vrn_proposed_scores_in_the_document_match_the_matcher(
    text: str, result
) -> None:
    group = result.group("Vehicle", "vrn")
    assert group is not None
    shared = {
        ("anpr", "plate_reads", "plate_text"),
        ("insurance", "policy", "vehicle_regn"),
        ("rto", "registration", "registration_mark"),
        ("theft", "theft_report", "veh_reg_num"),
        ("morth", "enforcement_case", "vehicle_id"),
    }
    for member in group.members:
        key = (member.source_id, member.source_relation, member.source_attribute)
        if key not in shared:
            continue
        assert f"{member.wsim:.3f}" in text, member.describe()


def test_every_plate_the_document_shows_is_from_the_reserved_block(text: str) -> None:
    """`§6.4` — a rubric document is the most-read file in the repo."""
    for match in re.findall(
        r"\b([A-Za-z]{2}[ -]?\d[A-Za-z][ -]?[A-Za-z]{2}[ -]?\d{4})\b", text
    ):
        assert match.upper().replace(" ", "").replace("-", "").startswith("ZZ"), match
