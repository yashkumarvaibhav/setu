"""C§14.3/C§15: literal slide examples, explicit corpora and non-identity phonetics."""

from math import log, sqrt

import pytest

from record_match.measures import (
    dice,
    fit_tfidf,
    jaccard,
    overlap,
    plate_soundex,
    q_grams,
    ratcliff_obershelp,
    soundex,
    tfidf_cosine,
    word_tokens,
)

MINING_TECHNIQUES = "Data Mining Techniques"
MINING_METHODS = "Database Mining Methods"


def test_slides_25_26_dave_dav_padded_sets() -> None:
    assert q_grams("dave") == frozenset({"#d", "da", "av", "ve", "e#"})
    assert q_grams("dav") == frozenset({"#d", "da", "av", "v#"})
    result = overlap("dave", "dav")
    assert result.value == 3 and isinstance(result.value, int)
    assert result.intersection == ("#d", "av", "da")
    assert len(result.union) == 6
    assert jaccard("dave", "dav").value == 3 / 6
    assert dice("dave", "dav").value == 6 / 9


def test_qgrams_are_sets_and_q3_is_explicit() -> None:
    assert q_grams("aaaa") == frozenset({"#a", "aa", "a#"})
    assert overlap("aaaa", "aaa").value == 3  # multiplicity deliberately collapses
    assert q_grams("dav", q=3) == frozenset({"##d", "#da", "dav", "av#", "v##"})
    assert q_grams("a", q=3) == frozenset({"##a", "#a#", "a##"})
    assert jaccard("dave", "dav", q=3).value == 3 / 8
    assert overlap("abcdefgh", "abcdefgh").value == 9  # unbounded count, not probability
    assert q_grams("") == frozenset()
    for invalid in (0, -1, 1.5, True):
        with pytest.raises(ValueError):
            q_grams("abc", q=invalid)
    with pytest.raises(ValueError):
        q_grams("a#b")  # reserve boundary marker, never silently alias literal input


def test_slides_29_30_log_idf_mining_common_term_has_zero_weight() -> None:
    corpus = fit_tfidf([MINING_TECHNIQUES, MINING_METHODS], idf_mode="log")
    result = tfidf_cosine(MINING_TECHNIQUES, MINING_METHODS, corpus=corpus)
    assert result.value == 0
    assert result.dot_product == 0
    assert result.left_norm == pytest.approx(sqrt(2) * log(2))
    assert {term.term: term.df for term in result.left_vector} == {
        "data": 1,
        "mining": 2,
        "techniques": 1,
    }
    assert next(t for t in result.left_vector if t.term == "mining").weight == 0


def test_default_smoothed_idf_is_a_different_declared_variant() -> None:
    corpus = fit_tfidf([MINING_TECHNIQUES, MINING_METHODS])
    result = tfidf_cosine(MINING_TECHNIQUES, MINING_METHODS, corpus=corpus)
    rare = 1 + log(3 / 2)
    assert result.value == pytest.approx(1 / (2 * rare**2 + 1))
    assert result.idf_mode == "smoothed_log"
    assert result.corpus_digest == corpus.digest
    assert corpus.document_count == 2
    assert corpus.document_frequencies == (
        ("data", 1),
        ("database", 1),
        ("methods", 1),
        ("mining", 2),
        ("techniques", 1),
    )


def test_corpus_df_counts_documents_query_tf_counts_occurrences() -> None:
    corpus = fit_tfidf(["red red blue", "blue green"])
    result = tfidf_cosine("red red red blue", "red blue", corpus=corpus)
    red = next(t for t in result.left_vector if t.term == "red")
    assert red.tf == 3 and red.df == 1
    k = 1 + log(3 / 2)
    expected = (3 * k**2 + 1) / sqrt((9 * k**2 + 1) * (k**2 + 1))
    assert result.value == pytest.approx(expected)
    # Comparison never refits the corpus from the queries.
    assert corpus.document_frequencies == (("blue", 2), ("green", 1), ("red", 1))
    assert corpus.digest == fit_tfidf(["blue green", "red red blue"]).digest
    assert corpus.digest != fit_tfidf(["blue green", "red blue"]).digest


def test_tfidf_unseen_terms_and_zero_norm_are_not_agreement() -> None:
    corpus = fit_tfidf(["common", "common"], idf_mode="log")
    for left, right in (("common", "common"), ("unseen", "unseen"), ("", "common")):
        result = tfidf_cosine(left, right, corpus=corpus)
        assert result.value == 0
        assert result.zero_norm
    result = tfidf_cosine("unseen", "common", corpus=corpus)
    assert result.left_vector[0].df == 0 and result.left_vector[0].weight == 0
    assert result.unseen_left == ("unseen",)
    assert tfidf_cosine("", "", corpus=corpus).value == 1
    assert tfidf_cosine(" ", " ", corpus=corpus).value == 0
    with pytest.raises(ValueError, match="corpus"):
        fit_tfidf([])


