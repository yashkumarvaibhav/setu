**Rubric item 1 — define the scope of work.**

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

CSE656 Information Integration and Applications, Project 1 Part A — identification of
uninsured vehicles. Groups of four (`C§12`). Part A is 15 marks, due **T: 2026-09-16**,
with TA evaluation at T+2 days. On evaluation day 4–5 groups are picked at random to
demo in class; absent or not ready is −5 marks.

## The question

A vehicle passes a highway camera. Within seconds the system must answer, defensibly:

> Is this vehicle insured right now? If not, is it expired, never insured, or do we
> simply not know? When was it registered, and to whom? Has it been reported stolen
> or already scrapped? Should this become an enforcement case?

No single database can answer that. The registration authority does not hold policies.
The insurance consortium does not hold chassis numbers. The camera network holds
neither, and records a *string of characters*, not a vehicle. The crime registry knows
about a theft the other four have never heard of.

## One-sentence scope

*Given a number plate, Setu produces a single integrated Vehicle 360 view assembled at
query time from five autonomous, heterogeneous registries; classifies the vehicle's
insurance standing with an evidence trail; and files an enforcement case with the
Ministry when — and only when — the evidence justifies it.*

Setu answers by **querying all five at the moment the question is asked**. It returns
not just an answer but the evidence for it, the sources that contributed, the sources
that failed, and — when the evidence does not support a verdict — an explicit refusal
to guess (`INSUFFICIENT_EVIDENCE`). That refusal is a verdict, not an error.

Five isolated stores across **four** technologies — PostgreSQL, MariaDB, SQLite twice,
and a filesystem JSON store. The isolation is what the assignment asks for; claiming a
fifth engine would be padding. The mediator holds no database credentials.

The architecture diagram is [`figures/architecture.md`](figures/architecture.md). The
five source ER diagrams are in [`diagrams/`](diagrams/), and there is deliberately no
combined one. The mediated schema is [`figures/global-schema.md`](figures/global-schema.md).

## What Setu is not

These are choices, not gaps.

- **Not a data warehouse.** No source is copied wholesale. The one bounded exception is
  a counts-only dashboard view (`uninsured_sighting_daily`) that holds no plate, owner
  or policy.
- **Not an OCR system.** Plate reading is an *input* with a supplied confidence, not a
  component Setu builds.
- **Not a prediction system.** Part A is deterministic end to end. Matcher weights are
  hand-set and published.
- **Not a real government integration.** Every row is synthetic. Plates come from the
  reserved test block `ZZ`, which is not a MoRTH-issued state code.

## Non-goals for Part A, declared so Part B has somewhere to go

- **No LLM, no embeddings, no learned weights** inside the product. Part A is the
  deterministic baseline later parts measure against.
- **No probabilistic mappings.** A correspondence is accepted or not.
- **No truth discovery over source reliability.** Fusion precedence is declared, not
  learned.
- **No OCR.**
- **No roles and no signup.** One runtime-configured operator account gates the GUI (`D-040`,
  `D-041`). There is no bundled password, self-registration or second identity.
- **No unstructured content.** Documents and natural-language queries are later parts.
- **No horizontal scale.** Five sources, hundreds of vehicles, one mediator process.

## Why these choices (`C§1.3`)

The course insists there is no universal ordering of accuracy, completeness, trust,
cost and decision value — the application must choose. Setu's ranking, in order:

1. **Trust** — the output can revoke a citizen's right to drive. An unexplainable
   correct answer is worth less here than an explainable one.
2. **Accuracy** — a false "uninsured" is a wrongful penalty; a false "insured" lets an
   uninsured vehicle drive on.
3. **Decision value** — the system exists to change an enforcement outcome, not to
   produce a view.
4. **Completeness** — a partial answer clearly labelled partial is acceptable.
5. **Cost** — real, but the cheapest of the five to sacrifice.

**Trust over accuracy is the load-bearing choice.** It is why every value carries its
source, why fusion never silently picks a winner, and why `INSUFFICIENT_EVIDENCE` is a
first-class verdict rather than an HTTP 500.

The report for the other seven rubric items is in [`README.md`](README.md).
