"""SETU-0065: executable, versioned conventions and reviewable component evidence."""

import dataclasses
from pathlib import Path

import pytest

from record_match.measures import (
    DEFAULT_CONFIG,
    MeasureConfig,
    compare_numeric,
    fit_tfidf,
    jaccard,
    jaro,
    levenshtein,
    load_measure_config,
    tfidf_cosine,
)

ROOT = Path(__file__).resolve().parents[2]


def test_published_config_matches_executable_defaults_and_is_packaged() -> None:
    config = load_measure_config(ROOT / "config/record-measures.toml")
    assert config == DEFAULT_CONFIG
    assert len(config.digest) == 64
    assert "!config/record-measures.toml" in (ROOT / ".dockerignore").read_text().splitlines()
    assert config.version == "record-measures-1"
    assert config.q == 2 and config.padding == "#"
    assert config.idf_mode == "smoothed_log" and config.representation == "words"
    assert config.benchmark_q_variants == (2, 3)


def test_config_is_frozen_typed_strict_and_rejects_unsupported_conventions(tmp_path) -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        DEFAULT_CONFIG.q = 3
    original = (ROOT / "config/record-measures.toml").read_text()
    for invalid in (
        original.replace('"max_floor_half_minus_one"', '"min_half"'),
        original.replace("q = 2", "q = true"),
        original + '\nunknown = "silently ignored"\n',
        original.replace('version = "record-measures-1"', 'version = ""'),
    ):
        path = tmp_path / "bad.toml"
        path.write_text(invalid)
        with pytest.raises(ValueError):
            load_measure_config(path)
    for options in (
        {"ocr_substitution_cost": -0.1},
        {"ocr_substitution_cost": float("nan")},
        {"ocr_pairs": ("OO",)},
        {"ocr_pairs": ("AB", "BC")},  # otherwise A->B->C may undercut direct A->C
        {"winkler_prefix_weight": 0.3},
        {"winkler_prefix_cap": 5},
        {"winkler_prefix_cap": 2.5},
        {"winkler_gate": float("inf")},
        {"q": True},
        {"padding": "##"},
        {"idf_mode": "undefined"},
        {"representation": "implicit"},
    ):
        with pytest.raises(ValueError):
            MeasureConfig(**options)


def test_config_digest_tracks_effective_options_and_corpus_is_frozen() -> None:
    custom = dataclasses.replace(DEFAULT_CONFIG, q=3, ocr_substitution_cost=0.2)
    assert custom.digest != DEFAULT_CONFIG.digest
    assert jaccard("dave", "dav", config=custom).q == 3
    assert jaccard("dave", "dav", config=custom).value == 3 / 8
    explicit = jaccard("dave", "dav", q=3)
    assert explicit.config_digest == dataclasses.replace(DEFAULT_CONFIG, q=3).digest
    corpus = fit_tfidf(["dave", "dav"], config=dataclasses.replace(custom, representation="qgrams"))
    assert corpus.q == 3 and corpus.representation == "qgrams"
    assert corpus.config_digest != DEFAULT_CONFIG.digest
    assert tfidf_cosine("dave", "dav", corpus=corpus).config_digest == corpus.config_digest
    with pytest.raises(dataclasses.FrozenInstanceError):
        corpus.document_count = 99


def test_all_nine_numeric_components_are_typed_and_explained_without_a_winner() -> None:
    corpus = fit_tfidf(["dave", "dav"], representation="qgrams")
    components = compare_numeric("dave", "dav", corpus=corpus)
    assert components.levenshtein.distance == 1
    assert components.weighted_levenshtein.distance == 1
    assert components.jaro.matches == 3
    assert components.jaro_winkler.prefix_length == 3
    assert components.overlap.value == 3
    assert components.jaccard.value == 1 / 2
    assert components.dice.value == 2 / 3
    assert components.ratcliff_obershelp.matched_characters == 3
    assert 0 < components.tfidf_cosine.value < 1
    assert len(dataclasses.fields(components)) == 9
    for field in dataclasses.fields(components):
        result = getattr(components, field.name)
        assert result.explanation and result.config_version and len(result.config_digest) == 64
        assert dataclasses.asdict(result)["value"] == result.value
    missing = compare_numeric(None, None, corpus=corpus)
    assert all(getattr(missing, f.name).value is None for f in dataclasses.fields(missing))


def test_slide_10_normalization_does_not_erase_mohania_mohaniya_difference() -> None:
    left, right = "mukeshkumarmohania", "mukeshkumarmohaniya"
    assert left != right
    assert levenshtein(left, right).distance == 1


def test_slide_27_apple_motivation_inequality_is_reversed_for_stated_examples() -> None:
    left = "Apple Corporation, CA"
    ibm, apple = "IBM Corporation, CA", "Apple Corporation"
    # Replace Apple (5 edits) versus remove ', CA' (4 edits).
    assert levenshtein(left, ibm).distance == 5
    assert levenshtein(left, apple).distance == 4
    assert levenshtein(left, ibm).value == pytest.approx(16 / 21)
    assert levenshtein(left, apple).value == pytest.approx(17 / 21)
    # Padded bigram sets: intersections 14 and 16, unions 24 and 21.
    assert jaccard(left, ibm).value == 14 / 24
    assert jaccard(left, apple).value == 16 / 21


def test_standard_library_components_do_not_import_the_runtime_matcher() -> None:
    # Separate interpreter proves the import boundary, not a package dependency scan.
    import subprocess
    import sys

    script = """
import sys
from record_match.measures import levenshtein, fit_tfidf, compare_numeric
for name in sys.modules:
    assert name.split('.')[0] not in {'mediator', 'match', 'pydantic', 'httpx'}
assert levenshtein('dva', 'dave').distance == 2
assert compare_numeric('dav', 'dave', corpus=fit_tfidf(['dav','dave'])).overlap.value == 3
"""
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            f"import sys; sys.path.insert(0, {str(ROOT / 'src')!r});" + script,
        ],
        check=True,
    )


def test_jaro_symmetry_is_explicit_even_for_ambiguous_repeated_pairings() -> None:
    # The canonical scan orientation is part of the convention and its digest.
    assert jaro("ABCAAB", "BAABAC").value == jaro("BAABAC", "ABCAAB").value
