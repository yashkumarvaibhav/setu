"""Integrity checks, split universes and labelled queries for the matching benchmark.

A split's universe is what a live deployment would hold, minus the other split: the
unchanged Part A baseline (including its dense ZZ0AAA block), the shared Part B camera
and insurer, and the native rows of that split's labelled vehicles only. Rows reach the
matcher as wrapper-shaped ProjectionSnapshots; labels stay in this module.
"""

from __future__ import annotations

import ast
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from common.records import NativeRecord, ProjectionSnapshot, make_snapshot
from record_match.five import project
from record_match.rank import comparison
from sources.generator.build import generate_corpus
from sources.generator.part_b import corpus_hash, generate_part_b

ROOT = Path(__file__).resolve().parents[2]
V1 = Path("benchmarks/part-b/v1")
SOURCES = ("rto", "anpr", "insurance", "theft", "morth")
KEYS = {
    "cameras": "camera_id",
    "plate_reads": "read_id",
    "observed_vehicle": "read_id",
    "owner": "owner_id",
    "registration": "registration_mark",
    "fitness": "registration_mark",
    "hypothecation": "registration_mark",
    "insurer": "insurer_code",
    "policy": "policy_no",
    "claim": "claim_id",
    "theft_report": "fir_no",
    "scrappage": "cert_no",
    "enforcement_case": "case_ref",
    "challan": "challan_no",
}
LABEL_KEYS = ("fixture", "cohort", "split", "entity", "clean", "expected", "truth")
# Request-time packages: none may reach the offline truth or this benchmark.
REQUEST_PACKAGES = ("record_match", "mediator", "gui", "wrappers", "ocr", "cleanse", "common")
FORBIDDEN_IMPORTS = ("matchbench", "sources.generator.part_b", "sources.generator.part_b_artifacts")


class IntegrityError(Exception):
    pass


@dataclass(frozen=True)
class Record:
    index: int
    locator: tuple[str, str, str]
    source: str
    relation: str
    raw: str
    comparison: str
    vehicle: bool
    entity: str | None
    context: Mapping[str, str]
    order: tuple[str, str, str, str] = ("", "", "", "")  # rank_all's tie order after scores


@dataclass(frozen=True)
class Query:
    id: str
    direction: str
    texts: tuple[str, ...]
    cluster: str
    expected: frozenset[int]
    excluded: frozenset[int] = frozenset()
    read_id: int | None = None
    cohort: str = ""
    source: str = ""
    context_state: str = "none"
    noisy: bool = False
    arm: str = "recorded"


@dataclass
class Universe:
    split: str
    snapshots: tuple[ProjectionSnapshot, ...]
    records: tuple[Record, ...]
    plate_documents: tuple[str, ...]
    by_value: dict[str, tuple[int, ...]] = field(default_factory=dict)
    vehicle_values: tuple[str, ...] = ()
    values: tuple[str, ...] = ()
    reads: dict[int, Record] = field(default_factory=dict)
    vehicle_set: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        grouped: dict[str, list[int]] = {}
        for r in self.records:
            grouped.setdefault(r.comparison, []).append(r.index)
        self.by_value = {k: tuple(v) for k, v in grouped.items()}
        self.values = tuple(sorted(grouped))
        self.vehicle_values = tuple(sorted({r.comparison for r in self.records if r.vehicle}))
        self.vehicle_set = frozenset(self.vehicle_values)
        self.reads = {
            json.loads(r.locator[2])["read_id"]: r
            for r in self.records
            if (r.source, r.relation) == ("anpr", "plate_reads")
        }

    def read(self, read_id: int) -> Record | None:
        return self.reads.get(read_id)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def locator(record: NativeRecord) -> tuple[str, str, str]:
    return (record.source_id, record.relation, json.dumps(record.key, sort_keys=True))


def load_manifest(root: Path = ROOT) -> dict[str, Any]:
    return dict(json.loads((root / V1 / "manifest.json").read_text()))


# ── Integrity ───────────────────────────────────────────────────────────────


def check_checksums(directory: Path) -> dict[str, str]:
    pinned = json.loads((directory / "checksums.json").read_text())
    actual = {name: sha256(directory / name) for name in pinned}
    bad = sorted(n for n in pinned if pinned[n] != actual[n])
    if bad:
        raise IntegrityError(f"checksum mismatch: {', '.join(bad)}")
    return actual


