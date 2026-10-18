"""Part B measure conventions, independent of schema weights and provisional ranking."""

import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass, fields
from functools import cached_property
from math import isfinite
from pathlib import Path
from typing import Literal

VERSION = "record-measures-1"
type IdfMode = Literal["smoothed_log", "log", "ratio"]
type Representation = Literal["words", "qgrams"]

# Fixed definitions are validated on load and hashed alongside the tunable settings.
CONVENTIONS = (
    ("text", "unicode_codepoints_case_sensitive"),
    ("edit", "unit_insert_delete_substitute_no_transpose"),
    ("jaro_window", "max_floor_half_minus_one"),
    ("jaro_matching", "shorter_then_lexicographic_earliest_free"),
    ("winkler_gate", "strict_greater"),
    ("qgrams", "sets_q_minus_one_padding_empty_no_tokens_reserved_marker"),
    ("words", "unicode_casefold_whitespace_punctuation_retained"),
    ("tf", "raw_occurrence_count"),
    ("idf", "smoothed_1_plus_ln_or_ln_or_ratio"),
    ("unseen", "frozen_vocabulary_zero_weight"),
    ("zero_norm", "zero_except_literal_empty_empty_one"),
    ("ratcliff", "longest_contiguous_earliest_left_then_right_min_block_one"),
    ("soundex", "ascii_hw_removed_vowels_separate_initial_suppresses"),
    ("plate_soundex", "labelled_letter_soundex_and_literal_numeric_runs"),
    ("missing", "none_is_absent_even_both_none"),
)


@dataclass(frozen=True)
class MeasureConfig:
    version: str = VERSION
    ocr_substitution_cost: float = 0.3
    ocr_pairs: tuple[str, ...] = ("O0", "I1", "S5", "B8", "Z2")
    winkler_prefix_weight: float = 0.1
    winkler_prefix_cap: int = 4
    winkler_gate: float = 0.7
    q: int = 2
    padding: str = "#"
    benchmark_q_variants: tuple[int, ...] = (2, 3)
    idf_mode: IdfMode = "smoothed_log"
    representation: Representation = "words"

    def __post_init__(self) -> None:
        if not isinstance(self.version, str) or not self.version:
            raise ValueError("a measure configuration needs a version")
        if not isfinite(self.ocr_substitution_cost) or not 0 <= self.ocr_substitution_cost <= 1:
            raise ValueError("OCR substitution cost must be finite and in [0,1]")
        if not isinstance(self.ocr_pairs, tuple) or any(
            not isinstance(pair, str) or len(pair) != 2 or pair[0] == pair[1]
            for pair in self.ocr_pairs
        ):
            raise ValueError("each OCR pair must name two distinct characters")
        characters = "".join(self.ocr_pairs)
        if len(set(characters)) != len(characters):
            raise ValueError("OCR pairs must be disjoint to preserve the stated edit-cost metric")
        if type(self.winkler_prefix_cap) is not int or not 0 <= self.winkler_prefix_cap <= 4:
            raise ValueError("Winkler prefix cap must be in [0,4]")
        if not isfinite(self.winkler_prefix_weight) or not 0 <= self.winkler_prefix_weight <= 0.25:
            raise ValueError("Winkler prefix weight must be finite and in [0,0.25]")
        if not isfinite(self.winkler_gate) or not 0 <= self.winkler_gate <= 1:
            raise ValueError("Winkler gate must be finite and in [0,1]")
        if type(self.q) is not int or self.q < 1:
            raise ValueError("q must be a positive integer")
        if not isinstance(self.padding, str) or len(self.padding) != 1:
            raise ValueError("padding must be one reserved character")
        if (
            not isinstance(self.benchmark_q_variants, tuple)
            or any(type(q) is not int or q < 1 for q in self.benchmark_q_variants)
            or not self.benchmark_q_variants
        ):
            raise ValueError("benchmark q variants must be positive integers")
        if self.idf_mode not in ("smoothed_log", "log", "ratio"):
            raise ValueError("unknown IDF mode")
        if self.representation not in ("words", "qgrams"):
            raise ValueError("unknown representation")

    @cached_property
    def digest(self) -> str:
        payload = {"settings": asdict(self), "conventions": dict(CONVENTIONS)}
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


DEFAULT_CONFIG = MeasureConfig()


def load_measure_config(path: Path) -> MeasureConfig:
    """Explicit file I/O only; importing/calling a measure never reads runtime config."""
    raw = tomllib.loads(path.read_text())
    expected = {f.name for f in fields(MeasureConfig)} | {"conventions"}
    if set(raw) != expected or raw["conventions"] != dict(CONVENTIONS):
        raise ValueError("missing/unknown measure settings or unsupported conventions")

    def require[T](name: str, kind: type[T]) -> T:
        value = raw[name]
        if not isinstance(value, kind) or type(value) is not kind:
            raise ValueError(f"invalid type for {name}")
        return value

    pairs, variants = require("ocr_pairs", list), require("benchmark_q_variants", list)
    if any(not isinstance(p, str) for p in pairs) or any(type(q) is not int for q in variants):
        raise ValueError("invalid OCR pairs or benchmark q variants")
    mode, representation = require("idf_mode", str), require("representation", str)
    if mode not in ("smoothed_log", "log", "ratio") or representation not in ("words", "qgrams"):
        raise ValueError("unknown IDF mode or representation")
    # Explicit literals preserve precise types after validating the external strings.
    idf_mode: IdfMode = (
        "smoothed_log" if mode == "smoothed_log" else ("log" if mode == "log" else "ratio")
    )
    return MeasureConfig(
        version=require("version", str),
        ocr_substitution_cost=require("ocr_substitution_cost", float),
        ocr_pairs=tuple(pairs),
        winkler_prefix_weight=require("winkler_prefix_weight", float),
        winkler_prefix_cap=require("winkler_prefix_cap", int),
        winkler_gate=require("winkler_gate", float),
        q=require("q", int),
        padding=require("padding", str),
        benchmark_q_variants=tuple(variants),
        idf_mode=idf_mode,
        representation="words" if representation == "words" else "qgrams",
    )
