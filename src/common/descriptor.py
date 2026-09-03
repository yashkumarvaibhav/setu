"""`GET /descriptor` — how a source describes itself (`§4.7`).

The matcher never reads a ``CREATE TABLE`` statement and the planner never reads a config
file: both work from what the source says about itself here. Three consequences follow, and
all three are the point rather than a side effect.

* A wrapper can be rewritten, or its engine swapped, without the mediator changing.
* Adding a source is a registration rather than a code change — the honest version of
  "sources are autonomous".
* A source that silently changes its schema is *detectable*. `§16.3` diffs this against the
  accepted correspondence set, so GAV's known weakness (`C§5.1`) is something the system
  reports rather than something it pretends cannot happen.

`C§4.4` is the reason this carries more than names: a strong matcher uses names, structure,
instances, constraints and context. Types, keys, foreign keys and nullability are the
constraint evidence; :mod:`common.profile` carries the instance evidence.
"""

from __future__ import annotations

from typing import Annotated, Self

from pydantic import Field, StringConstraints, model_validator

from common.model import ContractModel
from common.vocabulary import (
    AttributeType,
    DateFormat,
    PlateFormat,
    StorageEngine,
    WireFormat,
)

type Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128)]
"""A schema-level name: a source id, a relation name, an attribute name.

An Annotated alias rather than a shared ``Field(...)`` object — one ``FieldInfo``
instance reused across fields is per-field state shared between them.
"""


class AttributeReference(ContractModel):
    """Where a foreign key points, *within this source only*.

    There is no cross-source reference type here, and that omission is deliberate: the five
    sources are isolated (`§4`, `§6.3`), no schema declares a foreign key into another
    source's tables, and offering somewhere to put one would invite exactly the shortcut
    that deletes the assignment. Relating sources to each other is `§8`'s job, done by
    matching, reviewed by a human, and recorded as a correspondence.
    """

    relation: Identifier
    attribute: Identifier


class AttributeDescriptor(ContractModel):
    """One attribute, with the constraint evidence `C§4.4` asks a matcher to use."""

    name: Identifier
    declared_type: AttributeType
    nullable: bool
    is_key: bool = False
    """Part of this relation's primary key."""

    is_foreign_key: bool = False
    references: AttributeReference | None = None
    date_format: DateFormat | None = None
    """Which date spelling this attribute uses (`H3`, `§11.2`).

    Required on anything that conveys a date, including the ones stored as text — `insurance`
    keeps ``start_dt`` as a ``VARCHAR(10)`` on purpose. `03-09-2026` and `09-03-2026` are
    both valid and mean different days, so `§11` reads the format from here and never infers
    it from the value.
    """

    document_path: str | None = Field(default=None, max_length=200)
    """For an attribute projected out of a nested document, where it came from (`H8`).

    ``morth`` stores ``reported_by`` as an object; the wrapper flattens it to
    ``reported_by_first_name`` and ``reported_by_last_name`` so one query surface covers all
    five sources. Recording ``reported_by.first_name`` here keeps the projection auditable
    against the document, and `H4` — one ``owner_full_name`` in `rto` against two name
    columns here — is a granularity conflict `§9` has to see to resolve.
    """

    description: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _references_iff_foreign_key(self) -> Self:
        if self.is_foreign_key and self.references is None:
            raise ValueError(f"{self.name}: is_foreign_key without a target is not evidence")
        if self.references is not None and not self.is_foreign_key:
            raise ValueError(f"{self.name}: references a target but is not marked a foreign key")
        return self

    @model_validator(mode="after")
    def _date_format_only_where_a_date_lives(self) -> Self:
        carries_a_date = self.declared_type in {
            AttributeType.DATE,
            AttributeType.TIMESTAMP,
            AttributeType.STRING,
        }
        if self.date_format is not None and not carries_a_date:
            raise ValueError(f"{self.name}: a {self.declared_type} cannot carry a date format")
        if self.date_format is None and self.declared_type in {
            AttributeType.DATE,
            AttributeType.TIMESTAMP,
        }:
            raise ValueError(f"{self.name}: a {self.declared_type} must declare its format")
        return self


class RelationDescriptor(ContractModel):
    """One relation as the mediator may query it.

    ``morth`` is a document store (`H8`): its wrapper flattens each document type into a
    relation so that one query surface covers all five sources. ``document_path`` records
    where the flat view came from, because a projection whose origin is forgotten is a
    projection nobody can check against the source.
    """

    name: Identifier
    attributes: tuple[AttributeDescriptor, ...] = Field(min_length=1)
    primary_key: tuple[str, ...] = Field(min_length=1)
    document_path: str | None = Field(default=None, max_length=200)
    """For a flattened document relation, the path in the source document it projects
    (`H8`). ``None`` for a relation that is genuinely a table."""

    description: str | None = Field(default=None, max_length=500)

    @property
    def attribute_names(self) -> frozenset[str]:
        return frozenset(a.name for a in self.attributes)

    @model_validator(mode="after")
    def _attribute_names_are_unique(self) -> Self:
        if len(self.attribute_names) != len(self.attributes):
            raise ValueError(f"{self.name}: duplicate attribute name")
        return self

    @model_validator(mode="after")
    def _primary_key_is_declared_and_marked(self) -> Self:
        missing = set(self.primary_key) - self.attribute_names
        if missing:
            raise ValueError(f"{self.name}: primary key names undeclared attributes {missing}")
        marked = {a.name for a in self.attributes if a.is_key}
        if marked != set(self.primary_key):
            raise ValueError(
                f"{self.name}: is_key marks {marked or '{}'} but the primary key is "
                f"{set(self.primary_key)} — the matcher reads both and they must agree"
            )
        return self

    @model_validator(mode="after")
    def _only_a_document_relation_has_document_paths(self) -> Self:
        if self.document_path is not None:
            return self
        projected = [a.name for a in self.attributes if a.document_path is not None]
        if projected:
            raise ValueError(
                f"{self.name}: {projected} claim a document origin, but the relation is not "
                f"declared as a projection of one"
            )
        return self

    @model_validator(mode="after")
    def _key_attributes_are_not_nullable(self) -> Self:
        nullable_key = [a.name for a in self.attributes if a.is_key and a.nullable]
        if nullable_key:
            raise ValueError(f"{self.name}: key attributes cannot be nullable: {nullable_key}")
        return self


