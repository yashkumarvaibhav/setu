"""Restore the reviewed mapping baseline used by the synthetic demonstration."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from mapping.compile import compile_all
from mapping.views import GAV_VIEWS
from match.review import run_into_store
from match.store import Correspondence, CorrespondenceStore, PairKey

DEMO_ACTOR = "committed-demo-baseline"
DEMO_NOTE = "Restored from the committed demonstration mapping baseline."


class DemoBaselineError(RuntimeError):
    """The published mapping catalog could not be restored into the review ledger."""


@dataclass(frozen=True)
class DemoBaseline:
    accepted_count: int
    mapping_set_version: str

    def as_dict(self) -> dict[str, object]:
        return {
            "accepted_count": self.accepted_count,
            "mapping_set_version": self.mapping_set_version,
        }


def required_demo_mappings() -> tuple[PairKey, ...]:
    """The explicit source-to-global pairings published by the GAV catalog."""
    return tuple(
        dict.fromkeys(
            pairing
            for view in GAV_VIEWS
            for rule in view.rules
            if rule.requires_accepted
            for pairing in (rule.pairing_key(),)
            if pairing is not None
        )
    )


def restore_demo_mapping_baseline(
    app_root: Path,
    store: CorrespondenceStore,
) -> DemoBaseline:
    """Accept the committed demo catalog, without promoting arbitrary matcher output.

    Most published pairs are emitted directly by the matcher. A deliberately lossy
    mapping may instead be represented by another candidate for the same source
    attribute; in that case this performs the same attributed edit as the review UI.
    All required pairs are resolved before any decision is changed.
    """
    if not store.all():
        run_into_store(app_root, store)

    required = required_demo_mappings()
    by_key = {item.key: item for item in store.all()}
    required_set = frozenset(required)
    edits: dict[PairKey, Correspondence] = {}
    used_candidates: set[PairKey] = set()

    for key in required:
        if key in by_key:
            continue
        source_triple = key[:3]
        candidates = sorted(
            (
                item
                for item in by_key.values()
                if item.key[:3] == source_triple
                and item.key not in required_set
                and item.key not in used_candidates
            ),
            key=lambda item: (-item.wsim, item.key),
        )
        if not candidates:
            rendered = ".".join(source_triple) + " -> " + ".".join(key[3:])
            raise DemoBaselineError(
                f"The committed demonstration mapping {rendered} has no review evidence."
            )
        edits[key] = candidates[0]
        used_candidates.add(candidates[0].key)

    for key in required:
        candidate = edits.get(key)
        if candidate is None:
            store.accept(key, DEMO_ACTOR)
            continue
        store.edit(
            candidate.key,
            DEMO_ACTOR,
            global_relation=key[3],
            global_attribute=key[4],
            note=DEMO_NOTE,
        )

    accepted = store.accepted_set()
    compile_all(accepted=accepted.members)
    return DemoBaseline(
        accepted_count=len(accepted.members),
        mapping_set_version=accepted.content_hash,
    )
