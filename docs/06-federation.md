**Rubric item 6 — SQL decomposition and federation.**

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

The item offers three alternatives — federation, incremental view maintenance, or
API-based querying. Setu delivers all three, and they are not alternatives here:
federation is the default path (`§10`, `C§2.2`, `F08`); every source is reached
only through its wrapper API (`§4.7`); the dashboard aggregate is the one
bounded materialized view (`§18`, `C§2.3`). This document is the evidence for
the first of those. The GUI that renders the same trace is `/trace` (`§19.3`);
the P04 demo is this CLI.

Every capture below was taken from the running wrappers. Re-run:

```
uv run python -m src.mediator.explain --vrn ZZ0AAA0001 --trace
uv run python -m src.mediator.explain --query Q2
uv run python -m src.mediator.explain --query Q3
uv run python -m src.mediator.explain --query Q4
bin/setu stop insurance
uv run python -m src.mediator.explain --vrn ZZ0AAA0001 --trace
bin/setu start insurance
```

`ZZ0AAA0001` is `FIXTURE_CLEAN_INSURED`. Plate values are from the reserved `ZZ`
test block (`§6.4`). `ZZ` is not a MoRTH-issued state code.

## Federation is view unfolding, not a warehouse

`C§2.2`: keep data at the source; integrate at query time. The mediator is
`F08`'s three components over a source catalog — reformulation engine,
optimizer, execution engine — and it holds **zero database credentials**
(`D-009`, `§4.7`). A global request becomes wrapper `GET /query` calls with
predicates, never SQL (`§10.4`, `D-011`).

GAV (`D-004`, `C§5.1`) is why reformulation is tractable: each of the seven
global relations is a view over sources, so a query over the views reduces to
unfolding. LAV would have made reformulation answering-queries-using-views, at
this scale, for no demonstrable gain. The `§9.2` lossy-mediation check is in
`05-matching-mapping.md`; it is a precondition for trusting unfolding, not a
second algorithm.

## The `§10.1` pipeline

```
NL-free structured request
  → parse            : global-schema query (relations, projections, predicates)
  → reformulate      : unfold GAV views  →  per-source subqueries      (§10.2)
  → plan             : prune, order, parallelize                       (§10.3)
  → dispatch         : wrapper API calls, concurrent, per-source budget (§10.4)
  → normalize        : §11
  → resolve          : §12
  → fuse             : §13
  → assemble         : global tuples + provenance envelope             (§15)
  → verdict          : six standings, silence ≠ empty                  (§14)
```

Parse is a structured object (`SETU-0028`). Natural language is refused: Part C
parses language *into* this object; Part A does not (`§22`, `§23`). `:asof` is
required and defaults to the corpus instant `2026-09-03`, not the wall clock,
so `InsuranceCover.cover_status` is a function of the query, not of when the
process happened to start.

The four steps `C§7.1` names — schema matching, value normalization, entity
matching, data fusion — sit on this pipeline after unfolding. Matching already
produced the views being unfolded. Normalization, resolution and fusion run on
the rows the wrappers returned.

## Captured Q1 trace

The clearest single piece of evidence for this rubric item: one global
predicate becomes five source-side queries with five source-side literals,
the independent calls run concurrently, and a source that did not answer is
named rather than folded into an empty join.

Captured with `uv run python -m src.mediator.explain --vrn ZZ0AAA0001 --trace`
against live wrappers, all five `HEALTHY`. Theft and morth answering empty on a
clean-insured vehicle is one half of `§14.2`; stopping insurance (below) is the
other.

