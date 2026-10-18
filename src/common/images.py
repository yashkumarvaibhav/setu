"""Image evidence: source-bound references, never a path or a canonical answer."""

from typing import Literal

from common.model import ContractModel


class ImageEvidence(ContractModel):
    source_id: Literal['anpr'] = 'anpr'
    relation: Literal['plate_reads'] = 'plate_reads'
    read_id: int
    state: Literal['available', 'unavailable']
    reason: str | None = None
    captured_at: str | None = None
    record_hash: str | None = None
    image_ref: str | None = None
    wrapper_reference: str | None = None
    proxy_url: str | None = None
    sha256: str | None = None
    byte_size: int | None = None
    width: int | None = None
    height: int | None = None
    generator_version: str | None = None
    degradation: str | None = None
    mapping_rule_id: str = 'PB-ANPR-IMAGE-1'
    transform_chain: tuple[str, ...] = ()
