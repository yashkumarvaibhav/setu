# Offline labelled corpus

`v1/` freezes seed 65660, 98 vehicles, entity-disjoint validation/test membership,
field truth and input/generator hashes. These labels never ship in the runtime
image and request code never reads them. See `docs/part-b/data.md` for reproduction,
fixture inspection, cohorts, smoke data and deliberate source-local installation.

Use validation to choose among the later predeclared hand-set configurations.
Freeze the selected configuration before opening the held-out test in SETU-0068.
The manifest is ground truth for synthetic cases, not a real-world accuracy claim.

`match-v1/` holds the SETU-0068 matching benchmark: `validation.json` (sweep, rows,
examples), the frozen `selection.json`, the single held-out `test.json`, `dense.json` and the
raw OCR hypotheses. `tools/match_benchmark.py` writes them; `docs/part-b/benchmark.md`
explains them. The test split has been opened once; do not re-select on it.
