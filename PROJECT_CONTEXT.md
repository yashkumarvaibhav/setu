# Project Context — Identification of Uninsured Vehicles

**Course:** Information Integration and Applications (IIA) · M.Tech, IIIT Delhi
**Project:** Project 1 of the course · built with "vibe coding"

---

## How to use this file

This file is the **project brief and rulebook** — it describes *what the project must be, why it exists, and the rules it is graded on*. It is not a description of the current code. Read it alongside the actual codebase so you understand the intent behind the implementation, and keep the grading philosophy (Section 7) in mind for every suggestion. The student's real implementation details (tech stack, exact schemas, progress) live in Section 9 — treat that as the source of truth for *how* it is currently built.

---

## 1. One-line goal

Turn several separate, mismatched vehicle databases into **one trustworthy, unified view of any vehicle**, so the system can decide whether that vehicle is legally on the road (i.e. insured) — and flag it if it is not.

The course's own phrasing: *"From heterogeneous data to intelligent, trustworthy and decision-centric integration."* The aim is not a bigger dataset — it is a **defensible decision**.

---

## 2. The use case (the problem being solved)

A vehicle is seen on the road (for example, its number plate is captured by a camera). The system must produce that vehicle's **complete history / single view**, answering:

- Is this vehicle **insured, uninsured, or has its insurance expired**?
- **When was it registered**, by whom, and what are its details?
- Is it **flagged** — reported stolen, officially scrapped/shredded, or otherwise suspicious?

If the vehicle is uninsured or suspicious, the system **reports it to the Ministry of Transportation** for action.

---

## 3. Data sources to build

The project requires **multiple structured databases, each designed in isolation** — as if built by different departments that never coordinated. At minimum:

1. **Roadside capture** — number plates seen on the road, plus a description of the vehicle (colour, make, type, time/place seen). This is the entry point: "a vehicle on the road."
2. **Insurance database** — insurance policies per vehicle (insurer, policy number, start/expiry dates, status).
3. **Registration database** — the transport-authority (RTO) records (owner, registration date, engine/chassis details, vehicle class).
4. **Theft & shredding database** — vehicles reported stolen, and vehicles officially scrapped/shredded (so a plate reappearing after shredding is suspicious).
5. **Ministry of Transportation reporting** — where the system writes its findings: vehicles flagged as uninsured or suspicious.

Sources 1–4 are the inputs to integrate; source 5 is the output/action sink.

---

## 4. THE CORE DESIGN RULE (most important)

> *Design the schema of each DB, populate it with data, and assume at least one column holds the **same value** across databases — even though its **column name may differ** — because these databases were designed in isolation.*

This single rule is the heart of the assignment:

- **Schemas are deliberately heterogeneous.** The same real-world thing has different column names and formats in different databases (e.g. `plate_no`, `RegNumber`, and `vehicle_id` all mean the number plate; dates and codes are formatted differently across sources).
- **But a shared key exists** — most naturally the **number plate** — carrying the *same value* under *different names*. This is what makes the databases joinable at all.
- Because of this, the project must perform the three classic integration tasks (see Section 6): find which columns mean the same thing, decide which records describe the same vehicle, and resolve conflicts when sources disagree.

Do **not** shortcut this by giving every database identical, pre-aligned schemas — the mismatch *is* the problem the course wants solved.

---

## 5. The three project parts (roadmap, marks, deadlines)

The project is graded in three growing stages. Build them in order; each reuses the last. The running project must stay demo-ready at all times (see Section 8).

**Part A — Traditional Data Integration** · 15 marks · date 16 Sept
Deterministic integration. Design the heterogeneous schemas, populate data, then:
- *Schema matching* — map each source's columns to one common (target) schema.
- *Entity matching / resolution* — link records that refer to the same vehicle (e.g. normalise plate formats).
- *Data fusion* — when sources give conflicting values, pick one using rules (most-recent, most-trusted-source, majority vote).
- Produce the single vehicle view and flag uninsured vehicles.

**Part B — Data Integration under uncertainty** · 15 marks · date 14 Oct
Sources may now be noisy, incomplete, or contradictory, and matches are not certain. Expect **probabilistic matching** (a confidence score instead of a yes/no), conflict handling when you cannot be sure which source is right, and reasoning about **source reliability / truth discovery**. This is the course's recurring theme: *when two sources disagree, what should the system believe?*

**Part C — Data + Content Integration and querying through NLQ** · 10 marks · date 23 Nov
Integrate **structured data with unstructured content** (text/documents), and let a user query the whole thing in **natural language** (NLQ) — e.g. "Show all uninsured vehicles seen near X last week" — instead of writing SQL by hand.

---

## 6. Key concepts this project is built on

Use this vocabulary consistently (all from the course):

- **Schema matching** — finding which columns in different databases mean the same real-world thing.
- **Entity matching / entity resolution** — deciding which records, across databases, describe the *same* vehicle.
- **Data fusion / conflict resolution** — merging matched records into one, and choosing a single value when they disagree.
- **Single / integrated view** — the one clean record about a vehicle, assembled from all sources.
- **Integration philosophy** — integration is *constructing defensible knowledge from heterogeneous evidence*; the output must be trustworthy and explainable, not merely joined.

