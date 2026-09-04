"""F08's optimizer: prune, order, budget (`SETU-0030`, `§10.3`, `C§2.2`).

Reformulation (`§10.2`) produces per-source `QueryRequest`s. This module decides
which of those to send, in which wave, and which registered sources not to ask
at all. Dispatch itself is `mediator.execute`.

Four rules, each corresponding to a way the obvious plan is wrong:

* **Prune, and say so.** A source the query does not need is `PRUNED` with a
  reason. `§16` and `§14.4` both require "we did not ask" to be distinct from
  "it did not answer" on screen; a missing row in the plan would collapse them.
* **Never scan a keyed relation to join it.** Q2's insurance subquery arrives
  unrestricted because the window sits on `anpr`. Fetching the whole policy
  relation would be an empty-looking answer for vehicles that were never asked
  about. Wave 1 binds those keys from the anchor, or does not call insurance.
* **Anchor-first when identity is not a plate.** Q4 starts at `Owner`; `rto`
  (the `Vehicle` view's source) resolves identity and the rest are keyed on
  what it returned, not on the predicate the caller happened to write.
* **Join-only fetches wait for their parent.** `cameras`, `owner`, `insurer`
  are not unrestricted wrapper calls (`SETU-0029`); they are follow-ups on the
  join attribute after the parent relation answers.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from common.descriptor import SourceDescriptor
from common.query import QueryRequest
from mapping.rules import FetchSpec, GlobalView
from mapping.views import GAV_VIEWS, view_named
from mediator.catalog import SourceRegistration
from mediator.query import GlobalQuery
from mediator.reformulate import UnfoldResult, reformulate


class Disposition(StrEnum):
    """Whether the plan intends to call the source. Failure is an execution fact."""

    PRUNED = "PRUNED"
    SCHEDULED = "SCHEDULED"


class CallRole(StrEnum):
    ENTRY = "entry"
    FOLLOW_UP = "follow_up"


@dataclass(frozen=True)
class SourceIntent:
    source_id: str
    disposition: Disposition
    reason: str
    budget_ms: int
    wave: int | None


@dataclass(frozen=True)
class PlannedCall:
    """One wrapper request the executor may send, after any identity bind."""

    source_id: str
    request: QueryRequest
    wave: int
    role: CallRole
    parent: tuple[str, str] | None = None
    join_attribute: str | None = None
    parent_attribute: str | None = None
    keyed_on: tuple[str, ...] = ()
    origin: str = "unfold"


@dataclass(frozen=True)
class QueryPlan:
    """What the `§19.3` trace renders before and after dispatch."""

    query: GlobalQuery
    unfold: UnfoldResult
    sources: tuple[SourceIntent, ...]
    calls: tuple[PlannedCall, ...]

    @property
    def pruned_ids(self) -> frozenset[str]:
        return frozenset(
            item.source_id for item in self.sources if item.disposition is Disposition.PRUNED
        )

    @property
    def scheduled_ids(self) -> frozenset[str]:
        return frozenset(
            item.source_id
            for item in self.sources
            if item.disposition is Disposition.SCHEDULED
        )

    def intent(self, source_id: str) -> SourceIntent:
        for item in self.sources:
            if item.source_id == source_id:
                return item
        raise KeyError(source_id)

    def wave_entries(self, wave: int) -> tuple[PlannedCall, ...]:
        return tuple(
            call
            for call in self.calls
            if call.wave == wave and call.role is CallRole.ENTRY
        )

    def wave_follow_ups(self, wave: int) -> tuple[PlannedCall, ...]:
        return tuple(
            call
            for call in self.calls
            if call.wave == wave and call.role is CallRole.FOLLOW_UP
        )


def identity_source_id() -> str:
    """The source `§10.3` resolves identity at. Derived from the `Vehicle` view, not named."""
    return view_named("Vehicle").fetches[0].source_id


def starts_from_owner(query: GlobalQuery) -> bool:
    """Q4's shape: the query's entry relation is `Owner`, not a plate on `Vehicle`."""
    return bool(query.relations) and query.relations[0] == "Owner"


def plan_query(
    query: GlobalQuery,
    descriptors: Mapping[str, SourceDescriptor],
    registrations: Sequence[SourceRegistration],
    views: Sequence[GlobalView] = GAV_VIEWS,
) -> QueryPlan:
    """Unfold then compile. The usual entry point."""
    return compile_plan(
        reformulate(query, descriptors, views),
        descriptors,
        registrations,
        views,
    )


def compile_plan(
    unfold: UnfoldResult,
    descriptors: Mapping[str, SourceDescriptor],
    registrations: Sequence[SourceRegistration],
    views: Sequence[GlobalView] = GAV_VIEWS,
) -> QueryPlan:
    """Assign waves, prune unused registrations, schedule join follow-ups."""
    del descriptors
    query = unfold.query
    by_id = {item.source_id: item for item in registrations}
    needed = unfold.source_ids
    unknown = sorted(needed - set(by_id))
    if unknown:
        raise KeyError(
            f"unfold named sources the catalog does not register: {', '.join(unknown)}"
        )

    identity = identity_source_id()
    owner_first = starts_from_owner(query)
    consumers = _consumer_sources(query, unfold)
    waiting = set(consumers)
    if owner_first:
        waiting.update(source_id for source_id in needed if source_id != identity)
    waiting.discard(identity)

    intents: list[SourceIntent] = []
    for registration in registrations:
        source_id = registration.source_id
        if source_id not in needed:
            intents.append(
                SourceIntent(
                    source_id=source_id,
                    disposition=Disposition.PRUNED,
                    reason=_prune_reason(source_id, query),
                    budget_ms=registration.budget_ms,
                    wave=None,
                )
            )
            continue
        wave = 1 if source_id in waiting else 0
        if owner_first and source_id == identity:
            why = (
                f"identity anchor: query {query.label or 'ad-hoc'} starts at Owner; "
                f"{source_id} resolves identity before fan-out (§10.3)"
            )
        elif source_id in waiting:
            producers = _producers_for(source_id, query, unfold, identity, owner_first)
            why = (
                f"wave 1: keyed on {', '.join(producers) or identity} identity; "
                f"not fetched unrestricted (§10.3, §14.2)"
            )
        else:
            why = f"wave 0: independent call for query {query.label or 'ad-hoc'}"
        intents.append(
            SourceIntent(
                source_id=source_id,
                disposition=Disposition.SCHEDULED,
                reason=why,
                budget_ms=registration.budget_ms,
                wave=wave,
            )
        )

    wave_of = {
        item.source_id: item.wave or 0
        for item in intents
        if item.disposition is Disposition.SCHEDULED
    }
    entries: list[PlannedCall] = []
    entry_keys: set[tuple[str, str]] = set()
    for subquery in unfold.subqueries:
        source_id = subquery.source_id
        keyed_on = (
            _producers_for(source_id, query, unfold, identity, owner_first)
            if source_id in waiting
            else ()
        )
        call = PlannedCall(
            source_id=source_id,
            request=subquery.request,
            wave=wave_of[source_id],
            role=CallRole.ENTRY,
            keyed_on=keyed_on,
            origin="unfold",
        )
        entries.append(call)
        entry_keys.add((source_id, subquery.request.relation))

    follow_ups = _follow_up_calls(query, views, wave_of, entry_keys)
    calls = tuple(entries + follow_ups)
    return QueryPlan(query=query, unfold=unfold, sources=tuple(intents), calls=calls)


def format_query_plan(plan: QueryPlan) -> str:
    """Owner-check text: pruned sources named, with reasons, before any dispatch."""
    label = plan.query.label or "ad-hoc"
    lines = [f"plan {label}"]
    pruned = [item for item in plan.sources if item.disposition is Disposition.PRUNED]
    if pruned:
        lines.append("  PRUNED")
        for item in pruned:
            lines.append(f"    {item.source_id}")
            lines.append(f"      {item.reason}")
    waves = sorted({call.wave for call in plan.calls})
    for wave in waves:
        entries = plan.wave_entries(wave)
        if not entries:
            continue
        keyed = sorted(
            {
                producer
                for call in entries
                for producer in call.keyed_on
            }
        )
        header = f"  WAVE {wave}"
        if keyed:
            header += f" (keyed on {', '.join(keyed)})"
        lines.append(header)
        for call in entries:
            lines.append(f"    {call.source_id}.{call.request.relation}")
            if not call.request.predicates:
                if call.keyed_on:
                    lines.append(
                        f"      waiting for identity from {', '.join(call.keyed_on)} "
                        "— will not be fetched unrestricted"
                    )
                else:
                    lines.append("      (no pushed predicate)")
                continue
            for pred in call.request.predicates:
                lines.append(f"      {pred.op.value} {pred.attribute}")
    follow = [call for call in plan.calls if call.role is CallRole.FOLLOW_UP]
    if follow:
        lines.append("  FOLLOW-UP")
        for call in follow:
            parent = (
                f"{call.parent[0]}.{call.parent[1]}" if call.parent else "parent"
            )
            lines.append(
                f"    {call.source_id}.{call.request.relation} after {parent}"
                + (f" on {call.join_attribute}" if call.join_attribute else "")
            )
    return "\n".join(lines) + "\n"


def _prune_reason(source_id: str, query: GlobalQuery) -> str:
    mentioned = ", ".join(query.relations)
    label = query.label or "ad-hoc"
    return (
        f"not asked: query {label} mentions {mentioned}, which do not unfold "
        f"onto {source_id} (§10.3). This is not a missing required source (§14.4) "
        f"and is not a source that failed to answer (§14.2)."
    )


def _sources_of(relation: str) -> frozenset[str]:
    return frozenset(fetch.source_id for fetch in view_named(relation).fetches)


def _restricted_sources(unfold: UnfoldResult) -> frozenset[str]:
    return frozenset(
        item.source_id for item in unfold.subqueries if item.request.predicates
    )


def _consumer_sources(query: GlobalQuery, unfold: UnfoldResult) -> frozenset[str]:
    """Sources on the unrestricted side of a cross-source join.

    They wait for identity keys. Dispatching them as a table scan is the Q2
    defect: insurance would look like it answered, about every vehicle.
    """
    restricted = _restricted_sources(unfold)
    consumers: set[str] = set()
    for join in query.joins:
        left = _sources_of(join.left.relation)
        right = _sources_of(join.right.relation)
        for left_id in left:
            for right_id in right:
                if left_id == right_id:
                    continue
                left_ready = left_id in restricted
                right_ready = right_id in restricted
                if left_ready and not right_ready:
                    consumers.add(right_id)
                elif right_ready and not left_ready:
                    consumers.add(left_id)
                elif not left_ready and not right_ready:
                    consumers.add(right_id)
    return frozenset(consumers)


def _producers_for(
    source_id: str,
    query: GlobalQuery,
    unfold: UnfoldResult,
    identity: str,
    owner_first: bool,
) -> tuple[str, ...]:
    if owner_first and source_id != identity:
        return (identity,)
    restricted = _restricted_sources(unfold)
    found: list[str] = []
    for join in query.joins:
        left = _sources_of(join.left.relation)
        right = _sources_of(join.right.relation)
        if source_id in left:
            found.extend(
                other for other in right if other != source_id and other in restricted
            )
        if source_id in right:
            found.extend(
                other for other in left if other != source_id and other in restricted
            )
    return tuple(dict.fromkeys(found))


def _split_ref(ref: str) -> tuple[str | None, str]:
    if "." not in ref:
        return None, ref
    alias, attribute = ref.split(".", 1)
    return alias, attribute


def _follow_up_calls(
    query: GlobalQuery,
    views: Sequence[GlobalView],
    wave_of: Mapping[str, int],
    entry_keys: set[tuple[str, str]],
) -> list[PlannedCall]:
    """Join-only fetches, keyed on the parent relation's join attribute (`§9.3.1`)."""
    del views
    seen: set[tuple[str, str]] = set()
    out: list[PlannedCall] = []
    for relation_name in query.relations:
        view = view_named(relation_name)
        by_alias: dict[str, FetchSpec] = {fetch.alias: fetch for fetch in view.fetches}
        for fetch in view.fetches:
            if fetch.key_predicate is not None:
                continue
            if fetch.on_left is None or fetch.on_right is None:
                continue
            parent_alias, parent_attr = _split_ref(fetch.on_left)
            _, child_attr = _split_ref(fetch.on_right)
            if parent_alias is None:
                continue
            parent_spec = by_alias.get(parent_alias)
            if parent_spec is None:
                continue
            parent_key = (parent_spec.source_id, parent_spec.relation)
            if parent_key not in entry_keys:
                continue
            child_key = (fetch.source_id, fetch.relation)
            if child_key in seen or child_key in entry_keys:
                continue
            if fetch.source_id not in wave_of:
                continue
            seen.add(child_key)
            out.append(
                PlannedCall(
                    source_id=fetch.source_id,
                    request=QueryRequest(relation=fetch.relation, predicates=()),
                    wave=wave_of[fetch.source_id],
                    role=CallRole.FOLLOW_UP,
                    parent=parent_key,
                    join_attribute=child_attr,
                    parent_attribute=parent_attr,
                    keyed_on=(parent_spec.source_id,),
                    origin="join",
                )
            )
    return out
