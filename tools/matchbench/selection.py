"""The predeclared selection rule: best validation primary, a 0.01 tie margin, then tie-breaks."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

TIE_MARGIN = 0.01


def plateau_threshold(grid: Sequence[tuple[float, float]], *, stricter: str = "low") -> float:
    """Threshold at the middle of the grid points that share the best score.

    With an even number of tied points the stricter middle point wins: the lower one for
    a distance (stricter="low"), the higher one for a similarity (stricter="high").
    """
    best = max(score for _, score in grid)
    tied = sorted(t for t, score in grid if score == best)
    return tied[(len(tied) - 1) // 2] if stricter == "low" else tied[len(tied) // 2]


@dataclass(frozen=True)
class Candidate:
    method: str
    policy: str
    threshold: float
    primary: float
    top1: float
    no_match_fp: float
    lossless_index: bool
    single_measure: bool


@dataclass(frozen=True)
class Choice:
    method: str
    policy: str
    threshold: float
    row: Candidate
    tied: tuple[Candidate, ...]
    deciding: str


BREAKS = (
    ("top1", lambda c: -c.top1),
    ("no_match_fp", lambda c: c.no_match_fp),
    ("lossless_index", lambda c: not c.lossless_index),
    ("single_measure", lambda c: not c.single_measure),
    ("method", lambda c: (c.method, c.policy)),
)


def choose(rows: Sequence[Candidate]) -> Choice:
    best = max(r.primary for r in rows)
    tied = tuple(
        sorted((r for r in rows if r.primary >= best - TIE_MARGIN), key=lambda r: -r.primary)
    )
    remaining = list(tied)
    deciding = "primary"
    if len(remaining) > 1:
        for name, key in BREAKS:
            top = min(key(r) for r in remaining)
            narrowed = [r for r in remaining if key(r) == top]
            if len(narrowed) < len(remaining):
                deciding = name
            remaining = narrowed
            if len(remaining) == 1:
                break
    chosen = remaining[0]
    return Choice(chosen.method, chosen.policy, chosen.threshold, chosen, tied, deciding)
