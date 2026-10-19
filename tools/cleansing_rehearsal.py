#!/usr/bin/env python3
"""Offline scoring of an explicitly authorized synthetic HTTP cleansing rehearsal.

Run only on a disposable seeded installation. Product code never imports this tool,
its generator truth, or the benchmark manifest. --apply authorizes source mutations;
--undo compensates successful writes in reverse order and checks exact native digests.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cleanse.dictionary import normalize  # noqa: E402
from cleanse.reasons import REASONS  # noqa: E402
from cleanse.scan import PLATE_VERSION  # noqa: E402
from common.apitoken import HEADER, api_token  # noqa: E402
from record_match.rank import comparison  # noqa: E402
from sources.generator.build import generate_corpus  # noqa: E402

FIELDS = {
    ("anpr", "plate_reads"): ("plate_text",),
    ("anpr", "observed_vehicle"): ("make_seen", "model_seen", "colour_seen", "body_type"),
    ("rto", "registration"): ("registration_mark", "make", "model", "colour"),
    ("insurance", "policy"): ("vehicle_regn",),
}
PK = {
    "plate_reads": "read_id",
    "observed_vehicle": "read_id",
    "registration": "registration_mark",
    "policy": "policy_no",
}
SOURCES = ("anpr", "rto", "insurance")


def ident(source: str, relation: str, key: dict) -> tuple[str, str, str]:
    return source, relation, json.dumps(key, sort_keys=True)


def equal(attribute: str, a: Any, b: Any) -> bool:
    if attribute in ("plate_text", "registration_mark", "vehicle_regn"):
        return comparison(str(a or "")) == comparison(str(b or ""))
    return normalize(a) == normalize(b)


def truth() -> tuple[dict, dict]:
    corpus = generate_corpus()
    expected = {}
    for source, relation, rows in (
        ("anpr", "plate_reads", corpus.plate_reads),
        ("anpr", "observed_vehicle", corpus.observed_vehicle),
        ("rto", "registration", corpus.registrations),
        ("insurance", "policy", corpus.policies),
    ):
        for row in rows:
            values = {a: row.get(a) for a in FIELDS[source, relation]}
            if source == "anpr" and relation == "plate_reads":
                values["plate_text"] = corpus.image_truth[row["read_id"]]
            expected[ident(source, relation, {PK[relation]: row[PK[relation]]})] = values
    manifest = json.loads((ROOT / "benchmarks/part-b/v1/manifest.json").read_text())
    fixtures = {}
    for entity in manifest["entities"]:
        for row in entity["records"]:
            if (row["source"], row["relation"]) in FIELDS:
                key = ident(row["source"], row["relation"], row["key"])
                expected[key] = row["expected"]
                fixtures[key] = {
                    "fixture": entity["fixture"],
                    "split": entity["split"],
                    "cohort": entity["cohort"],
                }
    return expected, fixtures


def complete_sweep_reasons(result: dict) -> dict:
    """Aggregate final page abstentions after every queued image page was attempted."""
    if result["cycles"][-1]["applied_rows"]:
        raise RuntimeError("Measurement stopped before a stable scan; increase --rounds")
    for group in ("remaining_flags", "residuals"):
        for row in result[group]:
            if row.get("remaining_reason") == "image_deferred":
                row["page_assessment"] = (
                    "Deferred on the first page; no supported proposal across the completed sweep."
                )
                row["remaining_reason"] = "plate_evidence_insufficient"
                row["remaining_explanation"] = REASONS["plate_evidence_insufficient"]
    result["after"]["remaining_reasons"] = dict(
        Counter(row["remaining_reason"] for row in result["remaining_flags"])
    )
    result["image_reason_scope"] = (
        "All pages of the final stable sweep were attempted. The live UI separately "
        "reports images deferred on its current bounded page."
    )
    return result


def run(base: str, apply: bool, undo: bool, rounds: int, task: str = "SETU-0070") -> dict:
    client = httpx.Client(base_url=base, headers={HEADER: api_token(ROOT)}, timeout=180)

    def call(method: str, path: str, body: Any = None) -> dict:
        response = client.request(method, path, json=body)
        response.raise_for_status()
        return response.json()

    def snapshots() -> dict:
        results = {s: call("GET", f"/registry/{s}/records") for s in SOURCES}
        if not all(
            r["state"] in ("answered", "empty") and r["snapshot"]["complete"]
            for r in results.values()
        ):
            raise RuntimeError("Incomplete source coverage; no measurement/clean-dataset claim")
        return {s: r["snapshot"] for s, r in results.items()}

    if apply:
        access = call("GET", "/registry/sources")
        configured = {s["source_id"] for s in access["sources"] if s["write_configured"]}
        if missing := set(SOURCES) - configured:
            raise RuntimeError(
                f"Read-only source(s): {', '.join(sorted(missing))}; "
                "attach their write keys before measurement"
            )
    knowledge = call("GET", "/cleanse/knowledge")
    before = snapshots()
    expected, fixtures = truth()
    aliases = {}

    def field_values(snapshots: dict) -> dict:
        return {
            (
                aliases.get(ident(s, r["relation"], r["key"]), ident(s, r["relation"], r["key"])),
                a,
            ): value
            for s, snapshot in snapshots.items()
            for r in snapshot["records"]
            if (s, r["relation"]) in FIELDS
            for a, value in r["values"].items()
            if a in FIELDS[s, r["relation"]]
        }

    original = field_values(before)
    missing_fixture_rows = [
        key for key in fixtures if not any((key, a) in original for a in expected[key])
    ]
    if missing_fixture_rows:
        raise RuntimeError(
            "Part B fixture coverage is missing; install all three demo slices first"
        )
    all_outcomes = []
    applied_entries = []
    history = []
    first_detected = set()
    first_noise_detected = set()
    final_details = {}
    final_status = {}
    for cycle in range(rounds if apply else 1):
        plans = {}
        statuses = {}
        details = {}
        scan_counts = None
        image_pages = 0
        for start in range(0, 10001, 8):
            scan = call("POST", "/cleanse/scan", {"scope": "all", "image_start": start})
            if not scan["complete"]:
                raise RuntimeError("Source failed during scan; report is incomplete")
            if scan_counts is None:
                scan_counts = {
                    k: scan[k]
                    for k in (
                        "anomaly_count",
                        "noise_count",
                        "missing_count",
                        "unverified_count",
                        "remaining_reasons",
                        "confident_count",
                        "per_source",
                        "counts",
                    )
                }
            image_pages += 1
            for p in scan["proposals"]:
                key = ident(p["source"], p["relation"], p["key"])
                original_key = aliases.get(key, key)
                target = (original_key, p["attribute"])
                if cycle == 0:
                    first_detected.add(target)
                    if p["status"] not in ("missing", "unverified"):
                        first_noise_detected.add(target)
                # Keep the best visible assessment across the bounded image pages.
                if target not in statuses or p["status"] == "proposed":
                    statuses[target] = p["status"]
                    details[target] = {
                        k: p.get(k)
                        for k in ("remaining_reason", "remaining_explanation", "witness_state")
                    }
            if apply:
                review = call("POST", "/cleanse/review", {"scan": scan})
                for item in review["items"]:
                    key = ident(item["source"], item["relation"], item["key"])
                    if key not in plans or len(item["values"]) > len(plans[key]["values"]):
                        plans[key] = item
            print(
                f"cycle {cycle + 1} image page {start}: {scan['anomaly_count']} flagged, "
                f"{scan['confident_count']} proposals; {scan['image_page']['used']} images",
                flush=True,
            )
            if (
                start + scan["image_page"]["used"]
                >= scan["image_page"]["used"] + scan["image_page"]["deferred"]
            ):
                break
        final_status = statuses
        final_details = details
        applied_this_cycle = 0
        ordered = sorted(
            plans.values(),
            key=lambda item: (
                item["source"],
                item["relation"] != "plate_reads",
                item["relation"],
                str(item["key"]),
            ),
        )
        for offset in range(0, len(ordered), 100):
            result = call(
                "POST",
                "/cleanse/apply",
                {
                    "items": ordered[offset : offset + 100],
                    "reason": f"{task} synthetic full-cleanse measurement",
                    "actor": "synthetic-rehearsal",
                },
            )
            for outcome in result["outcomes"]:
                all_outcomes.append(outcome)
                if outcome["status"] != "applied":
                    print(
                        f"{outcome['source']} {outcome['status']}: {outcome.get('message', '')}",
                        flush=True,
                    )
                if outcome["status"] == "unknown":
                    raise RuntimeError(
                        "Unknown write outcome: inspect current record and audit; do not resend"
                    )
                if outcome["status"] != "applied":
                    continue
                applied_this_cycle += 1
                entry = call(
                    "GET", f"/registry/{outcome['source']}/audit-entry/{outcome['audit_ref']}"
                )
                old = entry["old_locator"]
                new = entry["new_locator"]
                old_ident = ident(outcome["source"], old["relation"], old["key"])
                original_key = aliases.get(old_ident, old_ident)
                aliases[ident(outcome["source"], new["relation"], new["key"])] = original_key
                applied_entries.append(
                    {
                        "source": outcome["source"],
                        "audit_ref": outcome["audit_ref"],
                        "original_key": original_key,
                        "before": entry["before"],
                        "after": entry["after"],
                        "rule_version": entry["rule_version"],
                        "dictionary_version": entry["dictionary_version"],
                    }
                )
        if apply and plans and not applied_this_cycle:
            raise RuntimeError(
                "Every reviewed write conflicted; "
                "resolve the reported reasons before measuring quality"
            )
        history.append(
            {
                "cycle": cycle + 1,
                "first_image_page_counts": scan_counts,
                "image_pages": image_pages,
                "reviewed_rows": len(plans),
                "applied_rows": applied_this_cycle,
            }
        )
        if not apply or applied_this_cycle == 0:
            break
    after = snapshots()
    current = field_values(after)
    noisy = {
        (key, a)
        for key, values in expected.items()
        for a, v in values.items()
        if (key, a) in original and not equal(a, original[key, a], v)
    }
    known = {(key, a) for key, values in expected.items() for a in values if (key, a) in original}
    residuals = []
    for key, a in sorted(known):
        wanted = expected[key][a]
        actual = current.get((key, a))
        if not equal(a, actual, wanted):
            residuals.append(
                {
                    "source": key[0],
                    "relation": key[1],
                    "key": json.loads(key[2]),
                    "attribute": a,
                    "recorded": actual,
                    "expected_offline": wanted,
                    "status": final_status.get((key, a), "undetected"),
                    **final_details.get(
                        (key, a),
                        {
                            "remaining_reason": "undetected_canonical",
                            "remaining_explanation": REASONS["undetected_canonical"],
                        },
                    ),
                    **fixtures.get(key, {"fixture": "Part A generator"}),
                }
            )
    changed = []
    false_corrections = []
    for entry in applied_entries:
        key = tuple(entry["original_key"])
        for a, value in entry["after"].items():
            if a not in FIELDS[key[0], key[1]] or entry["before"].get(a) == value:
                continue
            detail = {
                "source": key[0],
                "relation": key[1],
                "key": json.loads(key[2]),
                "attribute": a,
                "before": entry["before"].get(a),
                "after": value,
                "audit_ref": entry["audit_ref"],
            }
            wanted = expected.get(key, {}).get(a)
            if key in expected and a in expected[key]:
                detail["correct"] = equal(a, value, wanted)
                detail["was_clean"] = equal(a, entry["before"].get(a), wanted)
                if not detail["correct"]:
                    false_corrections.append(detail)
            changed.append(detail)
    restored = {}
    inverse_entries = []
    if undo:
        for entry in reversed(applied_entries):
            inverse = call(
                "POST",
                f"/registry/{entry['source']}/audit/{entry['audit_ref']}/undo",
                {"reason": "Exact synthetic rehearsal restoration", "actor": "synthetic-rehearsal"},
            )
            inverse_entries.append({"source": entry["source"], **inverse})
        restored_snapshots = snapshots()
        restored = {s: restored_snapshots[s]["digest"] == before[s]["digest"] for s in SOURCES}
        if not all(restored.values()):
            raise RuntimeError("Undo did not exactly restore every owning projection")
    detected_tp = len(noisy & first_detected)
    detected_fp = len((known - noisy) & first_detected)
    result = {
        "task": task,
        "configuration": {
            "knowledge_version": knowledge["current"]["version"],
            "knowledge_digest": knowledge["current"]["digest"],
            "dictionary_version": knowledge["menu"]["dictionary_version"],
            "dictionary_digest": knowledge["menu"]["dictionary_digest"],
            "active_trees": knowledge["current"]["trees"],
            "plate_policy": PLATE_VERSION,
            "image_page_limit": 8,
        },
        "scope": "Full synthetic Part A plus Part B; all three owning registries",
        "labels": (
            "Read only by this offline tool. Product requests receive no labels or expected values."
        ),
        "before": {
            "detected_anomalies": history[0]["first_image_page_counts"]["anomaly_count"],
            "truth_noisy_fields": len(noisy),
            "scored_fields": len(known),
        },
        "after": {
            "detected_anomalies": history[-1]["first_image_page_counts"]["anomaly_count"],
            "truth_residual_fields": len(residuals),
            "undetected_residuals": sum(r["status"] == "undetected" for r in residuals),
            "noise_flags": history[-1]["first_image_page_counts"]["noise_count"],
            "missing": history[-1]["first_image_page_counts"]["missing_count"],
            "unverified": history[-1]["first_image_page_counts"]["unverified_count"],
            "remaining_reasons": history[-1]["first_image_page_counts"]["remaining_reasons"],
        },
        "detection": {
            "true_positives": detected_tp,
            "false_positives": detected_fp,
            "precision": detected_tp / (detected_tp + detected_fp)
            if detected_tp + detected_fp
            else None,
            "recall": detected_tp / len(noisy) if noisy else None,
        },
        "noise_detection": {
            "true_positives": len(noisy & first_noise_detected),
            "false_positives": len((known - noisy) & first_noise_detected),
            "note": (
                "Excludes missing and unverified; "
                "legacy detection above includes every review item."
            ),
        },
        "repair": {
            "source_transactions": len(applied_entries),
            "changed_fields": len(changed),
            "correct_repairs": sum(c.get("correct", False) for c in changed),
            "false_corrections": len(false_corrections),
            "clean_false_corrections": sum(c.get("was_clean", False) for c in false_corrections),
            "abstentions_truth_fields": sum(r["status"] != "undetected" for r in residuals),
            "missed_detection_fields": sum(r["status"] == "undetected" for r in residuals),
            "remaining_truth_fields": len(residuals),
            "outcomes": dict(Counter(o["status"] for o in all_outcomes)),
            "outcome_reasons": dict(
                Counter(o.get("message", "") for o in all_outcomes if o["status"] != "applied")
            ),
            "by_source": {
                s: {
                    "transactions": sum(e["source"] == s for e in applied_entries),
                    "changed_fields": sum(c["source"] == s for c in changed),
                    "residual_fields": sum(r["source"] == s for r in residuals),
                }
                for s in SOURCES
            },
        },
        "cycles": history,
        "changes": changed,
        "false_correction_details": false_corrections,
        "residuals": residuals,
        "remaining_flags": [
            {
                "source": key[0],
                "relation": key[1],
                "key": json.loads(key[2]),
                "attribute": attribute,
                "status": status,
                "recorded": current.get((key, attribute)),
                **final_details.get((key, attribute), {}),
            }
            for (key, attribute), status in sorted(final_status.items())
        ],
        "native_undo_exact": restored,
        "inverse_audits": [
            {"source": e["source"], "audit_ref": e["audit_ref"], "inverse_of": e["inverse_of"]}
            for e in inverse_entries
        ],
        "limitations": [
            "Synthetic evidence only; no real-world accuracy claim.",
            "Plausible wrong canonical values can evade detection; "
            "residuals include them explicitly.",
            "Part A descriptors use native generator values; Part B uses its labelled manifest.",
            "Source snapshots are current per source, without a global simultaneous snapshot.",
        ],
    }

    return complete_sweep_reasons(result)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", default="SETU-0070")
    parser.add_argument("--base", default="http://127.0.0.1:7100")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--undo", action="store_true")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.undo and not args.apply:
        parser.error("--undo requires --apply")
    result = run(args.base, args.apply, args.undo, args.rounds, args.task)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(
        json.dumps(
            {k: result[k] for k in ("before", "after", "detection", "repair", "native_undo_exact")},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