```
global query Q1
  relations: Vehicle, Owner, InsuranceCover, Sighting, Legal, Adverse, Enforcement
  :asof = 2026-09-03

unfolding
  unfold: unfold Vehicle → rto.registration
  invert: invert Vehicle.vrn → rto.registration.registration_mark = 'ZZ-0A-AA-0001' (HYPHENATED_UPPER)  [ZZ-0A-AA-0001]
  unfold: unfold Owner → rto.registration, rto.owner
  invert: invert Vehicle.vrn → rto.registration.registration_mark = 'ZZ-0A-AA-0001' (HYPHENATED_UPPER)  [ZZ-0A-AA-0001]
  unfold: unfold InsuranceCover → insurance.policy, insurance.insurer
  invert: invert Vehicle.vrn → insurance.policy.vehicle_regn = 'ZZ0AAA0001' (COMPACT_UPPER)  [ZZ0AAA0001]
  unfold: unfold Sighting → anpr.plate_reads, anpr.cameras, anpr.observed_vehicle
  invert: invert Vehicle.vrn → anpr.plate_reads.plate_text = 'ZZ 0A AA 0001' (SPACED_UPPER)  [ZZ 0A AA 0001]
  unfold: unfold Legal → rto.fitness, rto.hypothecation
  invert: invert Vehicle.vrn → rto.fitness.registration_mark = 'ZZ-0A-AA-0001' (HYPHENATED_UPPER)  [ZZ-0A-AA-0001]
  unfold: unfold Adverse → theft.theft_report, theft.scrappage
  invert: invert Vehicle.vrn → theft.theft_report.veh_reg_num = 'zz0aaa0001' (COMPACT_LOWER)  [zz0aaa0001]
  invert: invert Vehicle.vrn → theft.scrappage.veh_reg_num = 'zz0aaa0001' (COMPACT_LOWER)  [zz0aaa0001]
  unfold: unfold Enforcement → morth.enforcement_case
  invert: invert Vehicle.vrn → morth.enforcement_case.vehicle_id = 'ZZ0AAA0001' (COMPACT_UPPER)  [ZZ0AAA0001]

subqueries
  anpr.plate_reads
    plate_text = 'ZZ 0A AA 0001'
  insurance.policy
    vehicle_regn = 'ZZ0AAA0001'
  morth.enforcement_case
    vehicle_id = 'ZZ0AAA0001'
  rto.fitness
    registration_mark = 'ZZ-0A-AA-0001'
  rto.registration
    registration_mark = 'ZZ-0A-AA-0001'
  theft.scrappage
    veh_reg_num = 'zz0aaa0001'
  theft.theft_report
    veh_reg_num = 'zz0aaa0001'

literals
  one global predicate inverted into five source-side spellings (§10.2)
  global     Vehicle.vrn = 'ZZ0AAA0001'
  anpr       anpr.plate_reads.plate_text = 'ZZ 0A AA 0001'
  insurance  insurance.policy.vehicle_regn = 'ZZ0AAA0001'
  rto        rto.registration.registration_mark = 'ZZ-0A-AA-0001'
  theft      theft.theft_report.veh_reg_num = 'zz0aaa0001'
  morth      morth.enforcement_case.vehicle_id = 'ZZ0AAA0001'

plan Q1
  WAVE 0
    anpr.plate_reads
      EQ plate_text
    insurance.policy
      EQ vehicle_regn
    morth.enforcement_case
      EQ vehicle_id
    rto.fitness
      EQ registration_mark
    rto.registration
      EQ registration_mark
    theft.scrappage
      EQ veh_reg_num
    theft.theft_report
      EQ veh_reg_num
  FOLLOW-UP
    rto.owner after rto.registration on owner_id
    insurance.insurer after insurance.policy on insurer_code
    anpr.cameras after anpr.plate_reads on camera_id
    anpr.observed_vehicle after anpr.plate_reads on read_id
    rto.hypothecation after rto.fitness on registration_mark

execution
  wall      53 ms
  slowest   43 ms (insurance)
  sum       138 ms
  anpr        CALLED   ANSWERED              40 ms  24 rows
  insurance   CALLED   ANSWERED              43 ms  4 rows
  morth       CALLED   ANSWERED_EMPTY         9 ms  0 rows
  rto         CALLED   ANSWERED              38 ms  3 rows
  theft       CALLED   ANSWERED_EMPTY         8 ms  0 rows

ZZ0AAA0001  INSURED  confidence 1.00  completeness 1.00  :asof 2026-09-03
```

Wall 53 ms against a sum of 138 ms is the parallel-dispatch claim as a
measurement: independent sources run near the slowest, not the sum (`§10.3`).
Timings move with load; wall remaining well below the sum is the property.

`SELECT` does not appear. The mediator has no dialect to put in a `SELECT`.

### Plate shapes and source spellings

Exact Vehicle lookup accepts state plates with two letters, one or two digits,
one to three letters and four digits, and Bharat-series plates with two digits,
`BH`, four digits and one or two letters. `MH12A1234`, `UP16ABC1234` and
`22BH1234AB` therefore reach the same five-source federation as `DL8CAB1234`,
`RJ14CV0002` and reserved `ZZ` fixtures. These examples describe syntax only;
they are never seeded into a registry.

