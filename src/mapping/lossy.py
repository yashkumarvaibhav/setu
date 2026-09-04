"""`D-004` / `§9.2` lossy-mediation check (`SETU-0026`, `C§5.2.1`, `F32`).

GAV destroys a relationship when a source spans several global relations without
carrying enough columns to reconstruct the global key. Setu chose GAV *because*
no source is in that position; this module is the check, not the paragraph.

A source is lossy when it feeds two or more global relations and at least one of
those splits cannot reconstruct `vrn` — neither the fetched relation carries the
source's shared key, nor a join path inside the source reaches a relation that
does. `rto.owner` does not store `registration_mark`; the Owner view's join
through `registration.owner_id` is what keeps it off `F32`.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from common.descriptor import SourceDescriptor
from mapping.rules import GlobalView
from mapping.views import GAV_VIEWS


@dataclass(frozen=True)
class LossyRow:
    """One row of the `§9.2` table."""

    source_id: str
    global_relations: tuple[str, ...]
    spans_several: bool
    carries_key_in_each: bool
    lossy: bool

    def describe(self) -> str:
        span = "yes" if self.spans_several else "no"
        key = "yes" if self.carries_key_in_each else "no"
        flag = "yes" if self.lossy else "no"
        fed = ", ".join(self.global_relations) if self.global_relations else "(none)"
        return (
            f"{self.source_id}: spans={span} key_in_each={key} lossy={flag} feeds [{fed}]"
        )


def _globals_fed(source_id: str, views: Sequence[GlobalView]) -> tuple[str, ...]:
    fed = [
        view.relation
        for view in views
        if any(fetch.source_id == source_id for fetch in view.fetches)
    ]
    return tuple(fed)


def _key_relations(descriptor: SourceDescriptor) -> frozenset[str]:
    return frozenset(descriptor.shared_key.relations)


def _split_carries_key(view: GlobalView, source_id: str, key_rels: frozenset[str]) -> bool:
    """Can this source reconstruct vrn for this global relation?"""
    fetched = tuple(
        fetch.relation for fetch in view.fetches if fetch.source_id == source_id
    )
    if not fetched:
        return True
    if any(relation in key_rels for relation in fetched):
        return True
    for rule in view.rules:
        if rule.source != source_id:
            continue
        if any(step.relation in key_rels for step in rule.join_path):
            return True
    return False


def lossy_table(
    descriptors: Sequence[SourceDescriptor],
    views: Sequence[GlobalView] = GAV_VIEWS,
) -> tuple[LossyRow, ...]:
    """Re-run the `§9.2` table against a catalog. A sixth source is a new row."""
    rows: list[LossyRow] = []
    by_id = {item.source_id: item for item in descriptors}
    mentioned: set[str] = set(by_id)
    for view in views:
        for fetch in view.fetches:
            mentioned.add(fetch.source_id)
    for source_id in sorted(mentioned):
        fed = _globals_fed(source_id, views)
        spans = len(fed) > 1
        descriptor = by_id.get(source_id)
        if descriptor is None:
            carries = False
        else:
            key_rels = _key_relations(descriptor)
            carries = all(
                _split_carries_key(view, source_id, key_rels)
                for view in views
                if any(fetch.source_id == source_id for fetch in view.fetches)
            )
        rows.append(
            LossyRow(
                source_id=source_id,
                global_relations=fed,
                spans_several=spans,
                carries_key_in_each=carries if spans else True,
                lossy=spans and not carries,
            )
        )
    return tuple(rows)


def assert_not_lossy(
    descriptors: Sequence[SourceDescriptor],
    views: Sequence[GlobalView] = GAV_VIEWS,
) -> tuple[LossyRow, ...]:
    """The decision's stated trigger: fail if any source is in F32's position."""
    rows = lossy_table(descriptors, views)
    offenders = [row for row in rows if row.lossy]
    if offenders:
        named = "; ".join(row.describe() for row in offenders)
        raise AssertionError(f"lossy mediation (F32): {named}")
    return rows


def sources_by_global(views: Sequence[GlobalView] = GAV_VIEWS) -> dict[str, tuple[str, ...]]:
    fed: dict[str, list[str]] = defaultdict(list)
    for view in views:
        for fetch in view.fetches:
            if fetch.source_id not in fed[view.relation]:
                fed[view.relation].append(fetch.source_id)
    return {relation: tuple(sources) for relation, sources in fed.items()}
