"""Offline B§7 artifacts. These files are excluded from the shared runtime image."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

from .part_b import PartBCorpus, corpus_hash, generate_part_b


def _write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def write_native(out: Path, datasets: dict[str, dict[str, list[dict[str, Any]]]]) -> None:
    for source, relations in datasets.items():
        for relation, rows in relations.items():
            if source == "morth":
                for row in rows:
                    key = row["case_ref"] if relation == "enforcement_case" else row["challan_no"]
                    _write(out / source / relation / (key.replace("/", "-") + ".json"), row)
            elif source == "theft":
                path = out / source / (relation + ".csv")
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("w", newline="") as handle:
                    if rows:
                        writer = csv.DictWriter(
                            handle, fieldnames=list(rows[0]), lineterminator="\n"
                        )
                        writer.writeheader()
                        writer.writerows(rows)
            else:
                _write(out / source / (relation + ".json"), rows)


def _smoke(corpus: PartBCorpus, ids: list[str]) -> dict[str, dict[str, list[dict[str, Any]]]]:
    entities = [e for e in corpus.truth["entities"] if e["id"] in ids]
    records = [r for e in entities for r in e["records"]]
    result: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for source, relations in corpus.datasets.items():
        result[source] = {}
        for relation, rows in relations.items():
            keys = [
                r["key"] for r in records if r["source"] == source and r["relation"] == relation
            ]
            result[source][relation] = [
                row for row in rows if any(all(row[k] == v for k, v in key.items()) for key in keys)
            ]
    # Include source-owned parents/children that carry no offline comparison label.
    owners = {r["owner_id"] for r in result["rto"]["registration"]}
    marks = {r["registration_mark"] for r in result["rto"]["registration"]}
    result["rto"]["owner"] = [r for r in corpus.datasets["rto"]["owner"] if r["owner_id"] in owners]
    result["rto"]["fitness"] = [
        r for r in corpus.datasets["rto"]["fitness"] if r["registration_mark"] in marks
    ]
    cameras = {r["camera_id"] for r in result["anpr"]["plate_reads"]}
    result["anpr"]["cameras"] = [
        r for r in corpus.datasets["anpr"]["cameras"] if r["camera_id"] in cameras
    ]
    result["insurance"]["insurer"] = corpus.datasets["insurance"]["insurer"]
    return result


def emit_offline(out: Path) -> dict[str, Any]:
    if out.exists() and any(out.iterdir()):
        # Versioned output must not silently retain stale native files.
        raise ValueError("offline output must be empty; generate into a new directory")
    corpus = generate_part_b()
    manifest = corpus.truth
    manifest["input_hashes"] = {
        f"{source}.{relation}": corpus_hash(rows)
        for source, relations in corpus.datasets.items()
        for relation, rows in relations.items()
    }
    manifest["native_hash"] = corpus_hash(corpus.datasets)
    manifest["generator_hashes"] = {
        name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest()
        for name in ("part_b.py", "build.py", "catalog.py", "plates.py")
    }
    manifest["cohort_sizes"] = {
        c: sum(e["cohort"] == c for e in manifest["entities"])
        for c in dict.fromkeys(e["cohort"] for e in manifest["entities"])
    }
    write_native(out / "native", corpus.datasets)
    for split in ("validation", "test"):
        ids = [e["id"] for e in manifest["entities"] if e["split"] == split]
        queries = [q for q in manifest["no_match"] if q["split"] == split]
        _write(
            out / (split + ".json"),
            {
                "version": manifest["version"],
                "split": split,
                "entities": ids,
                "entity_count": len(ids),
                "no_match": queries,
                "native_hash": manifest["native_hash"],
            },
        )
    smoke: list[str] = []
    for cohort in manifest["cohort_sizes"]:
        eligible = [
            e for e in manifest["entities"] if e["cohort"] == cohort and e["split"] == "validation"
        ]
        smoke.extend(
            e["id"] for e in eligible[: 2 if cohort in {"close_negative", "cornerstone"} else 1]
        )
    _write(
        out / "smoke.json",
        {
            "entities": smoke,
            "entity_count": len(smoke),
            "split": "validation subset",
            "version": manifest["version"],
        },
    )
    write_native(out / "smoke", _smoke(corpus, smoke))
    _write(out / "manifest.json", manifest)
    _write(
        out / "checksums.json",
        {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.glob("*.json"))},
    )
    return manifest


def inspect_fixture(directory: Path, name: str) -> dict[str, Any]:
    manifest = json.loads((directory / "manifest.json").read_text())
    entity_id = manifest["fixtures"][name]
    return next(e for e in manifest["entities"] if e["id"] == entity_id)
