"""Schema drift detection (`SETU-0018`, `§16.3`, `C§5.1`).

GAV's known weakness: the global schema's mappings are written against the sources'
schemas, so a source that changes one breaks its mappings silently. `§16.3` answers that
by fetching `/descriptor` per session and diffing it — the system **detects** the weakness
rather than pretending it cannot happen.

Two shapes here, and the split matters.

:func:`diff` compares two descriptors and says what changed. It is about schemas.

:func:`broken_rules` takes those changes and a set of mapping rules and says **which rules
stopped working**. It is about consequences, and it is what `§16.3` actually promises:
"a renamed or dropped attribute breaks its mapping rules loudly and names them". A diff
alone would report that `insurance.policy.pol_status` is gone and leave someone to work
out that `MR-011` was the thing that read it.

The rule set is an **input**, not something this module owns. The accepted correspondence
set comes from `§8.3` review and is `P03`'s to produce; the catalog consumes whatever it
is given, which is also what lets this be tested before that exists.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from common.descriptor import RelationDescriptor, SourceDescriptor
from mapping.rules import GlobalView


class ChangeKind(StrEnum):
    """What happened to a schema between two descriptor fetches."""

    RELATION_ADDED = "RELATION_ADDED"
    RELATION_DROPPED = "RELATION_DROPPED"
    ATTRIBUTE_ADDED = "ATTRIBUTE_ADDED"
    ATTRIBUTE_DROPPED = "ATTRIBUTE_DROPPED"
    TYPE_CHANGED = "TYPE_CHANGED"
    NULLABILITY_CHANGED = "NULLABILITY_CHANGED"
    KEY_CHANGED = "KEY_CHANGED"
    DATE_FORMAT_CHANGED = "DATE_FORMAT_CHANGED"
    SHARED_KEY_CHANGED = "SHARED_KEY_CHANGED"
    SCHEMA_VERSION_CHANGED = "SCHEMA_VERSION_CHANGED"


BREAKING = frozenset(
    {
        ChangeKind.RELATION_DROPPED,
        ChangeKind.ATTRIBUTE_DROPPED,
        ChangeKind.TYPE_CHANGED,
        ChangeKind.DATE_FORMAT_CHANGED,
        ChangeKind.SHARED_KEY_CHANGED,
    }
)
"""Changes that break a rule reading the affected attribute.

An added relation or attribute breaks nothing — nothing was mapped to it yet. A
nullability or key change is reported and not treated as breaking on its own: it changes
what the data can contain, not whether the mapping can still read it.

