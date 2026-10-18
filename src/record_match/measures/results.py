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
