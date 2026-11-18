"""One unstructured document, as stored."""

from __future__ import annotations

from datetime import date

from pydantic import Field

from common.model import ContractModel


class Document(ContractModel):
    """A free-text document. Nothing in it is a key: a reader recognises what it is about."""

    doc_id: str = Field(pattern=r"^DOC-[A-Z0-9-]{1,40}$")
    doc_type: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1, max_length=300)
    issued_by: str = Field(min_length=1, max_length=200)
    published_on: date
    body: str = Field(min_length=1, max_length=20000)
