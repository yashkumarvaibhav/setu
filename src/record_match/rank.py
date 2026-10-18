"""Exhaustive provisional ranking; a score offers evidence, never an identity decision."""

from __future__ import annotations

import tomllib
from pathlib import Path

from common.records import (
    AnprMatch,
    NativeRecord,
    PlateEvidence,
    ProjectionSnapshot,
    VehicleCandidate,
    content_hash,
)
from mediator.resolve import confusion_distance


def comparison(raw: str) -> str:
    return "".join(c for c in raw.upper() if c.isascii() and c.isalnum())


def load_config(root: Path) -> dict[str, str | int | float]:
    raw = tomllib.loads((root / "config/record-matcher.toml").read_text())
    config: dict[str, str | int | float] = dict(raw)
    # This baseline reuses Part A's exact implementation; refuse a misleading config.
    if config["edit_cost"] != 1.0 or config["ocr_substitution_cost"] != 0.3:
        raise ValueError("legacy weighted-distance costs must match the published baseline")
    config["digest"] = content_hash(raw)
    return config


def plate_of(row: NativeRecord, snapshot: ProjectionSnapshot, attribute: str) -> PlateEvidence:
    raw = str(row.values[attribute])
    return PlateEvidence(
        record=row,
        raw=raw,
        comparison=comparison(raw),
        source_attribute=attribute,
        mapping_rule_id=f"PB-PLATE-{row.source_id}-1",
        origin="native registry value" if row.source_id == "rto" else "ANPR read",
        retrieved_at=snapshot.observed_at,
        snapshot_digest=snapshot.digest,
        source_complete=snapshot.complete,
    )


def rank_vehicles(
    query: str,
    rto: ProjectionSnapshot,
    anpr: ProjectionSnapshot,
    config: dict[str, str | int | float],
) -> tuple[VehicleCandidate, ...]:
    observed = comparison(query)
    limit = float(config["max_distance"])
    version = str(config["version"]) + ":" + str(config["digest"])
    reads = [plate_of(r, anpr, "plate_text") for r in anpr.records if r.relation == "plate_reads"]
    contexts: dict[int | str | float | bool | None, list[NativeRecord]] = {}
    cameras = {r.key.get("camera_id"): r for r in anpr.records if r.relation == "cameras"}
    for row in anpr.records:
        if row.relation == "observed_vehicle":
            contexts.setdefault(row.key.get("read_id"), []).append(row)
    # Deduplicate comparison strings only for computation; retain EVERY native read.
    distances: dict[tuple[str, str], float] = {}

    def distance(left: str, right: str) -> float:
        key = (left, right)
        if key not in distances:
            distances[key] = confusion_distance(left, right)
        return distances[key]

    candidates: list[VehicleCandidate] = []
    for row in rto.records:
        if row.relation != "registration":
            continue
        plate = plate_of(row, rto, "registration_mark")
        score = distance(observed, plate.comparison)
        if not plate.comparison or score > limit:
            continue
        evidence = []
        for read in reads:
            score_read = distance(plate.comparison, read.comparison)
            if not read.comparison or score_read > limit:
                continue
            context = list(contexts.get(read.record.key.get("read_id"), []))
            camera = cameras.get(read.record.values.get("camera_id"))
            if camera is not None:
                context.append(camera)
            evidence.append(
                AnprMatch(
                    plate=read,
                    distance=score_read,
                    similarity=1 - score_read / max(len(plate.comparison), len(read.comparison)),
                    config_version=version,
                    context=tuple(context),
                )
            )
        evidence.sort(key=lambda e: (e.distance, str(e.plate.record.key)))
        candidates.append(
            VehicleCandidate(
                plate=plate,
                distance=score,
                similarity=1 - score / max(len(observed), len(plate.comparison)),
                config_version=version,
                anpr=tuple(evidence),
            )
        )
    candidates.sort(key=lambda c: (c.distance, c.plate.comparison, str(c.plate.record.key)))
    return tuple(candidates)
