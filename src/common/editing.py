"""Native CRUD contracts; source adapters own all database access (B§3, B§4)."""

from typing import Literal

from pydantic import Field

from common.model import ContractModel
from common.query import Cell

AUDIT_GAP = "Record changed; audit failed — reload and inspect"
"""MoRTH only: the document was renamed into place but its audit append failed."""


class EditMetadata(ContractModel):
    actor: str = Field(default="operator", min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=500)
    evidence: str = Field(default="manual native editor", max_length=250000)
    config_version: str = Field(default="manual-1", max_length=128)
    rule_version: str | None = Field(default=None, max_length=128)
    dictionary_version: str | None = Field(default=None, max_length=128)


class RecordInsert(EditMetadata):
    relation: str
    expected_hash: Literal[None]
    values: dict[str, Cell]
    synthetic_image_plate: str | None = Field(default=None, max_length=128)


class RecordChange(EditMetadata):
    expected_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_children_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    values: dict[str, Cell] = Field(default_factory=dict)


class UndoChange(ContractModel):
    actor: str = Field(default="operator", min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=500)
