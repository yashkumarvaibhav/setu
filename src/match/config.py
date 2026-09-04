"""Matcher weights and thresholds, loaded from TOML (`D-006`, `D-021`, `SETU-0024`).

`C§4.8` gives `Wsim = w·Lsim + (1-w)·Ssim`. `D-006` extends that with an instance
signal and publishes the three weights, because `§22` bans learned weights in Part A
and because a number the report quotes has to come from one place.

This module is that place. The scorer takes a :class:`MatcherConfig` and never
contains `0.45`, `0.20`, `0.35` or `0.75` as a literal.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, model_validator

CONFIG_RELATIVE: Final[str] = "config/matcher.toml"
WEIGHT_SUM_TOLERANCE: Final[float] = 1e-9


class MatcherConfig(BaseModel):
    """The published formula, as data."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    w_L: float = Field(ge=0.0, le=1.0)
    w_S: float = Field(ge=0.0, le=1.0)
    w_I: float = Field(ge=0.0, le=1.0)
    propose: float = Field(ge=0.0, le=1.0)
    reject: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _weights_are_a_partition(self) -> MatcherConfig:
        total = self.w_L + self.w_S + self.w_I
        if abs(total - 1.0) > WEIGHT_SUM_TOLERANCE:
            raise ValueError(
                f"w_L + w_S + w_I must equal 1 (D-006); got {total:.6f} "
                f"({self.w_L} + {self.w_S} + {self.w_I})"
            )
        return self

    @model_validator(mode="after")
    def _the_review_band_is_a_band(self) -> MatcherConfig:
        if self.reject >= self.propose:
            raise ValueError(
                f"reject ({self.reject}) must sit strictly below propose "
                f"({self.propose}) so the review band is a queue, not a point"
            )
        return self


def load_config(path: Path) -> MatcherConfig:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return MatcherConfig(
        w_L=raw["w_L"],
        w_S=raw["w_S"],
        w_I=raw["w_I"],
        propose=raw["propose"],
        reject=raw["reject"],
    )


def default_config(app_root: Path | None = None) -> MatcherConfig:
    """The committed `matcher.toml`, relative to the app root."""
    root = app_root if app_root is not None else Path(__file__).resolve().parents[2]
    return load_config(root / CONFIG_RELATIVE)
