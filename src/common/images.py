"""Image evidence: source-bound references, never a path or a canonical answer."""

from typing import Literal

from pydantic import Field

from common.model import ContractModel


class ImageEvidence(ContractModel):
    source_id: Literal['anpr'] = 'anpr'
    relation: Literal['plate_reads'] = 'plate_reads'
    read_id: int
    state: Literal['available', 'unavailable']
    reason: str | None = None
    captured_at: str | None = None
    record_hash: str | None = None
    image_ref: str | None = Field(default=None, pattern=r'^ap1_[0-9a-f]{40}$')
    wrapper_reference: str | None = None
    proxy_url: str | None = None
    sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    byte_size: int | None = Field(default=None, gt=0, le=2 * 1024 * 1024)
    width: int | None = Field(default=None, gt=0, le=960)
    height: int | None = Field(default=None, gt=0, le=540)
    generator_version: str | None = None
    degradation: str | None = None
    mapping_rule_id: str = 'PB-ANPR-IMAGE-1'
    transform_chain: tuple[str, ...] = ()
