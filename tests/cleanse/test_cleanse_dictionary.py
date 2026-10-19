"""SETU-0069 field-level dictionary behaviour: aliases, longest phrase, missing, negatives."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cleanse.dictionary import Dictionaries, load_dictionaries, normalize, tokens
from record_match.measures import jaro_winkler, levenshtein

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def dictionaries() -> Dictionaries:
    return load_dictionaries(ROOT / "config/cleanse/dictionaries.json")


def test_normalization_folds_case_separators_and_whitespace_only() -> None:
    assert normalize("  blu_eval ") == "BLU EVAL"
    assert normalize("Testmake-A") == "TESTMAKE A"
    assert normalize("TST.MODEL / x") == "TST MODEL X"
    assert tokens("Grand   Tourer") == ("GRAND", "TOURER")
    assert normalize(None) is None and normalize("   ") is None


def test_shipped_dictionaries_are_versioned_with_a_content_digest(
    dictionaries: Dictionaries,
) -> None:
    raw = json.loads((ROOT / "config/cleanse/dictionaries.json").read_text())
    assert dictionaries.version == raw["version"] == "cleanse-dict-1"
    assert len(dictionaries.digest) == 64
    assert set(dictionaries.fields) == {"make", "model", "colour", "body"}
    # Values the shipped dictionaries have never seen stay outside them.
    for field in dictionaries.fields.values():
        assert "BLUE" not in field.canonical or "BLU_EVAL" not in field.canonical


@pytest.mark.parametrize(
    ("field", "raw", "state", "candidate"),
    [
        ("colour", "BLUE", "canonical", "BLUE"),
        ("colour", "blue", "canonical", "BLUE"),
        ("colour", "BLU", "alias", "BLUE"),
        ("colour", "Gray", "alias", "GREY"),
        ("model", "TST MODEL", "alias", "TEST MODEL"),
        ("model", "tst_model", "alias", "TEST MODEL"),
        ("make", "Vahan", "canonical", "VAHAN"),
        ("body", "HATCHBACK", "canonical", "HATCHBACK"),
    ],
)
def test_aliases_and_canonical_values(
    dictionaries: Dictionaries, field: str, raw: str, state: str, candidate: str
) -> None:
    result = dictionaries.lookup(field, raw)
    assert (result.state, result.candidate) == (state, candidate)
    assert result.residue == ()


def test_longest_phrase_wins_over_a_shorter_prefix_entry(dictionaries: Dictionaries) -> None:
    # TESTMAKE and TESTMAKE_A are both canonical makes; "TESTMAKE A" must not be read
    # as TESTMAKE plus an unexplained residue token A.
    result = dictionaries.lookup("make", "TESTMAKE_A")
    assert (result.state, result.candidate, result.matched) == (
        "canonical",
        "TESTMAKE_A",
        "TESTMAKE A",
    )
    assert dictionaries.lookup("make", "TESTMAKE").candidate == "TESTMAKE"
    two_words = dictionaries.lookup("model", "grand tourer")
    assert (two_words.state, two_words.candidate) == ("canonical", "GRAND TOURER")


def test_partial_cover_keeps_the_unexplained_residue(dictionaries: Dictionaries) -> None:
    result = dictionaries.lookup("colour", "BLU_EVAL")
    assert result.state == "partial"
    assert result.candidate == "BLUE" and result.matched == "BLU"
    assert result.residue == ("EVAL",)
    # Whole-string fuzzy evidence is reported, but it does not resolve the value.
    assert result.score is not None and result.score < dictionaries.fuzzy.min_score


def test_ambiguous_abbreviation_lists_every_expansion(dictionaries: Dictionaries) -> None:
    result = dictionaries.lookup("model", "GT")
    assert result.state == "ambiguous" and result.candidate is None
    assert result.matched == "GT"
    assert result.alternatives == ("GRAN TOURISMO", "GRAND TOURER")


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_missing_context_is_missing_not_unknown(
    dictionaries: Dictionaries, raw: str | None
) -> None:
    result = dictionaries.lookup("colour", raw)
    assert (result.state, result.candidate, result.score) == ("missing", None, None)


def test_fuzzy_uses_the_existing_measures_and_needs_a_margin(dictionaries: Dictionaries) -> None:
    result = dictionaries.lookup("model", "TSET MODEL")
    assert (result.state, result.candidate) == ("fuzzy", "TEST MODEL")

    # Best of the canonical phrase and its alias, each 0.5 x Levenshtein + 0.5 x JW.
    def combined(phrase: str) -> float:
        return 0.5 * float(levenshtein("TSET MODEL", phrase).value) + 0.5 * float(
            jaro_winkler("TSET MODEL", phrase).value
        )

    assert combined("TEST MODEL") == pytest.approx(0.885, abs=1e-3)
    assert result.score == pytest.approx(max(combined("TEST MODEL"), combined("TST MODEL")))
    assert result.competitors[0] == ("TEST MODEL", result.score)


@pytest.mark.parametrize(
    ("field", "raw"),
    [
        ("colour", "UNKNOWN_COLOUR"),
        ("colour", "PURPLE"),
        ("make", "NOTAMAKE"),
        ("model", "XYZ"),
    ],
)
def test_clean_negatives_are_not_invented(dictionaries: Dictionaries, field: str, raw: str) -> None:
    result = dictionaries.lookup(field, raw)
    assert result.state == "unknown"
    assert result.candidate is None


def test_two_different_dictionary_values_are_not_merged(dictionaries: Dictionaries) -> None:
    result = dictionaries.lookup("colour", "BLUE RED")
    assert result.state == "multiple" and result.candidate is None
    assert result.alternatives == ("BLUE", "RED")


def test_close_but_distinct_canonical_values_stay_distinct(dictionaries: Dictionaries) -> None:
    assert dictionaries.lookup("model", "MIX").candidate == "MIX"
    assert dictionaries.lookup("model", "MIXH").candidate == "MIXH"


def test_invalid_dictionary_files_are_refused(tmp_path: Path) -> None:
    raw = json.loads((ROOT / "config/cleanse/dictionaries.json").read_text())
    raw["fields"]["colour"]["aliases"]["BLU"] = "NOT_A_COLOUR"
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="alias"):
        load_dictionaries(path)
    raw = json.loads((ROOT / "config/cleanse/dictionaries.json").read_text())
    raw["fields"]["colour"]["aliases"]["RED"] = "BLUE"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="phrase"):
        load_dictionaries(path)