Grouped source spellings use `MH 12 A 1234`, `UP 16 ABC 1234` and `22 BH 1234 AB`
(or the corresponding hyphenated form). Existing digit-letter RTO grouping stays
unchanged: `DL 8C AB 1234` and `ZZ 0A AA 0001`. For the other shapes, each source
request includes the declared spelling plus compact upper/lower, spaced and
hyphenated equivalents, de-duplicated and batched at the wrapper membership cap.
This also applies when a source supplies identities for later fanout. No character
is repaired and no approximate match is promoted to an exact key by this check.

### Five literals, side by side

`§4.6` / `§10.2`. Insurance and morth both declare compact-upper, so two of the
five *values* coincide. The five *subqueries* still differ — five attribute
names, five wrappers. Collapsing them into four rows would hide a source.

| Source | Attribute | Literal | Format |
|---|---|---|---|
| `anpr` | `plate_text` | `ZZ 0A AA 0001` | spaced upper |
| `insurance` | `vehicle_regn` | `ZZ0AAA0001` | compact upper |
| `rto` | `registration_mark` | `ZZ-0A-AA-0001` | hyphenated upper |
| `theft` | `veh_reg_num` | `zz0aaa0001` | compact lower |
| `morth` | `vehicle_id` | `ZZ0AAA0001` | compact upper |

Predicate inversion is what makes pushdown legal. Without it the mediator would
fetch whole relations and filter locally, which is federation in name only.

A plate that is not exactly resolvable is **not** inverted into five exact
misses. That path is `§12.1` (`D-012`). Q2's identity bind applies the same
rule: OCR-damaged anpr reads stay on the sighting side; they are not rewritten
as insurance literals that would look like empty cover.

## Planning and pruning

Unfolding says what *could* be asked. The planner says what *will* be asked,
in which wave, and which registered sources are not asked at all (`§10.3`).

Three rules that are easy to get wrong:

1. **Prune, and say so.** A source the query does not need is `PRUNED` with a
   reason. "We did not ask" and "it did not answer" are different (`§14.2`,
   `§16`). A missing row in the plan would collapse them on screen.
2. **Never scan a keyed relation to join it.** Q2's insurance subquery arrives
   unrestricted because the window sits on `anpr`. Fetching the whole policy
   relation would look like an answer about every vehicle. Wave 1 binds those
   keys from anpr, or does not call insurance (`BLOCKED` — neither pruned nor
   failed-as-empty).
3. **Anchor-first when identity is not a plate.** Q4 starts at `Owner`; `rto`
   resolves identity and the rest are keyed on what it returned.

Join-only fetches (`owner`, `insurer`, `cameras`) wait for their parent. They
are follow-ups, not table scans.

## The four `§10.5` queries

Captured live with `--query Q1` (via `--vrn ZZ0AAA0001 --trace`), `--query Q2`,
`--query Q3`, `--query Q4`. Named fixtures, not row counts.

| Query | Global shape | Fixture | What the plan proves | Live execution |
|---|---|---|---|---|
| **Q1** | seven relations, one plate | `FIXTURE_CLEAN_INSURED` `ZZ0AAA0001` | five sources, five literals, parallel wave 0 | wall 53 ms / sum 138 ms. Verdict `INSURED`. theft and morth `ANSWERED_EMPTY`. completeness 1.00 |
| **Q2** | `Sighting ⋈ InsuranceCover` over the 60-day window | corpus window `2026-07-06` .. `2026-09-03`; `FIXTURE_CLEAN_INSURED` is among the sighted plates | insurance unfolded unrestricted; planner keys it on anpr and refuses the scan | wall 431 ms. anpr `ANSWERED` (range + follow-ups). insurance `ANSWERED` 500 rows, keyed. rto / theft / morth `PRUNED` |
| **Q3** | `Adverse ⋈ Sighting`, no `InsuranceCover` | open theft / scrappage feeding `FIXTURE_SCRAPPED_STILL_SIGHTED` `ZZ0AAA0009` among others | insurance (and rto, morth) pruned *before dispatch*, with the `§14.4` reason | wall 35 ms. theft `ANSWERED`. anpr keyed on theft. insurance `PRUNED` — "not asked", not `NO_RESPONSE` |
| **Q4** | starts at `Owner`, fans out | `FIXTURE_OWNER_WITH_TWO_VEHICLES` `ZZ0AAA0012` and `FIXTURE_OWNER_WITH_TWO_VEHICLES_B` `ZZ0AAA0013` | rto in wave 0; everyone else keyed on rto | wall 70 ms / sum 106 ms. Wave 0 rto `IN ('ZZ-0A-AA-0012', 'ZZ-0A-AA-0013')`. Wave 1 anpr/insurance/theft/morth keyed |

