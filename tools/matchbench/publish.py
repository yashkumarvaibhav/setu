"""Publish the GUI summary (docs/part-b/match-evidence.json) and reproduce the benchmark.

The summary is derived only from the committed raw results, so a test can regenerate it
and compare. It holds aggregate numbers and a few corpus plate strings, never entity
IDs, split membership or labels.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from matchbench import methods, run
from record_match.measures import q_grams
from record_match.rank import comparison

RAW = "benchmarks/part-b/match-v1"
REPRODUCE = "uv run python tools/match_benchmark.py reproduce --out var/match-repro"
TIMING_KEYS = {
    "latency",
    "elapsed_s",
    "elapsed_ms",
    "p50_ms",
    "p95_ms",
    "max_ms",
    "index_build_ms",
    "frozen_at",
    "ran_at",
    "environment",
    "indexed",
    "exhaustive",
    "validation_sha256",
    "freeze_sha256",
}


def _load(directory: Path, name: str) -> dict[str, Any]:
    return dict(json.loads((directory / name).read_text()))


def _ci(block: Mapping[str, Any], stat: str) -> list[float]:
    ci = block["ci"][stat]
    return [round(ci["low"], 4), round(ci["high"], 4)]


def _r(x: float | None, n: int = 4) -> float | None:
    return None if x is None else round(x, n)


def headline_row(row: Mapping[str, Any], chosen: str) -> dict[str, Any]:
    f, r = row["forward"], row["reverse"]
    v = row["vs_chosen"]
    return {
        "method": row["method"],
        "label": row["label"],
        "group": row["group"],
        "policy": row["policy"],
        "threshold": row["threshold"],
        "chosen": row["method"] == chosen,
        "forward_queries": f["queries"],
        "reverse_queries": r["queries"],
        "clusters": f["clusters"],
        "top1": _r(f["top1"]),
        "top1_ci": _ci(f, "top1"),
        "recall_at": {k: _r(x) for k, x in f["recall_at"].items()},
        "forward_precision": _r(f["precision"]),
        "forward_recall": _r(f["recall"]),
        "forward_f1": _r(f["f1"]),
        "forward_f1_ci": _ci(f, "f1"),
        "reverse_precision": _r(r["precision"]),
        "reverse_recall": _r(r["recall"]),
        "reverse_f1": _r(r["f1"]),
        "reverse_f1_ci": _ci(r, "f1"),
        "primary": _r(row["primary"]["value"]),
        "primary_ci": [_r(row["primary"]["low"]), _r(row["primary"]["high"])],
        "no_match_fp_rate": _r(f["no_match_false_positive_rate"]),
        "ambiguity_rate": _r(f["ambiguity_rate"]),
        "vs_chosen": None
        if v is None
        else {
            "difference": _r(v["value"]),
            "ci": [_r(v["low"]), _r(v["high"])],
            "separable": v["separable"],
        },
        "blocking": {
            "index": row["blocking"]["forward"]["index"],
            "reduction": _r(row["blocking"]["forward"]["reduction"]),
            "completeness": _r(row["blocking"]["forward"]["completeness"]),
            "blocking_loss": row["blocking"]["forward"]["blocking_loss"]
            + row["blocking"]["reverse"]["blocking_loss"],
        },
        "latency_ms": {
            "p50": _r(row["latency"]["p50_ms"], 2),
            "p95": _r(row["latency"]["p95_ms"], 2),
            "n": row["latency"]["n"],
        },
    }


def _example(validation: Mapping[str, Any], key: str) -> dict[str, Any] | None:
    held = validation["examples"].get(key) or {}
    forward = held.get("forward") or []
    return dict(forward[0]) if forward else None


def _fmt(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.3f}"


def failure_notes(validation: Mapping[str, Any], frozen: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Plain-English failure of every losing method, each tied to a validation example."""
    ex = validation["examples"]
    jw = ex["jaro_winkler_position"]
    sx = ex["plate_soundex_collisions"]
    notes = []
    for method in methods.METHODS:
        if method.id == frozen["method"]:
            continue
        policy = frozen["per_method_policy"][method.id]
        key = f"{method.id}:{policy}"
        e = _example(validation, key)
        if e is None:
            continue
        t = frozen["per_method_thresholds"][key]
        truth = e["truth"][0] if e["truth"] else "no vehicle"
        value = e["method_truth_similarity"]
        q, v = comparison(e["query"]), comparison(truth)
        if value is None:
            mine = "never compared (length + state-code block)"
        elif policy == "distance":
            mine = f"distance {(1 - value) * max(len(q), len(v)):.1f}, allowed ≤ {t}"
        elif policy == "count":
            mine = f"{round(value * len(q_grams(q)))} shared bigrams, needs ≥ {t:g}"
        else:
            mine = f"{value:.3f}, needs ≥ {t}"
        base = (
            f"{e['query']} → {truth}: {mine}. The chosen method scores "
            f"{_fmt(e['chosen_truth_similarity'])} (≥ {frozen['threshold']}, kept)."
        )
        if method.id == "exact_part_a":
            why = (
                "Exact canonical equality only finds noise-free spellings: one OCR confusion, "
                "inserted character or damaged state code is a miss."
            )
        elif method.id == "weighted_part_a":
            why = (
                "Part A's resolver compares only plates with the same length and the same two "
                "leading characters, so a damaged state code (2Z…, XZ…) or any insertion is "
                "never compared at all; its weighted distance never gets the chance."
            )
        elif method.id == "levenshtein":
            why = (
                "Plain edit distance charges a full edit for O/0 or B/8, the commonest OCR "
                "confusions, so a threshold strict enough for the dense ZZ0AAA block also "
                "drops reads with two such confusions."
            )
        elif method.id == "weighted_levenshtein":
            flood = (ex.get(key) or {}).get("at_published_threshold") or {}
            why = (
                "Weighted edit distance models O/0 and B/8 directly (0.3 each), which is why it "
                "is 40% of the chosen score. Alone, a distance cannot tell an adjacent swap "
                "(2 edits) from two substitutions (2 edits): at the provisional ≤ 2, the reverse "
                f"query {flood.get('query', '?')} returns "
                f"{flood.get('method_false_positives', '?')} wrong records "
                f"({flood.get('chosen_false_positives', '?')} for the chosen method), so "
                f"validation pushes it to ≤ {t}, which misses every transposition and "
                "combined-damage read."
            )
        elif method.id == "jaro_winkler":
            why = (
                "Jaro-Winkler adds a bonus for a shared prefix of up to four characters. Every "
                "plate here starts ZZ and the dense block shares ZZ0AAA, so wrong vehicles are "
                f"inflated and validation needs ≥ {t}. The same Jaro "
                f"{jw['front']['jaro']:.4f} becomes {jw['front']['jaro_winkler']:.4f} when "
                f"OCR damages the state code ({jw['front']['query']}, no bonus) but "
                f"{jw['back']['jaro_winkler']:.4f} when the error is late "
                f"({jw['back']['query']}, prefix {jw['back']['prefix']})."
            )
        elif method.id == "jaro":
            why = (
                "Jaro tolerates swaps but scores O/0 as an ordinary mismatch and has no notion "
                "of plate structure; the threshold that rejects dense-block neighbours drops "
                "two-confusion reads."
            )
        elif method.id in ("jaccard_q2", "jaccard_q3", "dice_q2", "dice_q3", "overlap_q2"):
            q = 3 if method.id.endswith("q3") else 2
            why = (
                f"Set measures treat a plate as a set of padded {q}-grams. One substituted "
                f"character destroys {q} of them, so an O/0 confusion costs as much as any "
                "other substitution, and the grams carry no order."
            )
        elif method.id == "tfidf_cosine":
            why = (
                "TF-IDF up-weights rare bigrams. In a corpus where most plates share ZZ0A, the "
                "rare bigrams are often exactly the OCR-damaged ones, so the damage dominates "
                "and a common-prefix neighbour can outscore the true vehicle."
            )
            base += (
                f" The best wrong vehicle, {e['method_best_wrong']}, scores "
                f"{_fmt(e['method_best_wrong_similarity'])}."
            )
        elif method.id == "ratcliff_obershelp":
            why = (
                "Ratcliff-Obershelp rewards long common blocks; an O/0 confusion splits a "
                "block like any other mismatch, so two confusions fall under the threshold "
                "that keeps dense-block neighbours out."
            )
        elif method.id == "plate_soundex":
            why = (
                "Plate Soundex keeps every digit literally and codes each letter run. Here it "
                f"caused no false match ({sx['registered_plates']} registered plates, "
                f"{sx['distinct_codes']} distinct codes), so the 'discards what makes a plate "
                "unique' failure is not what this corpus shows "
                f"(it merges only {sx['letter_series']} letter series into "
                f"{sx['letter_series_codes']} codes). It fails the other way: one O/0 or B/8 "
                "confusion changes the letter/digit runs and so the whole code."
            )
        elif method.id == "combo_wlev_jw":
            why = (
                "Half Jaro-Winkler inherits its prefix inflation: validation needs ≥ "
                f"{t} to keep dense-block neighbours out, which drops OCR reads."
            )
        elif method.id == "combo_wlev_jaccard":
            why = (
                "Half Jaccard: one substitution removes two bigrams from a ten-character plate, "
                "so swaps and insertions fall under the threshold."
            )
        elif method.id == "combo_wlev_ratcliff":
            why = (
                "Half Ratcliff: a damaged prefix plus an insertion splits the plate into short "
                f"blocks, and the ≥ {t} needed to keep dense-block neighbours out drops it."
            )
        else:
            why = method.note
        notes.append(
            {
                "method": method.id,
                "label": method.label,
                "policy": policy,
                "threshold": t,
                "why": why,
                "evidence": base,
                "example": {
                    "query": e["query"],
                    "truth": truth,
                    "cohort": e["cohort"],
                    "kind": e["kind"],
                    "method_similarity": e["method_truth_similarity"],
                    "chosen_similarity": e["chosen_truth_similarity"],
                },
            }
        )
    return notes


