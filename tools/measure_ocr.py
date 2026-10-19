#!/usr/bin/env python3
"""Validation only: same fixed vehicles and images as image-v1; no held-out test."""

import argparse
import hashlib
import json
import statistics
import tempfile
import time
from pathlib import Path

from calibrate_plate_images import ocr

from ocr.models import VERSION
from ocr.service import run_image
from ocr.variants import synthetic_scene
from sources.generator.part_b import _distance
from sources.generator.plate_images import LEVELS, render_plate


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    old = json.loads(Path("benchmarks/part-b/image-v1/host/raw.json").read_text())
    raw_path = args.output / "raw.json"
    rows = json.loads(raw_path.read_text()) if raw_path.exists() else []
    with tempfile.TemporaryDirectory(prefix="setu-validation-") as tmp:
        for sample in old[len(rows):]:
            data = render_plate(sample["truth"], sample["read_id"], level=sample["level"])
            assert hashlib.sha256(data).hexdigest() == sample["sha256"]
            path = Path(tmp) / "input.png"
            path.write_bytes(data)
            started = time.monotonic()
            raw = [ocr(path, mode) for mode in (6, 7, 11)]
            before_ms = (time.monotonic() - started) * 1000
            # PSM order then left-to-right windows, deduped; no truth-based ordering.
            before = list(
                dict.fromkeys(
                    s[i : i + 10]
                    for r in raw
                    for s in ["".join(c for c in r.upper() if c.isascii() and c.isalnum())]
                    for i in range(max(0, len(s) - 9))
                )
            )
            assert (sample["truth"] in before) == sample["full_exact"]
            result = run_image(data)
            result = result.model_copy(update={"preview_base64": ""})
            after = list(dict.fromkeys(h.text for h in result.hypotheses))
            truth = sample["truth"]
            rows.append(
                {
                    **sample,
                    "before": before,
                    "before_ms": before_ms,
                    "after": after,
                    "result": result.model_dump(mode="json"),
                    "before_top1": bool(before and before[0] == truth),
                    "before_top5": truth in before[:5],
                    "before_any": truth in before,
                    "after_top1": bool(after and after[0] == truth),
                    "after_top5": truth in after[:5],
                    "after_any": truth in after,
                    "after_character_accuracy": 1
                    - min((_distance(truth, s) for s in after), default=len(truth)) / len(truth),
                }
            )
            (args.output / "raw.json").write_text(json.dumps(rows, indent=2) + "\n")
            if len(rows) % 30 == 0:
                print(
                    sample["level"],
                    sum(r["after_top1"] for r in rows[-30:]),
                    sum(r["after_top5"] for r in rows[-30:]),
                    flush=True,
                )
    summary = {
        "version": VERSION,
        "split": "validation only; same 30 vehicles per level",
        "levels": {},
    }
    for level in LEVELS:
        group = [r for r in rows if r["level"] == level]
        times = sorted(r["result"]["elapsed_ms"] for r in group)
        summary["levels"][level] = {
            "n": len(group),
            **{
                k: sum(r[k] for r in group)
                for k in (
                    "before_top1",
                    "before_top5",
                    "before_any",
                    "after_top1",
                    "after_top5",
                    "after_any",
                )
            },
            "after_character_accuracy": statistics.mean(
                r["after_character_accuracy"] for r in group
            ),
            "before_p50_ms": statistics.median(r["before_ms"] for r in group),
            "after_p50_ms": statistics.median(times),
            "after_p95_ms": times[28],
            "max_ms": max(times),
            "budget_hits": sum(r["result"]["budget_hit"] for r in group),
            "no_region": sum(not r["result"]["regions"] for r in group),
        }
    extra = []
    for style in ("white", "yellow", "green", "rental", "two-line"):
        result = run_image(synthetic_scene("ZZ0ABA0060", style=style))
        result = result.model_copy(update={"preview_base64": ""})
        extra.append({"style": style, "result": result.model_dump(mode="json")})
    (args.output / "variants.json").write_text(json.dumps(extra, indent=2) + "\n")
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
