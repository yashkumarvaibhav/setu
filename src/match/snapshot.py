"""The offline profiling snapshot (`SETU-0020`, `§8.1`, `C§3.3`).

`§8.1`: "The matcher never sees a DDL file. It sees exactly what an integrator on the
outside of an autonomous source would see." And `§8.2`'s instance signal is computed
"without moving bulk data" — from `/profile`'s summaries, never from rows.

So the matcher works from a **snapshot**: descriptors and profiles pulled once from all
five wrappers and written to disk. Three reasons, and the third is the one that matters.

*It is honest.* An integrator matching against an autonomous source gets a copy at a
point in time, not a live connection. Matching against a live database would be a
different, easier problem than the one `§8` claims to solve.

*It is reproducible.* `§8.3` publishes precision and recall against a gold set. A score
computed from a moving target is not a measurement, and re-running the matcher would
produce numbers nobody could reconcile.

*It makes drift visible.* `§8.3` again: "Re-running the matcher against a changed source
produces a diff against [the accepted set] — which is how `§16.3` detects schema drift."
Two snapshots are what a diff is taken between.

A snapshot records **which sources did not answer** rather than omitting them. A matcher
fed four descriptors where five were expected would silently produce a four-source
correspondence group, and nothing downstream could tell that from a genuine four-source
group (`§14.2`, again, arriving in the matcher).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from common.descriptor import SourceDescriptor
from common.profile import SourceProfile
from common.result import Answered, NoResponse
from mediator.catalog import SourceCatalog

SNAPSHOT_RELATIVE = Path("var") / "match" / "snapshot"
DESCRIPTORS = "descriptors"
PROFILES = "profiles"
MANIFEST = "manifest.json"


class SnapshotError(RuntimeError):
    """The snapshot on disk is missing or unusable."""


@dataclass(frozen=True)
class SourceSnapshot:
    """One source, as the matcher sees it."""

    source_id: str
    descriptor: SourceDescriptor
    profile: SourceProfile | None
    """`None` when the source served a descriptor but not a profile. Kept distinct from
    an *empty* profile: `Isim` must be able to say it had no instance evidence, rather
    than scoring as though the evidence was blank."""


@dataclass(frozen=True)
class Snapshot:
    """Everything the matcher runs against, and what it could not get."""

    taken_at: datetime
    sources: dict[str, SourceSnapshot]
    unavailable: dict[str, str]
    """source id → why. Recorded, never dropped: a matcher fed four descriptors where
    five were expected would produce a four-source group indistinguishable from a real
    one."""

    @property
    def complete(self) -> bool:
        return not self.unavailable

    def descriptors(self) -> tuple[SourceDescriptor, ...]:
        return tuple(s.descriptor for s in self.sources.values())

    def attributes(self) -> list[tuple[str, str, str]]:
        """Every `(source_id, relation, attribute)` the matcher may consider."""
        return [
            (source_id, relation.name, attribute.name)
            for source_id, snapshot in sorted(self.sources.items())
            for relation in snapshot.descriptor.relations
            for attribute in relation.attributes
        ]


def capture(catalog: SourceCatalog) -> Snapshot:
    """Pull `/descriptor` and `/profile` from every registered source."""
    sources: dict[str, SourceSnapshot] = {}
    unavailable: dict[str, str] = {}
    for registration in catalog.registrations:
        source_id = registration.source_id
        result = catalog.fetch_descriptor(source_id)
        if isinstance(result, NoResponse):
            unavailable[source_id] = f"{result.reason.value}: {result.detail}"
            continue
        if not isinstance(result, Answered):
            unavailable[source_id] = "descriptor: unexpected outcome"
            continue
        sources[source_id] = SourceSnapshot(
            source_id=source_id,
            descriptor=result.payload,
            profile=_fetch_profile(catalog, source_id),
        )
    return Snapshot(taken_at=datetime.now(UTC), sources=sources, unavailable=unavailable)


def _fetch_profile(catalog: SourceCatalog, source_id: str) -> SourceProfile | None:
    """A profile is best-effort at this level.

    A missing profile degrades `Isim` for one source; a missing **descriptor** removes
    the source from the matcher entirely. Those are different failures, so they are
    handled at different levels — the catalog reports why the profile is absent, and the
    snapshot records the source with `profile=None` rather than dropping it.
    """
    result = catalog.fetch_profile(source_id)
    return result.payload if isinstance(result, Answered) else None


def write(snapshot: Snapshot, root: Path) -> Path:
    """Write the snapshot under `root`, replacing any previous one."""
    base = root / SNAPSHOT_RELATIVE
    for name in (DESCRIPTORS, PROFILES):
        directory = base / name
        directory.mkdir(parents=True, exist_ok=True)
        for stale in directory.glob("*.json"):
            stale.unlink()
    for source_id, source in snapshot.sources.items():
        (base / DESCRIPTORS / f"{source_id}.json").write_text(
            source.descriptor.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        if source.profile is not None:
            (base / PROFILES / f"{source_id}.json").write_text(
                source.profile.model_dump_json(indent=2) + "\n", encoding="utf-8"
            )
    manifest: dict[str, Any] = {
        "taken_at": snapshot.taken_at.isoformat(),
        "sources": sorted(snapshot.sources),
        "with_profile": sorted(
            s for s, v in snapshot.sources.items() if v.profile is not None
        ),
        "unavailable": snapshot.unavailable,
        "complete": snapshot.complete,
    }
    (base / MANIFEST).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return base


def read(root: Path) -> Snapshot:
    """Load a snapshot written by :func:`write`."""
    base = root / SNAPSHOT_RELATIVE
    manifest_path = base / MANIFEST
    if not manifest_path.is_file():
        raise SnapshotError(
            f"no profiling snapshot at {base} — run: bin/setu snapshot (§8.1)"
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sources: dict[str, SourceSnapshot] = {}
    for source_id in manifest.get("sources", []):
        descriptor_path = base / DESCRIPTORS / f"{source_id}.json"
        if not descriptor_path.is_file():
            raise SnapshotError(f"snapshot names {source_id} but has no descriptor for it")
        profile_path = base / PROFILES / f"{source_id}.json"
        sources[source_id] = SourceSnapshot(
            source_id=source_id,
            descriptor=SourceDescriptor.model_validate_json(
                descriptor_path.read_text(encoding="utf-8")
            ),
            profile=(
                SourceProfile.model_validate_json(profile_path.read_text(encoding="utf-8"))
                if profile_path.is_file()
                else None
            ),
        )
    return Snapshot(
        taken_at=datetime.fromisoformat(manifest["taken_at"]),
        sources=sources,
        unavailable=dict(manifest.get("unavailable", {})),
    )


def format_snapshot(snapshot: Snapshot) -> str:
    lines = [
        f"PROFILING SNAPSHOT — taken {snapshot.taken_at.isoformat(timespec='seconds')}",
        "",
        f"{'SOURCE':<11}{'RELATIONS':>10}{'ATTRIBUTES':>12}{'PROFILE':>10}",
    ]
    for source_id, source in sorted(snapshot.sources.items()):
        relations = len(source.descriptor.relations)
        attributes = sum(len(r.attributes) for r in source.descriptor.relations)
        profile = "yes" if source.profile is not None else "no"
        lines.append(f"{source_id:<11}{relations:>10}{attributes:>12}{profile:>10}")
    lines.append("")
    if snapshot.unavailable:
        lines.append("NOT captured — the matcher will run against fewer sources than expected:")
        for source_id, why in sorted(snapshot.unavailable.items()):
            lines.append(f"  [!] {source_id}: {why}")
        lines.append(
            "    A correspondence group built from this snapshot is missing these sources "
            "because they did not answer, not because they hold nothing (§14.2)."
        )
    else:
        lines.append(f"complete: all {len(snapshot.sources)} sources captured")
    return "\n".join(lines) + "\n"
