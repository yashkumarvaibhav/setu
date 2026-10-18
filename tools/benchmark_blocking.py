#!/usr/bin/env python3
"""Read-only typed search benchmark: fresh wrapper HTTP snapshots on every sample.

Run original and indexed modes sequentially while other load is quiet. Does not
seed/edit, save snapshots, read offline truth, or measure browser/render/response
serialization. Labels, traces and semantic hashes are the only retained output.
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import httpx  # noqa: E402

from common.records import content_hash  # noqa: E402
from common.vocabulary import WireFormat  # noqa: E402
from mediator import record_search  # noqa: E402
from mediator.catalog import SourceCatalog, SourceRegistration  # noqa: E402

QUERIES = ("ZZ0AAA0001", "ZZ0ABA0060", "ZZ0AAA0499", "ZZOAAAOOO1", "Z0AAA0001", "FARAWAY987654321")


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank empirical percentile; four per-query samples are descriptive."""
    return sorted(values)[max(0, math.ceil(p * len(values)) - 1)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("original", "indexed"), default="indexed")
    parser.add_argument("--baseline-ref", default="f7d0f32")
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compare", type=Path)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    if args.mode == "original":
        code = subprocess.run(
            ["git", "show", args.baseline_ref + ":src/record_match/rank.py"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        original = ModuleType("original_setu_rank")
        exec(compile(code, "<git-original-rank>", "exec"), original.__dict__)

        def original_adapter(*positional: Any, **keywords: Any) -> Any:
            keywords.pop("trace", None)
            return original.rank_vehicles(*positional, **keywords)

        record_search.rank_vehicles = original_adapter
    catalog = SourceCatalog(
        tuple(
            SourceRegistration(
                source,
                f"http://127.0.0.1:{port}",
                WireFormat.JSON,
                budget_ms=10000,
            )
            for source, port in (("rto", 7103), ("anpr", 7101))
        ),
        client=httpx.Client(),
    )
    prior: dict[str, dict[str, Any]] = {}
    if args.compare:
        prior = {r["query"]: r for r in json.loads(args.compare.read_text())["samples"]}
    rows = []
    for repeat in range(args.rounds):
        for query in QUERIES:
            gc.collect()
            start = time.perf_counter()
            result = record_search.match_vehicles(ROOT, query, catalog=catalog)
            elapsed = (time.perf_counter() - start) * 1000
            # Same semantic payload as the pre-change run: all locators, native values,
            # scores and context; only ephemeral retrieval metadata excluded.
            semantic = [
                (
                    c.plate.record.model_dump(),
                    c.distance,
                    [
                        (
                            e.plate.record.model_dump(),
                            e.distance,
                            [r.model_dump() for r in e.context],
                        )
                        for e in c.anpr
                    ],
                )
                for c in result.candidates
            ]
            signature = content_hash(semantic)
            sources = [
                {
                    "source": s.source_id,
                    "latency_ms": s.latency_ms,
                    "digest": s.snapshot.digest if s.snapshot else None,
                    "rows": s.snapshot.rows_returned if s.snapshot else 0,
                    "relations": {
                        rel: sum(r.relation == rel for r in s.snapshot.records)
                        for rel in sorted({r.relation for r in s.snapshot.records})
                    }
                    if s.snapshot
                    else {},
                }
                for s in result.sources
            ]
            row = {
                "repeat": repeat,
                "query": query,
                "elapsed_ms": elapsed,
                "complete": result.complete,
                "vehicles": len(result.candidates),
                "evidence": sum(len(c.anpr) for c in result.candidates),
                "signature": signature,
                "sources": sources,
                "retrieval": [t.model_dump(mode="json") for t in result.retrieval],
            }
            if prior:
                before = prior[query]
                assert signature == before["signature"], ("result mismatch", query)
                assert [s["digest"] for s in sources] == [s["digest"] for s in before["sources"]], (
                    "source changed during benchmark",
                    query,
                )
                assert result.complete == before["complete"]
                row["equal_to_original"] = True
            rows.append(row)
            data = {
                "mode": args.mode,
                "baseline_ref": args.baseline_ref,
                "measured": "typed orchestration + HTTP snapshots + parsing + indexes + ranking; "
                "excludes response serialization/browser rendering/signature computation",
                "percentile": "nearest rank",
                "samples": rows,
                "p50_ms": percentile([r["elapsed_ms"] for r in rows], 0.5),
                "p95_ms": percentile([r["elapsed_ms"] for r in rows], 0.95),
            }
            args.output.write_text(json.dumps(data, indent=2) + "\n")
            print(repeat, query, round(elapsed, 2), row["vehicles"], row["evidence"], flush=True)
            del result, semantic
    if catalog.client:
        catalog.client.close()


if __name__ == "__main__":
    main()