The six integration architectures from the course (materialized/ETL, mediation/federated, hybrid, straight-through processing, AI/ML-driven, context-oriented) are the design menu. For this project the natural fit is broadly **materialized storage + rule-based / straight-through processing** for the uninsured-flagging action, shifting toward **AI/ML and probabilistic** methods in Part B and **context-oriented + content integration** in Part C. Each such boundary should be *justified*, not assumed.

---

## 7. Grading philosophy (what "good" means here)

The professor grades **thinking**, not just working code. For any design choice, be ready to defend it on these five dimensions (the course's business-value framework):

- **Accuracy** — did we get the right answer (correctly identify uninsured vehicles)?
- **Completeness** — did we bring in all the evidence needed?
- **Trust** — can the decision be explained and defended?
- **Cost** — is the integration economically worthwhile?
- **Decision value** — did integration actually improve the outcome?

The rule the course repeats: *no single architecture or method is universally best — the application decides, and every design boundary needs a justification.*

---

## 8. Evaluation & logistics rules

- Built with "vibe coding"; team of 4 students.
- Evaluated by TAs on evaluation day **T + 2 days** (T = the part's date in Section 5).
- On each evaluation day, 4–5 groups are chosen **at random** to demo in class. **If a group is absent or not ready: −5 marks.** So the project must always be in a demonstrable state.
- No deadline extensions are granted.

---

## 9. Current implementation

Project name: **Setu** (*bridge*). Last updated 2026-09-16.

**Tech stack.** Python 3.12, managed by `uv` (fetches its own CPython; system Python is
never used). FastAPI + uvicorn for all seven HTTP services, Jinja2 for the GUI, Pydantic
for every wire model. PostgreSQL and MariaDB run as Docker containers under compose
project `setu`; SQLite and a filesystem JSON store need nothing installed. Verification is
`uv run pytest && uv run ruff check . && uv run mypy src` — 1147 tests, ruff with
`E,F,W,I,UP,B,C4,SIM,RUF`, mypy `strict`.

**Architecture.** Seven processes on loopback, not one program: five source wrappers
(7101–7105), a mediator (7100), a GUI (7200). **Federated, not materialized** — sources are
queried at the moment the question is asked. The mediator holds *no database credential*;
it reaches every source only through that source's wrapper HTTP API. The one bounded
exception to "no warehouse" is `uninsured_sighting_daily`, a counts-only table for the
dashboard that holds no plate, owner or policy.

**Where the five databases live.**

| Source | Authority | Engine | Location | Wire |
|---|---|---|---|---|
| `anpr` | State Traffic Police | SQLite | `var/db/anpr.sqlite` | JSON |
| `insurance` | IIB consortium | MariaDB | `setu_insurance` @ 7107 | **XML** |
| `rto` | Dept. of Transport | PostgreSQL | `setu_rto` @ 7106 | JSON |
| `theft` | NCRB / scrappage | SQLite | `var/db/theft.sqlite` (a *separate* file) | **CSV** |
| `morth` | Ministry (write sink) | filesystem JSON | `var/db/morth/` | JSON |

Five isolated stores across **four** technologies. SQLite appears twice, in two files that
never open each other.

**Common / target schema.** Seven GAV views — `Vehicle`, `Owner`, `InsuranceCover`,
`Sighting`, `Legal`, `Adverse`, `Enforcement` — defined in `src/mapping/views.py` and
compiled through 56 numbered mapping rules (`MR-001`…`MR-071`, not contiguous). There is deliberately **no
stored verdict column**: "insured" is derived per query (H7).

**Shared key.** The number plate, under five different names — `plate_text` ·
`vehicle_regn` · `registration_mark` · `veh_reg_num` · `vehicle_id` — holding the same value
in five different spellings (`ZZ 0A AA 0009`, `ZZ0AAA0009`, `ZZ-0A-AA-0009`, `zz0aaa0009`).
`canon_vrn` normalises to compact uppercase, and because it is invertible per source the
mediator pushes one canonical predicate *down* into five source-side literals rather than
fetching and filtering locally. Run `bin/setu inspect ZZ0AAA0009` to see all five at once.

**Status — Part A: complete and demonstrable.** All eight rubric items are written up, one
file each, in `docs/`. Thirteen designed heterogeneity conflicts (H1–H13) are executable,
not merely asserted: `bin/setu heterogeneity` walks every one against the live stores.
Matcher publishes precision 1.000 / recall 0.667 against a 60-pair gold set and **rejects**
the three `H13` "status" false friends. Q1–Q4 federate. `INSUFFICIENT_EVIDENCE` is a
first-class verdict, so a stopped source degrades honestly instead of becoming a fine.

**Cold start is five commands, and `baseline` is one of them.** Only accepted
correspondences compile (`§8.3`), so a fresh clone answers *nothing* until the declared GAV
pairings are accepted:

```sh
bin/setu configure && bin/setu provision && bin/setu seed && bin/setu baseline && bin/setu up
uv run python -m src.mediator.matview --rebuild    # dashboard counts, ~2 min
```

**What's next (Part B, 14 Oct).** Part A is deliberately the deterministic baseline the
later parts are measured against — no LLM, no embeddings, no learned weights, no
probabilistic mappings, no truth discovery. Part B turns each of those non-goals on:
confidence-scored matches instead of accept/reject, source-reliability reasoning where
registries disagree, and probabilistic fusion. Two pieces of Part A are built to be
extended rather than replaced: `§12.1` identity resolution already ranks OCR-damaged plates
by confusion distance and refuses uncorroborated matches, and the fusion layer already
records contested attributes instead of silently picking a winner.