def check_regeneration(manifest: Mapping[str, Any]) -> str:
    corpus = generate_part_b()
    native = corpus_hash(corpus.datasets)
    if native != manifest["native_hash"]:
        raise IntegrityError("regenerated native hash differs from the manifest")
    regenerated = [(e["id"], e["split"], e["clean"]["plate"]) for e in corpus.truth["entities"]]
    pinned = [(e["id"], e["split"], e["clean"]["plate"]) for e in manifest["entities"]]
    if regenerated != pinned:
        raise IntegrityError("regenerated entity split labels differ from the manifest")
    return native


def check_splits(directory: Path, manifest: Mapping[str, Any]) -> dict[str, int]:
    counts = {}
    seen: set[str] = set()
    for split in ("validation", "test"):
        pinned = json.loads((directory / f"{split}.json").read_text())
        ids = {e["id"] for e in manifest["entities"] if e["split"] == split}
        if set(pinned["entities"]) != ids or pinned["entity_count"] != len(ids):
            raise IntegrityError(f"{split} membership differs from the manifest")
        if pinned["native_hash"] != manifest["native_hash"]:
            raise IntegrityError(f"{split} pins a different native hash")
        if ids & seen:
            raise IntegrityError("validation and test share an entity")
        seen |= ids
        counts[split] = len(ids)
    if seen != {e["id"] for e in manifest["entities"]}:
        raise IntegrityError("an entity is in neither split")
    return counts


def check_entities(manifest: Mapping[str, Any]) -> dict[str, int]:
    owner: dict[tuple[str, str, str], str] = {}
    for entity in manifest["entities"]:
        for record in entity["records"]:
            key = (record["source"], record["relation"], json.dumps(record["key"], sort_keys=True))
            if key in owner and owner[key] != entity["id"]:
                raise IntegrityError(f"entity records are not disjoint: {key}")
            owner[key] = entity["id"]
    split = {e["id"]: e["split"] for e in manifest["entities"]}
    plates = {e["id"]: e["clean"]["plate"] for e in manifest["entities"]}
    coverage = {"validation": 0, "test": 0}
    for left, right in manifest["hard_negatives"]:
        if split[left] != split[right]:
            raise IntegrityError(f"hard negative pair crosses splits: {left}/{right}")
        a, b = plates[left], plates[right]
        if len(a) != len(b) or sum(x != y for x, y in zip(a, b, strict=True)) != 1:
            raise IntegrityError(f"hard negative pair is not one character apart: {left}/{right}")
        coverage[split[left]] += 1
    if min(coverage.values()) < 2:
        raise IntegrityError(f"too few hard negative pairs per split: {coverage}")
    return coverage


def check_no_match(manifest: Mapping[str, Any]) -> dict[str, int]:
    plates = {e["clean"]["plate"] for e in manifest["entities"]}
    counts = {"validation": 0, "test": 0}
    for item in manifest["no_match"]:
        if item["expected_entities"] or item["query"] in plates:
            raise IntegrityError("a no-match query names an entity")
        counts[item["split"]] += 1
    if min(counts.values()) < 4:
        raise IntegrityError(f"too few no-match queries per split: {counts}")
    return counts


def check_snapshot_isolation(universe: Universe, manifest: Mapping[str, Any]) -> int:
    ids = {e["id"] for e in manifest["entities"]} | set(manifest["fixtures"])
    checked = 0
    for snapshot in universe.snapshots:
        for record in snapshot.records:
            for key, value in record.values.items():
                if key in LABEL_KEYS or (isinstance(value, str) and value in ids):
                    raise IntegrityError(f"label leaked into {snapshot.source_id}: {key}")
            checked += 1
    return checked