`DATE_FORMAT_CHANGED` is here because it is the quietest of all of them. A rule that keeps
parsing `DD-MM-YYYY` after a source switched to `YYYY-MM-DD` does not fail; it returns
the wrong day, and `§14` classifies a policy as expired against that day.
"""


@dataclass(frozen=True)
class SchemaChange:
    """One difference between two descriptors of the same source."""

    source_id: str
    kind: ChangeKind
    relation: str | None
    attribute: str | None
    before: str | None
    after: str | None

    @property
    def breaking(self) -> bool:
        return self.kind in BREAKING

    def describe(self) -> str:
        where = ".".join(part for part in (self.source_id, self.relation, self.attribute) if part)
        if self.before is None and self.after is not None:
            return f"{where}: {self.kind.value} ({self.after})"
        if self.after is None and self.before is not None:
            return f"{where}: {self.kind.value} (was {self.before})"
        return f"{where}: {self.kind.value} {self.before} -> {self.after}"


@dataclass(frozen=True)
class MappingRule:
    """One rule that reads one source attribute.

    A stand-in shape for `§9`'s mapping rules, carrying only what drift detection needs:
    a rule id to name, and the attribute it depends on. `P03` supplies the real set.
    """

    rule_id: str
    source_id: str
    relation: str
    attribute: str


@dataclass(frozen=True)
class BrokenRule:
    """A rule that stopped working, and the change that stopped it."""

    rule: MappingRule
    change: SchemaChange

    def describe(self) -> str:
        return f"{self.rule.rule_id} broken by {self.change.describe()}"


def diff(before: SourceDescriptor, after: SourceDescriptor) -> list[SchemaChange]:
    """Every difference between two descriptors of the same source."""
    if before.source_id != after.source_id:
        raise ValueError(
            f"refusing to diff {before.source_id} against {after.source_id} — a diff "
            f"across sources is not drift, it is a bug in the caller"
        )
    source_id = after.source_id
    changes: list[SchemaChange] = []

    if before.schema_version != after.schema_version:
        changes.append(
            SchemaChange(
                source_id, ChangeKind.SCHEMA_VERSION_CHANGED, None, None,
                before.schema_version, after.schema_version,
            )
        )
    if (
        before.shared_key.attribute != after.shared_key.attribute
        or before.shared_key.plate_format is not after.shared_key.plate_format
    ):
        changes.append(
            SchemaChange(
                source_id, ChangeKind.SHARED_KEY_CHANGED, None, before.shared_key.attribute,
                f"{before.shared_key.attribute}/{before.shared_key.plate_format.value}",
                f"{after.shared_key.attribute}/{after.shared_key.plate_format.value}",
            )
        )

    old_relations = {r.name: r for r in before.relations}
    new_relations = {r.name: r for r in after.relations}
    for name in sorted(set(old_relations) - set(new_relations)):
        changes.append(
            SchemaChange(source_id, ChangeKind.RELATION_DROPPED, name, None, name, None)
        )
    for name in sorted(set(new_relations) - set(old_relations)):
        changes.append(
            SchemaChange(source_id, ChangeKind.RELATION_ADDED, name, None, None, name)
        )

    for name in sorted(set(old_relations) & set(new_relations)):
        changes.extend(_relation_diff(source_id, old_relations[name], new_relations[name]))
    return changes


def _relation_diff(
    source_id: str, before: RelationDescriptor, after: RelationDescriptor
) -> list[SchemaChange]:
    old = {a.name: a for a in before.attributes}
    new = {a.name: a for a in after.attributes}
    name = after.name
    changes: list[SchemaChange] = []
    for attribute in sorted(set(old) - set(new)):
        changes.append(
            SchemaChange(
                source_id, ChangeKind.ATTRIBUTE_DROPPED, name, attribute, attribute, None
            )
        )
    for attribute in sorted(set(new) - set(old)):
        changes.append(
            SchemaChange(
                source_id, ChangeKind.ATTRIBUTE_ADDED, name, attribute, None, attribute
            )
        )
    for attribute in sorted(set(old) & set(new)):
        a, b = old[attribute], new[attribute]
        if a.declared_type is not b.declared_type:
            changes.append(
                SchemaChange(
                    source_id, ChangeKind.TYPE_CHANGED, name, attribute,
                    a.declared_type.value, b.declared_type.value,
                )
            )
        if a.date_format is not b.date_format:
            changes.append(
                SchemaChange(
                    source_id, ChangeKind.DATE_FORMAT_CHANGED, name, attribute,
                    a.date_format.value if a.date_format else None,
                    b.date_format.value if b.date_format else None,
                )
            )
        if a.nullable != b.nullable:
            changes.append(
                SchemaChange(
                    source_id, ChangeKind.NULLABILITY_CHANGED, name, attribute,
                    str(a.nullable), str(b.nullable),
                )
            )
        if a.is_key != b.is_key:
            changes.append(
                SchemaChange(
                    source_id, ChangeKind.KEY_CHANGED, name, attribute,
                    str(a.is_key), str(b.is_key),
                )
            )
    return changes


def broken_rules(
    changes: Sequence[SchemaChange],
    rules: Iterable[MappingRule],
) -> list[BrokenRule]:
    """Which rules the changes broke, named (`§16.3`).

    A dropped **relation** breaks every rule reading any of its attributes, not only
    rules that named the relation — dropping `policy` takes `policy.pol_status` with it,
    and a detector that reported only the relation would leave someone to work out which
    rules died with it.
    """
    broken: list[BrokenRule] = []
    for rule in rules:
        for change in changes:
            if not change.breaking or change.source_id != rule.source_id:
                continue
            if change.kind is ChangeKind.SHARED_KEY_CHANGED:
                broken.append(BrokenRule(rule=rule, change=change))
                continue
            if change.relation != rule.relation:
                continue
            if change.kind is ChangeKind.RELATION_DROPPED:
                broken.append(BrokenRule(rule=rule, change=change))
                continue
            if change.attribute == rule.attribute:
                broken.append(BrokenRule(rule=rule, change=change))
    return broken


@dataclass(frozen=True)
class DriftInspection:
    """One source's descriptor diff plus the GAV rules the diff broke."""

    changes: tuple[SchemaChange, ...]
    broken: tuple[BrokenRule, ...]

    @property
    def loud(self) -> bool:
        return bool(self.broken)

    def raise_if_broken(self) -> None:
        if self.loud:
            raise SchemaDriftError(self)


