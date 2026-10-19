"""Offline test helper: wrapper-shaped ANPR/RTO snapshots of the generated Part A + B corpus.

Tests may use the generator and its truth. Request-time cleansing code never does.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any

from cleanse.dictionary import Dictionaries, load_dictionaries
from cleanse.preview import Knowledge
from cleanse.seed import seed_trees
from common.records import ProjectionSnapshot, SnapshotReport, content_hash, make_snapshot
from record_match.rank import load_config
from sources.generator.build import generate_corpus
from sources.generator.part_b import PartBCorpus, generate_part_b

ROOT = Path(__file__).resolve().parents[2]
Rows = dict[str, list[dict[str, Any]]]


@cache
def part_b() -> PartBCorpus:
    return generate_part_b()


@cache
def native() -> dict[str, Rows]:
    a = generate_corpus()
    b = part_b().datasets
    return {
        "anpr": {
            "cameras": a.cameras + b["anpr"]["cameras"],
            "plate_reads": a.plate_reads + b["anpr"]["plate_reads"],
            "observed_vehicle": a.observed_vehicle + b["anpr"]["observed_vehicle"],
        },
        "rto": {"registration": a.registrations + b["rto"]["registration"]},
    }


KEYS = {"cameras": "camera_id", "registration": "registration_mark"}


def snapshot(source: str, rows: Rows) -> ProjectionSnapshot:
    flat = [
        (relation, {KEYS.get(relation, "read_id"): row[KEYS.get(relation, "read_id")]}, row)
        for relation in sorted(rows)
        for row in rows[relation]
    ]
    return make_snapshot(source, flat)


def report(snap: ProjectionSnapshot | None, source: str) -> SnapshotReport:
    if snap is None:
        return SnapshotReport(
            source_id=source, state="no-response", reason="ConnectError", latency_ms=1.0
        )
    return SnapshotReport(
        source_id=source,
        state="answered" if snap.records else "empty",
        snapshot=snap,
        latency_ms=1.0,
    )


def reports(rows: dict[str, Rows] | None = None, *, down: tuple[str, ...] = ()) -> dict:
    rows = rows or native()
    return {s: report(None if s in down else snapshot(s, rows[s]), s) for s in ("anpr", "rto")}


def edited(**changes: dict[int, dict[str, Any] | None]) -> dict[str, Rows]:
    """Copy of the corpus with observed_vehicle rows replaced (None deletes the read)."""
    rows = {s: {r: [dict(x) for x in v] for r, v in d.items()} for s, d in native().items()}
    observed = changes.get("observed", {})
    for relation in ("observed_vehicle", "plate_reads"):
        kept = []
        for row in rows["anpr"][relation]:
            change = observed.get(row["read_id"], {})
            if change is None:
                continue
            if relation == "observed_vehicle":
                row.update(change)
            kept.append(row)
        rows["anpr"][relation] = kept
    return rows


@cache
def dictionaries() -> Dictionaries:
    return load_dictionaries(ROOT / "config/cleanse/dictionaries.json")


@cache
def seed_knowledge() -> Knowledge:
    trees = seed_trees(dictionaries())
    return Knowledge(
        version=1,
        digest=content_hash({f: t.model_dump(mode="json") for f, t in trees.items()}),
        trees=trees,
    )


@cache
def config() -> dict[str, str | int | float]:
    return load_config(ROOT)


def fixture_reads(fixture: str) -> list[int]:
    truth = part_b().truth
    entity = next(e for e in truth["entities"] if e["fixture"] == fixture)
    return [r["key"]["read_id"] for r in entity["records"] if r["relation"] == "observed_vehicle"]
