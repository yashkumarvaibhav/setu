"""The base every contract model shares."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints


class ContractModel(BaseModel):
    """Frozen, closed, and validated on assignment.

    ``extra="forbid"`` is load-bearing rather than tidy. `§10.4` gives wrappers a bounded
    query surface *specifically* so the mediator cannot ask a source for arbitrary SQL; a
    model that silently absorbed unknown keys would let a ``sql`` field ride along in a
    request body and be honoured by a wrapper that looked for one. Forbidding extras makes
    that a parse error at the boundary instead of a convention nobody enforces.

    ``frozen=True`` because these cross a process boundary and are then read by several
    pipeline stages (`§10.1`). A stage that mutated a descriptor or a response in place
    would change what a later stage believes the source said, and provenance (`§15`) would
    describe something that never happened.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        validate_assignment=True,
        validate_default=True,
    )


type Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128)]
"""A schema-level name: a source id, a relation name, an attribute name.

An ``Annotated`` alias rather than a shared ``Field(...)`` object, because one ``FieldInfo``
instance reused across fields is per-field state shared between them.
"""