def check_imports(root: Path = ROOT) -> int:
    scanned = 0
    for package in REQUEST_PACKAGES:
        for path in sorted((root / "src" / package).rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if "benchmarks/" in text or "benchmarks\\" in text:
                raise IntegrityError(f"{path.relative_to(root)} names the benchmarks directory")
            for node in ast.walk(ast.parse(text)):
                names = (
                    [a.name for a in node.names]
                    if isinstance(node, ast.Import)
                    else [node.module or ""]
                    if isinstance(node, ast.ImportFrom)
                    else []
                )
                for name in names:
                    if name.startswith(FORBIDDEN_IMPORTS):
                        raise IntegrityError(f"{path.relative_to(root)} imports {name}")
            scanned += 1
    return scanned


def verify(root: Path = ROOT) -> dict[str, Any]:
    directory = root / V1
    manifest = load_manifest(root)
    checks: list[dict[str, Any]] = []

    def run(name: str, fn: Any, *args: Any) -> Any:
        value = fn(*args)
        checks.append({"name": name, "ok": True, "detail": value})
        return value

    run("checksums", check_checksums, directory)
    run("regenerated_native_hash", check_regeneration, manifest)
    sizes = run("split_membership", check_splits, directory, manifest)
    run("entity_disjoint", check_entities, manifest)
    checks.append(
        {
            "name": "hard_negative_coverage",
            "ok": True,
            "detail": dict(check_entities(manifest)),
        }
    )
    run("no_match_queries", check_no_match, manifest)
    universes = {s: build_universe(manifest, s) for s in ("validation", "test")}
    run(
        "label_isolation_snapshots",
        lambda: {s: check_snapshot_isolation(u, manifest) for s, u in universes.items()},
    )
    run("label_isolation_imports", check_imports, root)
    counts = {}
    for split, universe in universes.items():
        qs = queries(universe, manifest)
        counts[split] = {
            "entities": sizes[split],
            "universe_records": len(universe.records),
            "distinct_plate_values": len(universe.values),
            "vehicles": sum(r.vehicle for r in universe.records),
            "forward_queries": sum(q.direction == "forward" for q in qs),
            "reverse_queries": sum(q.direction == "reverse" for q in qs),
        }
    return {
        "checks": checks,
        "counts": counts,
        "artifacts": {name: sha256(directory / name) for name in sorted(_json_names(directory))},
    }


def _json_names(directory: Path) -> list[str]:
    return [p.name for p in directory.glob("*.json")]


# ── Universe and queries ────────────────────────────────────────────────────


def _flat(row: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, dict):
            out.update(
                {f"{key}_{k}": v for k, v in value.items() if not isinstance(v, (dict, list))}
            )
        elif not isinstance(value, list):
            out[key] = value
    return out


def _part_a() -> dict[str, dict[str, list[dict[str, Any]]]]:
    a = generate_corpus()
    return {
        "anpr": {
            "cameras": a.cameras,
            "plate_reads": a.plate_reads,
            "observed_vehicle": a.observed_vehicle,
        },
        "rto": {
            "owner": a.owners,
            "registration": a.registrations,
            "fitness": a.fitness,
            "hypothecation": a.hypothecation,
        },
        "insurance": {"insurer": a.insurers, "policy": a.policies, "claim": a.claims},
        "theft": {"theft_report": list(a.theft_reports), "scrappage": list(a.scrappage)},
        "morth": {"enforcement_case": a.enforcement_cases, "challan": a.challans},
    }


def _owned(
    manifest: Mapping[str, Any], entities: frozenset[str]
) -> dict[tuple[str, str, str], str]:
    owned = {}
    for entity in manifest["entities"]:
        if entity["id"] in entities:
            for r in entity["records"]:
                owned[(r["source"], r["relation"], json.dumps(r["key"], sort_keys=True))] = entity[
                    "id"
                ]
    return owned


def build_universe(
    manifest: Mapping[str, Any], split: str, *, entities: frozenset[str] | None = None
) -> Universe:
    """split='all' builds the full live corpus (both splits) for the dense measurement."""
    chosen = entities or frozenset(
        e["id"] for e in manifest["entities"] if split == "all" or e["split"] == split
    )
    owned = _owned(manifest, chosen)
    marks = {key[2]: entity for key, entity in owned.items() if key[:2] == ("rto", "registration")}
    b = generate_part_b().datasets
    a = _part_a()
    snapshots = []
    labels: dict[tuple[str, str, str], str] = {}
    for source in SOURCES:
        rows = []
        for relation in sorted(set(a[source]) | set(b[source])):
            key_name = KEYS[relation]
            for row in a[source].get(relation, []):
                rows.append((relation, {key_name: row[key_name]}, _flat(row)))
            for row in b[source].get(relation, []):
                key = {key_name: row[key_name]}
                ident = (source, relation, json.dumps(key, sort_keys=True))
                entity = owned.get(ident)
                if relation in ("fitness", "hypothecation"):
                    entity = marks.get(json.dumps({"registration_mark": row[key_name]}))
                if relation == "owner":
                    entity = (
                        "support"
                        if any(
                            r["owner_id"] == row["owner_id"]
                            for r in b["rto"]["registration"]
                            if json.dumps({"registration_mark": r["registration_mark"]}) in marks
                        )
                        else None
                    )
                if relation in ("cameras", "insurer"):
                    entity = "support"
                if entity is None:
                    continue  # another split's vehicle: absent from this universe
                if entity != "support":
                    labels[ident] = entity
                rows.append((relation, key, _flat(row)))
        snapshots.append(make_snapshot(source, rows))
    projected = [e for s in snapshots for e in project(s)]
    records = tuple(
        Record(
            index=i,
            locator=locator(e.plate.record),
            source=e.plate.record.source_id,
            relation=e.plate.record.relation,
            raw=e.plate.raw,
            comparison=e.plate.comparison,
            vehicle=(e.plate.record.source_id, e.plate.record.relation) == ("rto", "registration"),
            entity=labels.get(locator(e.plate.record)),
            context={f: v.comparison for f, v in e.context.items()},
            order=(
                e.plate.comparison,
                e.plate.record.source_id,
                e.plate.record.relation,
                str(sorted(e.plate.record.key.items())),
            ),
        )
        for i, e in enumerate(projected)
    )
    return Universe(
        split=split,
        snapshots=tuple(snapshots),
        records=records,
        plate_documents=tuple(e.plate.comparison for e in projected),
    )


def _context_state(cohort: str, member: int, record: Record) -> str:
    if record.source != "anpr":
        return "none"
    if cohort == "context_missing_conflict":
        return "conflicting" if member % 2 else "missing"
    if not record.context:
        return "missing"
    if cohort in ("model_colour", "combined", "ocr_substitution"):
        return "noisy"
    return "agreeing"


def queries(universe: Universe, manifest: Mapping[str, Any]) -> list[Query]:
    result: list[Query] = []
    by_entity: dict[str, list[Record]] = {}
    for r in universe.records:
        if r.entity:
            by_entity.setdefault(r.entity, []).append(r)
    for entity in manifest["entities"]:
        held = by_entity.get(entity["id"])
        if not held:
            continue
        member = (
            int(entity["fixture"].rsplit("_", 1)[-1]) - 1 if entity["fixture"][-1].isdigit() else 0
        )
        clean = comparison(entity["clean"]["plate"])
        anchors = [r for r in held if r.vehicle]
        rto_rows = {r.index for r in held if r.source == "rto"}
        for r in held:
            if r.source == "rto":
                continue
            read = json.loads(r.locator[2]).get("read_id") if r.source == "anpr" else None
            result.append(
                Query(
                    id=f"F:{entity['id']}:{r.source}:{r.relation}:{r.locator[2]}",
                    direction="forward",
                    texts=(r.raw,),
                    cluster=entity["id"],
                    expected=frozenset(a.index for a in anchors),
                    read_id=read,
                    cohort=entity["cohort"],
                    source=r.source,
                    context_state=_context_state(entity["cohort"], member, r),
                    noisy=r.comparison != clean,
                )
            )
        for anchor in anchors:
            result.append(
                Query(
                    id=f"R:{entity['id']}",
                    direction="reverse",
                    texts=(anchor.raw,),
                    cluster=entity["id"],
                    expected=frozenset(r.index for r in held if r.index not in rto_rows),
                    excluded=frozenset(rto_rows),
                    cohort=entity["cohort"],
                    source="rto",
                    context_state="registration",
                )
            )
    for i, item in enumerate(manifest["no_match"]):
        if item["split"] == universe.split or universe.split == "all":
            result.append(
                Query(
                    id=f"N:{i}",
                    direction="forward",
                    texts=(item["query"],),
                    cluster=f"no-match-{i}",
                    expected=frozenset(),
                    cohort="no_match",
                    source="typed",
                    context_state="none",
                )
            )
    return result