def test_tfidf_ratio_idf_and_character_representation() -> None:
    ratio = fit_tfidf(["red blue", "blue"], idf_mode="ratio")
    assert tfidf_cosine("red blue", "blue", corpus=ratio).value == pytest.approx(1 / sqrt(5))
    grams = fit_tfidf(["dave", "dav"], representation="qgrams")
    assert dict(grams.document_frequencies)["#d"] == 2
    assert dict(grams.document_frequencies)["ve"] == 1
    assert tfidf_cosine("dave", "dav", corpus=grams).value > 0
    assert word_tokens("Data data MINING,") == ("data", "data", "mining,")
    repeats = fit_tfidf(["aaaa", "bbb"], representation="qgrams")
    terms = tfidf_cosine("aaaa", "aaaa", corpus=repeats).left_vector
    assert next(t for t in terms if t.term == "aa").tf == 3  # bag, not set


def test_slide_34_mathematics_matematica_recursive_blocks() -> None:
    result = ratcliff_obershelp("MATHEMATICS", "MATEMATICA")
    assert result.value == pytest.approx(6 / 7)
    assert result.matched_characters == 9
    assert [(b.left_start, b.right_start, b.length) for b in result.blocks] == [
        (0, 0, 3),
        (4, 3, 6),
    ]
    assert round(result.value, 3) == 0.857


def test_ratcliff_earliest_left_then_right_ties_can_be_asymmetric() -> None:
    # All root blocks have length one. Earliest left is 't' in the first order,
    # 'd' in the reverse order, which then permits a second match 'e'.
    assert ratcliff_obershelp("tide", "diet").value == 1 / 4
    assert ratcliff_obershelp("diet", "tide").value == 1 / 2
    result = ratcliff_obershelp("ab", "babab")
    assert result.blocks[0].right_start == 1  # earliest of two occurrences of 'ab'
    assert ratcliff_obershelp("a" * 250, "a" * 250).value == 1  # no autojunk


def test_slides_36_37_banarjee_benerji_soundex() -> None:
    assert soundex("Banarjee").code == "B562"
    assert soundex("Benerji").code == "B562"
    assert soundex("Banergi").code == "B562"


@pytest.mark.parametrize(
    "word,code",
    [
        ("Robert", "R163"),
        ("Rupert", "R163"),
        ("Ashcraft", "A261"),
        ("Tymczak", "T522"),
        ("Pfister", "P236"),
        ("BHB", "B000"),
        ("BWB", "B000"),
        ("BAB", "B100"),
        ("A", "A000"),
    ],
)
def test_soundex_h_w_vowels_initial_suppression_and_padding(word, code) -> None:
    assert soundex(word).code == code
    assert soundex(word.lower()).code == code


def test_plate_phonetic_runs_keep_digits_literal_and_are_never_identity() -> None:
    result = plate_soundex("ZZ0AAA0001")
    assert result.code == "L:Z000|D:0|L:A000|D:0001"
    assert [(r.kind, r.code) for r in result.runs] == [
        ("letters", "Z000"),
        ("digits", "0"),
        ("letters", "A000"),
        ("digits", "0001"),
    ]
    assert plate_soundex("B12").code == plate_soundex("BF12").code
    assert result.identity_evidence is False
    assert plate_soundex("B12").code != plate_soundex("B13").code
    assert plate_soundex("B001").code != plate_soundex("B1").code
    with pytest.raises(ValueError):
        soundex("B12")
    with pytest.raises(ValueError):
        plate_soundex("B-12")  # normalization is the caller's separate operation


def test_other_measures_missing_empty_and_nonempty_disagreement() -> None:
    corpus = fit_tfidf(["A", "B"])
    for measure in (overlap, jaccard, dice, ratcliff_obershelp):
        assert measure(None, None).value is None
        assert measure(None, "").missing == ("left",)
        assert measure("", None).missing == ("right",)
        assert measure("", "X").value == 0
        assert measure("", "").value == (0 if measure is overlap else 1)
        assert measure("AA", "BB").value == 0
    assert tfidf_cosine(None, None, corpus=corpus).missing == ("left", "right")
    assert tfidf_cosine(None, "", corpus=corpus).value is None
    for code in (soundex, plate_soundex):
        assert code(None).missing and code(None).code is None
        assert not code("").missing and code("").code == ""


def test_set_and_vector_symmetry_bounds_identity_with_nonzero_vectors() -> None:
    corpus = fit_tfidf(["ab", "aba", "b"], representation="qgrams")
    for left in ("", "ab", "aba", "b"):
        for right in ("", "ab", "aba", "b"):
            for measure in (jaccard, dice):
                forward = measure(left, right).value
                assert 0 <= forward <= 1
                assert forward == measure(right, left).value
            score = tfidf_cosine(left, right, corpus=corpus).value
            assert 0 <= score <= 1
            assert score == pytest.approx(tfidf_cosine(right, left, corpus=corpus).value)
        assert tfidf_cosine(left, left, corpus=corpus).value == pytest.approx(1)