def build(directory: Path) -> dict[str, Any]:
    validation = _load(directory, "validation.json")
    frozen = _load(directory, "selection.json")
    test = _load(directory, "test.json")
    dense = _load(directory, "dense.json")
    chosen = frozen["method"]
    rows = [headline_row(r, chosen) for r in test["headline"]]
    rows.sort(key=lambda r: (-(r["primary"] or 0), r["label"]))
    chosen_row = next(r for r in rows if r["chosen"])
    validation_row = validation["rows"][f"{chosen}:{frozen['policy']}"]
    sep = test["separation"]
    tied = sep["not_separable_from"]
    above = [t for t in tied if t["difference"] < 0]
    labels = {m.id: m.label for m in methods.METHODS}

    def label(key: str) -> str:
        return labels[key.split(":")[0]] + (
            f" ({key.split(':')[1]})"
            if key.split(":")[0] in ("levenshtein", "weighted_levenshtein")
            else ""
        )

    a = test["ablations"]
    context = a["plate_only_vs_context"]
    blocking = a["blocking_vs_exhaustive"]
    ocr = a["ocr"]
    vchosen = validation["selection"]
    why_short = [
        (
            f"On the {validation['counts']['entities']}-vehicle validation split, "
            f"{frozen['label']} at similarity ≥ {frozen['threshold']} tied for the best "
            f"combined pair F1 ({validation_row['primary']['value']:.3f}) with "
            f"{len(vchosen['tied']) - 1} other measures and won the predeclared tie-break on "
            f"forward top-1 ({validation_row['forward']['top1']:.3f})."
        ),
        (
            "Its weighted-edit part prices O/0 and B/8 confusions at 0.3, while the "
            "Jaro-Winkler and Dice parts forgive the swaps and insertions that cost two full "
            "edits, so it keeps both kinds of noisy read without admitting the dense block's "
            "two-edit neighbours."
        ),
    ]
    test_statement = (
        f"On the held-out {test['counts']['entities']} vehicles it scored "
        f"{chosen_row['primary']:.3f} [{chosen_row['primary_ci'][0]:.2f}, "
        f"{chosen_row['primary_ci'][1]:.2f}]. It is separably better than "
        + ", ".join(label(x["method"]) for x in sep["chosen_separably_better_than"])
        + f". The test cannot separate it from {len(tied)} others"
        + (
            f"; {len(above)} of them ("
            + ", ".join(label(x["method"]) for x in above)
            + f") scored slightly higher ({-above[0]['difference']:+.3f} primary)"
            if above
            else ""
        )
        + ". The frozen choice stands: switching after seeing the test would be selecting on it."
    )
    nf = test["slices"]["noise_family"]["forward"]
    misses = sorted(k for k, v in nf.items() if v["recall"] < 1 and k not in ("no_match", "orphan"))
    return {
        "task": "SETU-0068",
        "raw": {
            "validation": f"{RAW}/validation.json",
            "selection": f"{RAW}/selection.json",
            "test": f"{RAW}/test.json",
            "dense": f"{RAW}/dense.json",
            "ocr": [f"{RAW}/ocr-validation.json", f"{RAW}/ocr-test.json"],
        },
        "reproduce": REPRODUCE,
        "counts": {
            "validation_entities": validation["counts"]["entities"],
            "test_entities": test["counts"]["entities"],
            "test_forward_queries": test["counts"]["forward_queries"],
            "test_reverse_queries": test["counts"]["reverse_queries"],
            "test_no_match_queries": test["counts"]["no_match_queries"],
            "test_clusters": test["counts"]["clusters"],
            "test_universe_records": test["counts"]["universe_records"],
        },
        "chosen": {
            "method": chosen,
            "label": frozen["label"],
            "policy": frozen["policy"],
            "threshold": frozen["threshold"],
            "live_config": frozen["live_config"],
            "deciding": frozen["deciding"],
            "validation_tied": [label(k) for k in vchosen["tied"]],
            "why": why_short,
            "test": test_statement,
            "test_misses": {
                k: {"recall": _r(nf[k]["recall"]), "queries": nf[k]["queries"]} for k in misses
            },
        },
        "plan": {
            "primary": validation["plan"]["primary"],
            "threshold_rule": validation["plan"]["threshold_rule"],
            "tie_margin": validation["plan"]["tie_margin"],
            "tie_break": validation["plan"]["tie_break"],
            "plan_sha256": validation["plan_sha256"],
        },
        "headline": rows,
        "separation": {
            "statistic": sep["statistic"],
            "better_than": [label(x["method"]) for x in sep["chosen_separably_better_than"]],
            "not_separable_from": [label(x["method"]) for x in tied],
            "worse_than": [label(x["method"]) for x in sep["separably_worse_than"]],
        },
        "failures": failure_notes(validation, frozen),
        "slices": {
            "noise_family": {
                k: {
                    "queries": v["queries"],
                    "top1": _r(v["top1"]),
                    "recall": _r(v["recall"]),
                    "precision": _r(v["precision"]),
                }
                for k, v in nf.items()
            },
            "source": {
                k: {"queries": v["queries"], "top1": _r(v["top1"]), "f1": _r(v["f1"])}
                for k, v in test["slices"]["source"]["forward"].items()
            },
            "context": {
                k: {
                    "queries": v["queries"],
                    "top1": _r(v["top1"]),
                    "plate_only_top1": _r(v.get("plate_only_top1")),
                }
                for k, v in test["slices"]["context"]["forward"].items()
            },
        },
        "ablations": {
            "context": {
                "note": context["note"],
                "top1_changed_queries": context["chosen_top1_changed_queries"],
                "top1_difference": _r(context["chosen_top1_difference"]["difference"]),
                "top1_difference_ci": [
                    _r(context["chosen_top1_difference"]["low"]),
                    _r(context["chosen_top1_difference"]["high"]),
                ],
            },
            "blocking": {
                "chosen_live_index": blocking["live_index"],
                "queries": blocking["queries"],
                "identical_results": blocking["identical_results"],
                "indexed_ms": {
                    "p50": _r(blocking["indexed"]["p50_ms"], 1),
                    "p95": _r(blocking["indexed"]["p95_ms"], 1),
                },
                "exhaustive_ms": {
                    "p50": _r(blocking["exhaustive"]["p50_ms"], 1),
                    "p95": _r(blocking["exhaustive"]["p95_ms"], 1),
                },
                "chosen_offline_bound": chosen_row["blocking"],
                "weighted_index": next(
                    r["blocking"]
                    for r in test["rows"]
                    if (r["method"], r["policy"]) == ("weighted_levenshtein", "distance")
                )["forward"],
                "part_a_block": next(
                    r["blocking"] for r in test["rows"] if r["method"] == "weighted_part_a"
                )["forward"],
            },
            "ocr": {
                "engine": ocr["engine"],
                "reads": ocr["reads"],
                "selection": ocr["selection"],
                "arms": {
                    k: {
                        "queries": v["queries"],
                        "top1": _r(v["top1"]),
                        "top1_ci": _ci(v, "top1"),
                        "recall": _r(v["recall"]),
                        "f1": _r(v["f1"]),
                    }
                    for k, v in ocr["arms"].items()
                },
                "by_level": ocr["ocr_text_by_level"],
                "methods": {
                    k: {arm: _r(x["top1"]) for arm, x in v.items()}
                    for k, v in ocr["methods"].items()
                },
            },
        },
        "dense": {
            "query": dense["query"],
            "corpus": dense["corpus"],
            "rounds": dense["rounds"],
            "measured": dense["measured"],
            **{
                name: {
                    "plate": cfg["plate"],
                    "vehicles": cfg["vehicles"],
                    "unresolved": cfg["unresolved"],
                    "evidence_links": cfg["evidence_links"],
                    "p50_ms": _r(cfg["p50_ms"], 0),
                    "p95_ms": _r(cfg["p95_ms"], 0),
                    "top_vehicles": cfg["top_vehicles"],
                }
                for name, cfg in dense["configs"].items()
            },
        },
        "caveats": [
            "Synthetic corpus: a reproducible measurement, not a real-world accuracy estimate.",
            f"The test split is small ({test['counts']['entities']} vehicles, "
            f"{test['counts']['clusters']} bootstrap clusters); differences under about 0.04 "
            "primary are not resolvable.",
            "Each labelled record carries at most one OCR confusion. Reads with several "
            "(ZZOAAAOOO1 has four) fall below 0.8 under the chosen combination although "
            "weighted distance alone keeps them (1.2); the real-OCR arm covers part of this.",
            "Context weights are the hand-set SETU-0067 values; in this corpus plate evidence "
            "already ranks the true vehicle first, so context changed no top-1.",
        ],
    }