Q2 wall (431 ms) is above the sum of the two called sources (355 ms) because
the sources are **not** independent: insurance waits for anpr identity. That
is the other half of the parallel-dispatch claim — Q1's five independent calls
beat the sum; Q2's keyed join does not pretend to.

Q3's prune reason, captured:

```
insurance   PRUNED   PRUNED                    -  -
             not asked: query Q3 mentions Adverse, Sighting, which do not unfold
             onto insurance (§10.3). This is not a missing required source (§14.4)
             and is not a source that failed to answer (§14.2).
```

A pruned source does not depress completeness and does not yield
`INSUFFICIENT_EVIDENCE`. Required-ness is per verdict, not per query (`§14.4`).

Q4 subqueries, captured — the same two plates, five spellings, membership not
equality:

```
anpr.plate_reads
  plate_text IN ('ZZ 0A AA 0012', 'ZZ 0A AA 0013')
insurance.policy
  vehicle_regn IN ('ZZ0AAA0012', 'ZZ0AAA0013')
rto.registration
  registration_mark IN ('ZZ-0A-AA-0012', 'ZZ-0A-AA-0013')
theft.theft_report
  veh_reg_num IN ('zz0aaa0012', 'zz0aaa0013')
morth.enforcement_case
  vehicle_id IN ('ZZ0AAA0012', 'ZZ0AAA0013')
```

## After dispatch — `§11` through `§15`

Federation that stopped at HTTP would leave the examiner with five envelopes
and no vehicle. The rest of `C§7.1` runs on the rows that came back.

- **`§11` normalize.** `canon_vrn`, four date formats from the descriptor
  (never guessed), vocab lookups. The chain is recorded. Cover status is the
  `§9.8` CASE over raw `A`/`L`/`C`/`X` at `:asof`; that CASE is not folded into
  the `§11.3` table. A recovered theft stays global `RECOVERED`; vocab `CLOSED`
  stays on the lookup step of the envelope chain.
- **`§12` resolve.** Exact `vrn` after normalize is the common path. OCR is
  two-stage (`D-012`): block on length and state via `rto` `/candidates`, then
  rank. `AMBIGUOUS` never auto-resolves.
- **`§13` fuse.** Precedence describes the vehicle, not its fate. Fusion may
  choose a display value; it never silently destroys the alternatives. A
  contested field keeps them.
- **`§15` envelope.** Every value that will reach a GUI or a filed case carries
  source, mapping rule and transform chain. A source that did not answer and a
  source that answered nothing are disjoint lists on the response envelope.

Live Q1 on `FIXTURE_CLEAN_INSURED`, one field and the response-level
dispositions:

```
Vehicle.make
  value            Dualfuel
  source_id        rto
  source_relation  registration
  source_attribute make
  mapping_rule_id  MR-004
  contested        false

sources_called          anpr, insurance, morth, rto, theft
sources_answered        anpr, insurance, morth, rto, theft
sources_answered_empty  morth, theft
sources_failed          (none)
did_not_answer(morth)   false
answered_nothing(morth) true
answered_nothing(theft) true
did_not_answer(theft)   false
```

`theft` answering empty on a never-stolen vehicle is not a missing required
source. `morth` answering empty on a vehicle with no Ministry case is the same
fact, not a timeout. Completeness is 1.00; the standing is `INSURED`; STP is
`NO_ACTION`.

`cover is None` means insurance did not answer or was not asked. An envelope
whose `value` is `None` means insurance answered empty. Those are different
facts. A `LEFT JOIN … WHERE policy IS NULL` at the verdict layer would still
turn a timeout into a fine (`D-007`, `§14.2`).

## Failure matrix — `C§2.8` question 4

What happens when sources change or fail? The matrix is an acceptance
criterion (`§14.4`, `SETU-0036`), not commentary. Completeness is the fraction
of asked `§14.4` sources that answered. Pruning is not an outage.

Against `FIXTURE_CLEAN_INSURED` unless noted, each source stopped independently:

| Stopped source | Verdict | Completeness | Partial | What changed |
|---|---|---|---|---|
| *(none)* | `INSURED` | 1.00 | no | baseline |
| `rto` | `INSUFFICIENT_EVIDENCE` | 0.80 | yes | identity anchor missing |
| `insurance` | `INSUFFICIENT_EVIDENCE` | 0.80 | yes | silence is not "no policy" |
| `theft` | `INSUFFICIENT_EVIDENCE` | 0.80 | yes | the only override cannot be checked; must not penalise a victim |
| `anpr` | `INSURED` | 0.80 | yes | completeness only; standing unchanged |
| `morth` | standing unchanged (`UNINSURED` on `FIXTURE_NEVER_INSURED` `ZZ0AAA0004`) | 0.80 | yes | **action blocked**; the verdict stands |

