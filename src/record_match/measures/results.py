"""Immutable component evidence. None is absence; overlap counts are not probabilities."""

from dataclasses import dataclass
from typing import Literal

type Side = Literal["left", "right"]


def missing_sides(left: object, right: object) -> tuple[Side, ...]:
    missing: list[Side] = []
    if left is None:
        missing.append("left")
    if right is None:
        missing.append("right")
    return tuple(missing)


@dataclass(frozen=True, kw_only=True)
class ComponentResult:
    measure: str
    value: float | int | None
    missing: tuple[Side, ...]
    explanation: str
    config_version: str
    config_digest: str


@dataclass(frozen=True, kw_only=True)
class EditResult(ComponentResult):
    distance: float | None
    normalizer: int | None
    ocr_substitution_cost: float | None


@dataclass(frozen=True, kw_only=True)
class JaroResult(ComponentResult):
    window: int | None
    matches: int | None
    mismatches: int | None
    transpositions: float | None
    matched_left: str | None
    matched_right: str | None


@dataclass(frozen=True, kw_only=True)
class WinklerResult(ComponentResult):
    jaro: JaroResult
    prefix_length: int | None
    prefix_weight: float
    boosted: bool


@dataclass(frozen=True, kw_only=True)
class QGramResult(ComponentResult):
    q: int
    padding: str
    left_tokens: tuple[str, ...] | None
    right_tokens: tuple[str, ...] | None
    intersection: tuple[str, ...] | None
    union: tuple[str, ...] | None


@dataclass(frozen=True)
class TermWeight:
    term: str
    tf: int
    df: int
    idf: float
    weight: float


@dataclass(frozen=True, kw_only=True)
class CosineResult(ComponentResult):
    corpus_digest: str
    idf_mode: str
    representation: str
    left_vector: tuple[TermWeight, ...] | None
    right_vector: tuple[TermWeight, ...] | None
    unseen_left: tuple[str, ...] | None
    unseen_right: tuple[str, ...] | None
    dot_product: float | None
    left_norm: float | None
    right_norm: float | None
    zero_norm: bool


@dataclass(frozen=True)
class SubstringBlock:
    left_start: int
    right_start: int
    length: int


@dataclass(frozen=True, kw_only=True)
class RatcliffResult(ComponentResult):
    matched_characters: int | None
    blocks: tuple[SubstringBlock, ...] | None


@dataclass(frozen=True, kw_only=True)
class SoundexResult:
    code: str | None
    missing: bool
    explanation: str
    config_version: str
    config_digest: str
    identity_evidence: Literal[False] = False


@dataclass(frozen=True)
class PhoneticRun:
    kind: Literal["letters", "digits"]
    raw: str
    code: str


@dataclass(frozen=True, kw_only=True)
class PlateSoundexResult(SoundexResult):
    runs: tuple[PhoneticRun, ...] | None