class SchemaDriftError(RuntimeError):
    """A renamed or dropped attribute broke mapping rules. Not a warning (`§16.3`)."""

    def __init__(self, inspection: DriftInspection) -> None:
        self.inspection = inspection
        self.broken_ids = tuple(item.rule.rule_id for item in inspection.broken)
        super().__init__(report(inspection.changes, inspection.broken))


def inspect_source(
    before: SourceDescriptor,
    after: SourceDescriptor,
    rules: Iterable[MappingRule],
) -> DriftInspection:
    """Diff two descriptors of one source and name the mapping rules that broke."""
    source_rules = [rule for rule in rules if rule.source_id == after.source_id]
    changes = tuple(diff(before, after))
    broken = tuple(broken_rules(changes, source_rules))
    return DriftInspection(changes, broken)


def rules_from_views(views: Sequence[GlobalView] | None = None) -> tuple[MappingRule, ...]:
    """The real GAV rules, as the four-field shape drift detection reads.

    `SETU-0018` took a stand-in list because no mapping rules existed yet.
    `SETU-0019` could only name a dropped column. This is the assertion those
    tasks deferred: a renamed attribute names `MR-011`, not just `pol_status`.
    """
    if views is None:
        from mapping.views import GAV_VIEWS

        views = GAV_VIEWS
    out: list[MappingRule] = []
    seen: set[tuple[str, str, str, str]] = set()
    for view in views:
        for rule in view.rules:
            source = rule.source
            relation = rule.source_relation
            if source is None or relation is None:
                continue
            attribute = rule.source_attribute or ""
            key = (rule.rule_id, source, relation, attribute)
            if key in seen:
                continue
            seen.add(key)
            out.append(
                MappingRule(
                    rule_id=rule.rule_id,
                    source_id=source,
                    relation=relation,
                    attribute=attribute,
                )
            )
    return tuple(out)


def report(changes: Sequence[SchemaChange], broken: Sequence[BrokenRule]) -> str:
    """What an operator reads. Loud, and it names the rules (`§16.3`)."""
    if not changes:
        return "no schema drift detected\n"
    lines = [f"SCHEMA DRIFT — {len(changes)} change(s) since the last descriptor fetch", ""]
    for change in changes:
        mark = "!!" if change.breaking else "  "
        lines.append(f"  {mark} {change.describe()}")
    lines.append("")
    if broken:
        lines.append(f"{len(broken)} mapping rule(s) broken:")
        lines.extend(f"  !! {item.describe()}" for item in broken)
    else:
        lines.append("no mapping rule reads a changed attribute")
    return "\n".join(lines) + "\n"
