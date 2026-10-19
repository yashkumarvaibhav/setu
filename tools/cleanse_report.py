#!/usr/bin/env python3
"""Offline SETU-0069 field-level report: clean false positives and abstentions.

Runs the request-time preview (seed knowledge v1) over wrapper-shaped snapshots of the
generated Part A + Part B corpus, then scores ONLY here, offline, against the committed
labels in benchmarks/part-b/v1/manifest.json. Request code never sees these labels.
Default split is validation; the held-out test split is left for SETU-0068.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cleanse.dictionary import load_dictionaries, normalize  # noqa: E402
from cleanse.preview import Knowledge, preview  # noqa: E402
from cleanse.seed import seed_trees  # noqa: E402
from common.records import SnapshotReport, content_hash, make_snapshot  # noqa: E402
from record_match.rank import load_config  # noqa: E402
from sources.generator.build import generate_corpus  # noqa: E402
from sources.generator.part_b import generate_part_b  # noqa: E402

ATTRIBUTES = {
    ("anpr", "observed_vehicle"): {
        "make_seen": "make",
        "model_seen": "model",
        "colour_seen": "colour",
        "body_type": "body",
    },
    ("rto", "registration"): {"make": "make", "model": "model", "colour": "colour"},
}
KEYS = {"cameras": "camera_id", "registration": "registration_mark"}


def snapshots() -> dict[str, SnapshotReport | None]:
    a, b = generate_corpus(), generate_part_b().datasets
    rows = {
        "anpr": {
            "cameras": a.cameras + b["anpr"]["cameras"],
            "plate_reads": a.plate_reads + b["anpr"]["plate_reads"],
            "observed_vehicle": a.observed_vehicle + b["anpr"]["observed_vehicle"],
        },
        "rto": {"registration": a.registrations + b["rto"]["registration"]},
    }
    out: dict[str, SnapshotReport | None] = {}
    for source, relations in rows.items():
        flat = [
            (rel, {KEYS.get(rel, "read_id"): row[KEYS.get(rel, "read_id")]}, row)
            for rel in sorted(relations)
            for row in relations[rel]
        ]
        snap = make_snapshot(source, flat)
        out[source] = SnapshotReport(
            source_id=source, state="answered", snapshot=snap, latency_ms=0.0
        )
    return out


def report(split: str = "validation") -> dict[str, Any]:
    dictionaries = load_dictionaries(ROOT / "config/cleanse/dictionaries.json")
    trees = seed_trees(dictionaries)
    knowledge = Knowledge(
        version=1,
        digest=content_hash({f: t.model_dump(mode="json") for f, t in trees.items()}),
        trees=trees,
    )
    result = preview(
        reports=snapshots(),
        knowledge=knowledge,
        dictionaries=dictionaries,
        config=load_config(ROOT),
        include=("proposed", "conflict", "unresolved", "missing", "clean"),
        limit=10**6,
    )
    outcome = {
        (p.source, p.relation, json.dumps(p.key, sort_keys=True), p.field): p
        for p in result.proposals
    }
    manifest = json.loads((ROOT / "benchmarks/part-b/v1/manifest.json").read_text())
    fields: dict[str, Counter[str]] = {f: Counter() for f in ("make", "model", "colour", "body")}
    errors: list[dict[str, Any]] = []
    labelled: set[tuple[str, str, str, str]] = set()
    for entity in manifest["entities"]:
        if entity["split"] != split:
            continue
        for record in entity["records"]:
            attrs = ATTRIBUTES.get((record["source"], record["relation"]))
            if not attrs:
                continue
            key = json.dumps(record["key"], sort_keys=True)
            for attribute, field in attrs.items():
                ident = (record["source"], record["relation"], key, field)
                labelled.add(ident)
                p = outcome[ident]
                expected, recorded = record["expected"][attribute], record["recorded"][attribute]
                count = fields[field]
                if normalize(recorded) == normalize(expected):
                    count["clean_values"] += 1
                    if p.status == "proposed":
                        count["clean_false_positive"] += 1
                        errors.append(
                            {
                                "kind": "clean_false_positive",
                                "fixture": entity["fixture"],
                                "source": p.source,
                                "field": field,
                                "raw": p.raw,
                                "suggested": p.suggested,
                            }
                        )
                    elif p.status == "clean":
                        count["clean_kept"] += 1
                    else:
                        count[f"clean_flagged_{p.status}"] += 1
                else:
                    count["noisy_values"] += 1
                    if p.status == "proposed" and normalize(p.suggested) == normalize(expected):
                        count["corrected"] += 1
                    elif p.status == "proposed":
                        count["wrong_correction"] += 1
                        errors.append(
                            {
                                "kind": "wrong_correction",
                                "fixture": entity["fixture"],
                                "source": p.source,
                                "field": field,
                                "raw": p.raw,
                                "suggested": p.suggested,
                                "expected": expected,
                            }
                        )
                    else:
                        count[f"abstained_{p.status}"] += 1
    baseline: Counter[str] = Counter()
    for ident, p in outcome.items():
        if ident not in labelled and not _part_b_key(ident, manifest):
            baseline[f"{p.field}:{p.status}"] += 1
    return {
        "task": "SETU-0069",
        "split": split,
        "knowledge": "seed v1",
        "knowledge_digest": knowledge.digest,
        "dictionary_version": dictionaries.version,
        "dictionary_digest": dictionaries.digest,
        "scope": (
            "ANPR observed_vehicle make/model/colour/body; RTO registration make/model/colour"
        ),
        "fields": {f: dict(sorted(c.items())) for f, c in fields.items()},
        "errors": errors,
        "part_a_baseline_unlabelled": dict(sorted(baseline.items())),
        "note": (
            "Hand-set rules and thresholds; validation labels were inspected while setting "
            "the fuzzy minimum 0.70 and the witness link bound/margin 1.0. Not an accuracy "
            "claim for real data; the test split is untouched."
        ),
    }


def _part_b_key(ident: tuple[str, str, str, str], manifest: dict[str, Any]) -> bool:
    keys = getattr(_part_b_key, "keys", None)
    if keys is None:
        keys = {
            (r["source"], r["relation"], json.dumps(r["key"], sort_keys=True))
            for e in manifest["entities"]
            for r in e["records"]
        }
        _part_b_key.keys = keys  # type: ignore[attr-defined]
    return ident[:3] in keys


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("validation",), default="validation")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    text = json.dumps(report(args.split), indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
