"""Typed cleansing evidence. A proposal is a preview: it carries everything Apply will
need (target, current content hash, suggested value) and never writes anything itself.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from cleanse.menu import Status
from cleanse.rdr import Visit
from common.model import ContractModel
from ocr.models import Hypothesis

IMAGE_SCOPE = (
    "Plate images and OCR reads supply plate text only. They link a record to its witness "
    "and never observe make, model, colour or body."
)

type PlateOrigin = Literal["recorded", "typed", "ocr", "correction"]


class PlateInput(ContractModel):
    """Plate evidence used to find a witness. `recorded` is the stored plate_text."""

    text: str = Field(min_length=1, max_length=128)
    origin: PlateOrigin
    hypothesis_id: str | None = None
    region_id: str | None = None
    hypothesis: Hypothesis | None = None
    image_origin: dict[str, str | int] = Field(default_factory=dict)
    actor: str | None = None
    at: str | None = None
    reason: str | None = None


class LinkCandidate(ContractModel):
    registration_mark: str
    comparison: str
    distance: float
    input_text: str
    input_origin: PlateOrigin


class PlateLink(ContractModel):
    """Nearest RTO registration by OCR-weighted plate distance. Context never selects it."""

    state: Literal["linked", "ambiguous_link", "no_link", "unavailable", "no_plate"]
    distance: float | None = None
    runner_up: float | None = None
    input: PlateInput | None = None
    candidates: tuple[LinkCandidate, ...] = ()
    explanation: str


class WitnessRecord(ContractModel):
    source: str
    relation: str
    key: dict[str, str | int]
    attribute: str
    raw: str | None
    canonical: str | None
    lookup_state: str
    content_hash: str
    link: Literal["exact", "approximate"]
    link_distance: float
    link_origin: PlateOrigin
    link_input: str


class Competitor(ContractModel):
    value: str
    origin: str
    score: float | None = None


class LookupSummary(ContractModel):
    state: str
    normalized: str | None
    tokens: tuple[str, ...]
    candidate: str | None
    matched: str | None
    residue: tuple[str, ...]
    alternatives: tuple[str, ...]
    score: float | None
    explanation: str


class Proposal(ContractModel):
    source: str
    relation: str
    key: dict[str, str | int]
    attribute: str
    field: str
    content_hash: str
    raw: str | None
    status: Status
    status_label: str
    suggested: str | None
    explanation: str
    observation_origin: str
    competing: tuple[Competitor, ...]
    lookup: LookupSummary
    witness_state: str
    witnesses: tuple[WitnessRecord, ...]
    plate_link: PlateLink | None = None
    plate_evidence: tuple[PlateInput, ...] = ()
    image_scope: str = IMAGE_SCOPE
    case: dict[str, str | float | None]
    path: tuple[Visit, ...]
    rule_id: str
    rule_label: str
    knowledge_version: int
    knowledge_digest: str
    dictionary_version: str
    dictionary_digest: str


class SourceState(ContractModel):
    source_id: str
    state: Literal["answered", "empty", "no-response", "incomplete"]
    reason: str | None = None
    observed_at: str | None = None
    digest: str | None = None
    rows: int = 0


class Preview(ContractModel):
    scope: Literal["all", "read", "registration"]
    read_id: int | None = None
    registration_mark: str | None = None
    complete: bool
    message: str
    sources: tuple[SourceState, ...]
    knowledge_version: int
    knowledge_digest: str
    dictionary_version: str
    dictionary_digest: str
    draft_id: str | None = None
    counts: dict[str, dict[str, int]]
    proposals: tuple[Proposal, ...]
    listed: int
    truncated: bool
    elapsed_ms: float
    source_writes: Literal[0] = 0
