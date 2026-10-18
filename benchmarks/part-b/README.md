# Offline labelled corpus

`v1/` freezes seed 65660, 98 vehicles, entity-disjoint validation/test membership,
field truth and input/generator hashes. These labels never ship in the runtime
image and request code never reads them. See `docs/part-b/data.md` for reproduction,
fixture inspection, cohorts, smoke data and deliberate source-local installation.

Use validation to choose among the later predeclared hand-set configurations.
Freeze the selected configuration before opening the held-out test in SETU-0068.
The manifest is ground truth for synthetic cases, not a real-world accuracy claim.
