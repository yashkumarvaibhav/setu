# Setu — project documentation

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

CSE656 Information Integration and Applications · Project 1 · Part A (15 marks).
The Part A report has eight files, one per rubric item. The Part B technical
documentation is indexed separately below.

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

## Part B — matching and cleansing

- [Walkthrough and verification](part-b/rehearsal.md): image/text inputs, candidate evidence,
  source editing, reviewed cleansing, audit/Undo and failure states.
- [Matching contract](part-b/matching.md), [course measures](part-b/measures.md) and
  [lossless blocking](part-b/blocking.md).
- [Frozen benchmark and justification](part-b/benchmark.md): validation selection,
  held-out results, OCR/context ablations and reproduction commands.
- [Synthetic data](part-b/data.md), [plate images](part-b/images.md) and
  [local OCR](part-b/ocr.md).
- [Registry editing](part-b/editing.md), [direct source-owned edits](part-b/direct-edits.md),
  [cleansing/RDR](part-b/cleansing.md) and [measured cleansing coverage](part-b/cleansing-coverage.md).
- [Distributed integration and transport measurements](part-b/demo.md),
  [final local verification results](part-b/rehearsal-results.md) and
  [GUI verification](part-b/gui/QA.md).
- [Native distributed hosting](distributed-hosting.md) and [state transfer](part-b/state-transfer.md).
- [Demo-day setup](demo-day-setup.md): one command per laptop (Windows or Linux) to start a
  registry, print its join code and attach it to the console.

[The verification guide](09-verification.md) explains how to run the automated checks
and reproduce the principal product behaviors. The [README](../README.md) owns current
installation and populated-volume upgrade commands.

## Part C — context discovery and unstructured documents

- [`10-context.md`](10-context.md): five related tables per registry, `GET /context` (each database
  walks its own PK/FK graph), cross-database accumulation through bridge vehicles, the unstructured
  document repository and context-weighted retrieval, deployment on separate machines, and what is
  verified.

## Diagrams

| Diagram | Where | What it is |
|---|---|---|
| Process topology | [`figures/architecture.md`](figures/architecture.md) | Seven processes. No mediator-to-database arrow. |
| Global schema | [`figures/global-schema.md`](figures/global-schema.md) | Seven GAV views. No stored verdict column. |
| `anpr` ER | [`diagrams/anpr.md`](diagrams/anpr.md) | One source, introspected. |
| `insurance` ER | [`diagrams/insurance.md`](diagrams/insurance.md) | One source, introspected. |
| `rto` ER | [`diagrams/rto.md`](diagrams/rto.md) | One source, introspected. |
| `theft` ER | [`diagrams/theft.md`](diagrams/theft.md) | One source, introspected. |
| `morth` ER | [`diagrams/morth.md`](diagrams/morth.md) | Documents; key references declared, none enforced. |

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
