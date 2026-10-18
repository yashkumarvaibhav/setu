"""Part B measure conventions, independent of schema weights and provisional ranking."""

from dataclasses import dataclass
from math import isfinite

VERSION = "record-measures-1"


@dataclass(frozen=True)
class MeasureConfig:
    version: str = VERSION
    ocr_substitution_cost: float = 0.3
    ocr_pairs: tuple[str, ...] = ("O0", "I1", "S5", "B8", "Z2")
    winkler_prefix_weight: float = 0.1
    winkler_prefix_cap: int = 4
    winkler_gate: float = 0.7

    def __post_init__(self) -> None:
        if not self.version:
            raise ValueError("a measure configuration needs a version")
        if not isfinite(self.ocr_substitution_cost) or not 0 <= self.ocr_substitution_cost <= 1:
            raise ValueError("OCR substitution cost must be finite and in [0,1]")
        if any(len(pair) != 2 or pair[0] == pair[1] for pair in self.ocr_pairs):
            raise ValueError("each OCR pair must name two distinct characters")
        if not 0 <= self.winkler_prefix_cap <= 4:
            raise ValueError("Winkler prefix cap must be in [0,4]")
        if not isfinite(self.winkler_prefix_weight) or not 0 <= self.winkler_prefix_weight <= 0.25:
            raise ValueError("Winkler prefix weight must be finite and in [0,0.25]")
        if not isfinite(self.winkler_gate) or not 0 <= self.winkler_gate <= 1:
            raise ValueError("Winkler gate must be finite and in [0,1]")


DEFAULT_CONFIG = MeasureConfig()