Q3 pruning insurance does not depress completeness and does not yield
`INSUFFICIENT_EVIDENCE`. A 360 missing theft still carries registration, owner,
insurance and sightings, marked `PARTIAL`.

### Live: stop insurance, the standing changes

`bin/setu stop insurance`, then the same `--trace` on `ZZ0AAA0001`. The
unfolding and the five literals are unchanged — inversion does not need the
wrapper to be up. Dispatch is where it shows:

```
execution
  wall      51 ms
  slowest   42 ms (anpr)
  sum       102 ms
  anpr        CALLED   ANSWERED              42 ms  24 rows
  insurance   CALLED   NO_RESPONSE            4 ms  -
               TRANSPORT: wave 0: independent call for query Q1
  morth       CALLED   ANSWERED_EMPTY        10 ms  0 rows
  rto         CALLED   ANSWERED              38 ms  3 rows
  theft       CALLED   ANSWERED_EMPTY         8 ms  0 rows
ZZ0AAA0001  INSUFFICIENT_EVIDENCE  confidence 0.80  completeness 0.80  :asof 2026-09-03
  PARTIAL — no response from insurance (§16.2)
  reason: insurance did not answer (TRANSPORT)
  resolve: restore insurance and re-query — silence is not 'no policy' (§14.2)
```

The verdict is not `UNINSURED`. Completeness dropped from 1.00 to 0.80 because
one asked source failed. `bin/setu start insurance` restores `INSURED` /
completeness 1.00.

That is `C§1.4`'s second standing question given a first-class answer, and
`C§2.8`'s fourth comparison question answered by contract rather than by
timeout. It is also demo step 9 (`§21`): a stopped source changes the
verdict, not the error code (`D-007`).

## Bounded materialization (`§18`) — the other clause of item 6

Q2 federates thousands of sightings against insurance. Doing that on every
dashboard refresh is the case `C§2.3` says to materialize. `D-008` / `§18.1`
name one derived table, `uninsured_sighting_daily(day, camera_id, verdict,
vehicle_count)` — **counts only**, no plate, owner or policy. Delta-maintained
on the `anpr.read_id` high-water mark, with invalidation when policy or theft
rows change, and rebuild-from-empty guaranteed identical.

That table is `SETU-0044`. The 360 view never reads it (`§18.3`): freshness for a
decision outranks dashboard latency (`§3.3`). Two paths, labelled, is the hybrid
trade-off accepted with open eyes. The store is `var/matview.json` (`D-035`) —
counts only, rebuild-from-empty, watermark plus invalidation (`D-015`).

The third clause of the rubric item — API-based querying — is the wrapper
contract itself (`07-communication.md`, `§4.7`). Federation here is those APIs
composed, not SQL pushed into five engines.

## What an examiner can check

Every command below was run on this box before being written down. Wrappers
up (`bin/setu status`). The GUI that renders the same trace is `/trace`
(`SETU-0040`, `§19.3`).

1. `uv run python -m src.mediator.explain --vrn ZZ0AAA0001 --trace`. The output
   shows the global query Q1, five subqueries, five inverted literals (spaced,
   compact, hyphenated, lower), per-source timings, wall below the sum, and
   verdict `INSURED` for `FIXTURE_CLEAN_INSURED`. theft and morth
   `ANSWERED_EMPTY`; completeness 1.00.
2. `bin/setu stop insurance` and repeat. Insurance is `NO_RESPONSE`. The
   verdict is `INSUFFICIENT_EVIDENCE`, reason names insurance, resolve text
   says silence is not 'no policy'. It is not `UNINSURED`.
3. `bin/setu start insurance`. `--verdict` returns `INSURED` again.
4. `--query Q3` (or `--query Q3 --plan-only`). `insurance` is `PRUNED` with
   "not asked", not `NO_RESPONSE`.
5. `--query Q2`. Insurance is not in wave 0. Execution completes. rto, theft
   and morth are pruned.
6. `--query Q4`. Wave 0 is rto; wave 1 is keyed on rto. The two fleet plates
   appear in five spellings.
7. In this file, the five-literal table matches the `--trace` `literals`
   block, and the failure matrix matches `§14.4`.

The GUI screens `/trace` and `/dashboard` render this pipeline; they do not
replace it. See [`08-gui-demo.md`](08-gui-demo.md).