def publish(directory: Path, target: Path) -> Path:
    target.write_text(json.dumps(build(directory), indent=2, sort_keys=True) + "\n")
    return target


def _strip(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in value.items() if k not in TIMING_KEYS}
    if isinstance(value, list):
        return [_strip(v) for v in value]
    return value


def reproduce(out: Path, *, ocr: bool = True, rerun_ocr: bool = False) -> dict[str, Any]:
    """Re-run every phase into a fresh directory and diff the deterministic content."""
    if out.exists() and any(out.iterdir()):
        raise run.FreezeError("reproduce needs a new, empty output directory")
    out.mkdir(parents=True, exist_ok=True)
    committed = run.RESULTS
    if not rerun_ocr:
        for name in ("ocr-validation.json", "ocr-test.json"):
            shutil.copy(committed / name, out / name)
    run.validate(out, ocr=ocr)
    run.test(out, ocr=ocr)
    run.dense(out, rounds=1)
    report: dict[str, Any] = {
        "out": str(out),
        "ocr": "re-ran Tesseract" if rerun_ocr else "reused committed raw OCR hypotheses",
    }
    for name in ("validation.json", "selection.json", "test.json", "dense.json"):
        a = _strip(_load(committed, name))
        b = _strip(_load(out, name))
        if name == "dense.json":
            a.pop("rounds", None)
            b.pop("rounds", None)
        if name == "validation.json":
            # The import scan's module count describes the code tree, not a result; the
            # scan itself re-ran above and must pass for validate() to finish at all.
            for side in (a, b):
                for check in side["integrity"]["checks"]:
                    if check["name"] == "label_isolation_imports":
                        check["detail"] = "re-verified"
        report[name] = "identical (timings excluded)" if a == b else "DIFFERENT"
    if rerun_ocr:
        for name in ("ocr-validation.json", "ocr-test.json"):
            a, b = _load(committed, name)["reads"], _load(out, name)["reads"]
            same = all(a[k]["hypotheses"] == b.get(k, {}).get("hypotheses") for k in a)
            report[name] = "identical hypotheses" if same else "DIFFERENT hypotheses"
    report["match"] = all(v != "DIFFERENT" and "DIFFERENT" not in str(v) for v in report.values())
    return report
