# Setu — Part A report

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

CSE656 Information Integration and Applications · Project 1 · Part A (15 marks).
Eight files, one per rubric item. A TA grading item 5 should open item 5's file
and stop.

| # | Rubric item | Marks | File |
|---|---|---|---|
| 1 | Define the scope of work | 1 | [`01-scope.md`](01-scope.md) |
| 2 | New / innovative aspects | 1 | [`02-innovation.md`](02-innovation.md) |
| 3 | Database schema design | 2 | [`03-schemas.md`](03-schemas.md) |
| 4 | Populating the data | 2 | [`04-data.md`](04-data.md) |
| 5 | Schema matching / mapping algorithm | 2 | [`05-matching-mapping.md`](05-matching-mapping.md) |
| 6 | SQL decomposition and federation | 2 | [`06-federation.md`](06-federation.md) |
| 7 | Communication between the data sources | 2 | [`07-communication.md`](07-communication.md) |
| 8 | Query-result integration + GUI | 3 | [`08-gui-demo.md`](08-gui-demo.md) |

Not a rubric item, but written for us rather than the TA:
[`09-verification.md`](09-verification.md) is how to check the contributor changes made on
2026-09-16 after a stress test of Part A, and what to say about each one. It also
carries the five-minute pre-demo checklist.

## Diagrams

| Diagram | Where | What it is |
|---|---|---|
| Process topology | [`figures/architecture.md`](figures/architecture.md) | Seven processes. No mediator-to-database arrow. |
| Global schema | [`figures/global-schema.md`](figures/global-schema.md) | Seven GAV views. No stored verdict column. |
| `anpr` ER | [`diagrams/anpr.md`](diagrams/anpr.md) | One source, introspected. |
| `insurance` ER | [`diagrams/insurance.md`](diagrams/insurance.md) | One source, introspected. |
| `rto` ER | [`diagrams/rto.md`](diagrams/rto.md) | One source, introspected. |
| `theft` ER | [`diagrams/theft.md`](diagrams/theft.md) | One source, introspected. |
| `morth` ER | [`diagrams/morth.md`](diagrams/morth.md) | Nested documents, no relationship lines. |

There is deliberately **no combined ER** of the five sources. Referential integrity
holds inside a source and is violated across them. Drawing one big diagram is the
misconception the assignment is testing.

## How to run what the reports describe

Follow [`../README.md`](../README.md). The commands the reports quote were run against
the live wrappers on this box:

```
bin/setu status
uv run python -m src.match.report
uv run python -m src.mediator.explain --vrn ZZ0AAA0001 --trace
```

Open <http://127.0.0.1:7200> for the GUI. Screenshots in both themes live under
[`screenshots/`](screenshots/).

All plates are synthetic (`ZZ…`). `ZZ` is not a MoRTH-issued state code.