class SharedKeyDescriptor(ContractModel):
    """The source's own name for the shared key, and its own spelling of the value.

    `§4.6`. The assignment asks for one column with the same value across sources under
    possibly different names; Setu goes further and makes the *representation* differ too,
    which is what gives `§11` normalization something real to do.

    Declaring the spelling here is what makes predicate pushdown legal. `§10.2` inverts a
    canonical predicate back into each source's literal — the mediator can ask `theft` for
    its lowercase compact form — instead of fetching whole relations and filtering locally.
    """

    attribute: Identifier
    """This source's name for it: ``plate_text``, ``vehicle_regn``, ``registration_mark``,
    ``veh_reg_num``, ``vehicle_id`` (`H1`)."""

    plate_format: PlateFormat
    relations: tuple[str, ...] = Field(min_length=1)
    """Every relation in this source that carries the shared key."""


class SourceDescriptor(ContractModel):
    """A source's complete self-description."""

    source_id: Identifier
    authority: str = Field(min_length=1, max_length=200)
    """The fictional body that owns it. `C§4.4` counts source ownership as matching
    evidence, and `§13.2` precedence is declared per authority."""

    engine: StorageEngine
    wire_format: WireFormat
    schema_version: str = Field(min_length=1, max_length=40)
    """Bumped by the source when its schema changes. `§16.3` diffs it per session; a change
    the mediator did not expect breaks the affected mapping rules loudly and names them."""

    relations: tuple[RelationDescriptor, ...] = Field(min_length=1)
    shared_key: SharedKeyDescriptor
    serves_candidates: bool = False
    """Whether this source can answer ``GET /candidates`` (`D-012`).

    Only a source holding an identity column can: `§12.1` stage 1 resolves a damaged plate
    against `rto` alone. `§10.3` reads this and prunes the others before dispatch, so
    "we did not ask" stays distinct from "it did not answer" (`§16`).
    """

    @property
    def relation_names(self) -> frozenset[str]:
        return frozenset(r.name for r in self.relations)

    def relation(self, name: str) -> RelationDescriptor:
        for candidate in self.relations:
            if candidate.name == name:
                return candidate
        raise KeyError(f"{self.source_id} declares no relation {name!r}")

    @model_validator(mode="after")
    def _relation_names_are_unique(self) -> Self:
        if len(self.relation_names) != len(self.relations):
            raise ValueError(f"{self.source_id}: duplicate relation name")
        return self

    @model_validator(mode="after")
    def _shared_key_is_actually_present(self) -> Self:
        """`§4.6` requires every source to carry the shared key. A descriptor that named an
        attribute the source does not have would send the planner pushing a predicate into
        a column that is not there, and the source would answer nothing — arriving at the
        GUI as `§14.2`'s confusion by a side door."""
        for relation_name in self.shared_key.relations:
            if relation_name not in self.relation_names:
                raise ValueError(
                    f"{self.source_id}: shared key claims relation {relation_name!r}, "
                    f"which is not declared"
                )
            if self.shared_key.attribute not in self.relation(relation_name).attribute_names:
                raise ValueError(
                    f"{self.source_id}: relation {relation_name!r} does not declare the "
                    f"shared key attribute {self.shared_key.attribute!r}"
                )
        return self

    @model_validator(mode="after")
    def _foreign_keys_resolve_within_this_source(self) -> Self:
        """A reference to a relation this source does not have is either a typo or a
        cross-source foreign key. The second is forbidden outright (`§4`, `§6.3`)."""
        for relation in self.relations:
            for attribute in relation.attributes:
                target = attribute.references
                if target is None:
                    continue
                if target.relation not in self.relation_names:
                    raise ValueError(
                        f"{self.source_id}.{relation.name}.{attribute.name} references "
                        f"{target.relation!r}, which this source does not declare — sources "
                        f"are isolated and hold no cross-source foreign keys (§4, §6.3)"
                    )
                if target.attribute not in self.relation(target.relation).attribute_names:
                    raise ValueError(
                        f"{self.source_id}.{relation.name}.{attribute.name} references "
                        f"{target.relation}.{target.attribute}, which is not declared"
                    )
        return self
