from typing import Literal

from pydantic import Field

from common.model import ContractModel

VERSION = "plate-ocr-v1"
MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 20_000_000
BUDGET_S = 4.0
MAX_REGIONS = 3
MAX_CALLS = 18


class Word(ContractModel):
    text: str
    confidence: float  # engine signal, never identity probability
    box: tuple[int, int, int, int]  # variant image coordinates, x/y/width/height
    line: tuple[int, int, int]


class Region(ContractModel):
    id: str
    box: tuple[int, int, int, int]  # reoriented full-image coordinates
    quad: tuple[tuple[float, float], ...]
    method: str
    score: float


class Hypothesis(ContractModel):
    id: str
    region_id: str
    variant_id: str
    text: str
    raw_text: str
    confidence: float
    words: tuple[Word, ...]
    variant_size: tuple[int, int]
    transform_chain: tuple[str, ...]


class OcrResult(ContractModel):
    version: str = VERSION
    state: Literal["ok", "no_region", "no_text", "budget", "engine_error"]
    width: int
    height: int
    regions: tuple[Region, ...] = ()
    hypotheses: tuple[Hypothesis, ...] = ()
    manual_crop: bool = False
    budget_hit: bool = False
    truncations: tuple[str, ...] = ()
    elapsed_ms: float
    calls: int = 0
    engine: str = "Tesseract eng TSV (confidence uncalibrated)"
    preview_base64: str = ""
    origin: dict[str, str | int] = Field(default_factory=dict)
