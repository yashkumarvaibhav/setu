**Rubric item 5 — schema matching / mapping algorithm.**

The numeric report tables below capture the Part A schema (`anpr-1`, `rto-1`).
SETU-0060 adds three native context fields; current descriptors/profiles include them,
so live structural scores change slightly while the published weights stay fixed.
See [Part B schema regression evidence](part-b/data.md#schema-regression-evidence)
for the re-measured structural values. These Part A tables are not a Part B record
matcher selection or a claim about its new noisy corpus.


| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

Descriptors in, correspondences out, a human in the loop, compiled GAV views, and a
measured error rate. Matching is discovery (`C§4.1`); mapping is execution. The two
are not the same algorithm, and this document is the evidence that Setu implements
both as the course taught them — `C§4.8`'s hybrid matcher with the instance signal
`C§4.5` names, `C§4.11`'s expert validation, `C§5.1`'s GAV, and `C§6`'s three
artifacts — rather than as a config file of hand-written pairs.

Every number below was produced by the running matcher and compiler. The weights
are the ones in `config/matcher.toml`. Re-run:

```
uv run python -m src.match.report
uv run python -m src.mapping.compile --show Vehicle
uv run python -m src.mapping.compile --show Adverse
uv run python -m src.mapping.compile --show InsuranceCover --asof 2026-01-01
```

## Matching is discovery

Input, source side: `GET /descriptor` and `GET /profile` from all five wrappers
(`§8.1`). The matcher never sees a `CREATE TABLE`. Input, target side: the mediated
schema of `§7`, in the same descriptor shape (`D-010`). Without the target, the
matcher can only relate sources to each other, and a compiler that maps
`plate_text` to `vehicle_regn` still does not know that either feeds `Vehicle.vrn`.

Output: **source-to-global correspondence groups**. A group is one global attribute
together with every source attribute that feeds it, each with its own `Lsim`,
`Ssim`, `Isim` and `Wsim`. Source-to-source similarity is retained as evidence for
the group and for the `§19.4` review screen; it is not the deliverable.

## The algorithm

The course's schema-based hybrid (`C§4.8`, `F26`), extended with the instance
signal `F26` omits:

```
Wsim(a, b) = w_L·Lsim(a, b) + w_S·Ssim(a, b) + w_I·Isim(a, b)
             w_L + w_S + w_I = 1
```

Weights and thresholds are read from `config/matcher.toml`. They are not literals
in the scorer (`D-006`, `D-021`). Changing the file changes the output without a
code edit.

```
w_L = 0.45
w_S = 0.20
w_I = 0.35
propose = 0.75
reject = 0.45
```

`θ = 0.75` proposes. Below `0.45` rejects. Between the two is a **review queue**,
not a coin flip. `C§4.6`'s own worked example has a true correspondence falling
below a hard cut; Setu keeps that failure visible rather than tuning it away.

Learned weights are a `§22` non-goal. Part A is the deterministic baseline Part B
measures against.

### Lsim — linguistic (`C§4.6`)

1. Tokenize on case changes, digits and separators:
   `registration_mark → [registration, mark]`, `veh_reg_num → [veh, reg, num]`.
2. Expand against a domain thesaurus: `veh→vehicle`, `reg→registration`,
   `num→number`, `regn→registration`, `dt→date`, `puc→pollution under control`,
   `hp→hypothecation`, `fir→first information report`.
3. Drop stop tokens (`the`, `of`, `id` when not alone).
4. Token similarity = `max(normalized edit distance, synonym hit)`;
   token-set similarity = mean of best matches in **each** direction.
5. Cluster by keyword and datatype before pairwise comparison, so ~40 attributes
   do not become 1,600 comparisons.

Both directions are the point. A one-directional mean scores `name` against
`owner_full_name` as a perfect match one way and a partial match the other;
averaging them is what makes a short name contained in a longer one a *partial*
match rather than a perfect one.

The three `C§4.5` lexical measures exist as themselves: normalized edit distance,
Jaccard over token sets, token-level cosine. `Lsim` is the `C§4.6` combination,
not a fourth invention.

### The `C§4.6` worked example, reproduced rather than tuned (`D-029`)

The lecture's decimals are pedagogical. A faithful procedure does not reproduce
all three of them at once, and chasing them writes the answer into the thesaurus.

| Pair | Slide | This implementation | Slide θ = 0.8 |
|---|---|---|---|
| `CustID` ↔ `CustomerNumber` | 0.92 (edit) | **0.844** token-set, with the lecture's `cust→customer` abbreviation | clears |
| `Name` ↔ `FullName` | 0.88 (cosine) | **0.750** token-set `Lsim`; token-level cosine is `1/√2 ≈ 0.707`; Jaccard 0.500 | below |
| `Address` ↔ `Location` | 0.73 (Jaccard) | **0.000** on every lexical measure — no shared token, no synonym, no letters edit distance can use | below |

The qualitative lesson is what the test pins: a true correspondence can fall
below threshold. `Address ↔ Location` is not a thesaurus entry. Adding it would
make `Lsim` 1.0 and delete the recall failure `§8.3` exists to keep visible.
`Name ↔ FullName` at 0.750 lands in Setu's review band under `D-006`, which is
the honest reading of a name that is a proper subset of another.

`cust` is not in the production thesaurus. It appears in neither `§4` nor `§7`;
padding the vocabulary with unused entries is how `Lsim` inflates on pairs the
gold set never sees.

The same refusal applies to the fifth shared-key name. `Lsim` carries
`plate_text`, `vehicle_regn`, `registration_mark` and `veh_reg_num` above 0.75
against each other. Pairs involving `vehicle_id` stay below (`D-027`). Forcing
them over the line is the `id→number` expansion that would also make `camera_id`
resemble `Vehicle.vrn`. `Isim` is what proposes `morth.vehicle_id → Vehicle.vrn`.

### Ssim — structural (`C§4.7`, `F25`)

Each source's relations form a tree: relation → attribute, with foreign keys as
cross-edges. Bottom-up: leaves are similar when linguistically and type-compatible
**and** their parents are similar; a relation is similar when its attribute sets
are similar. The formulation is mutually dependent, so the matcher iterates to a
fixed point, capped at 5 rounds (`D-030`).

### Isim — instance-based (`C§4.5`, `SETU-0023`)

From `/profile` only. No bulk data is pulled.

- Character-profile distance — length histogram, alphabet, separator pattern.
  This is what recognizes `ZZ 0A AA 0009` and `zz0aaa0009` as the same *kind* of
  value even before any value matches.
- Value-set overlap — Jaccard over sampled values, computed twice: raw, and after
  `canon_vrn`.
- Cardinality and null-rate agreement — a declared key does not match a nullable
  attribute (`C§4.4`).

For a source-to-global pair, `Isim` is the **best-peer** instance agreement
between the source attribute and the other source attributes that survive
blocking against that global (`D-034`). The peer set is the candidate block, not
the final group, so a later demotion cannot silently re-rank an accepted member.
If no peer has a profile, `Isim` is omitted from `Wsim` and the remaining weights
are renormalized — missing evidence is not disagreement (`§14.2`).

### The `SETU-0023` normalization delta

The same nine cross-format shared-key pairs, before and after `canon_vrn`.
`insurance`/`morth` share a compact-uppercase format by design (`§4.6`) and are
excluded from the raw claim; they are the control.

| | Raw overlap | After `canon_vrn` |
|---|---|---|
| Mean of the nine cross-format pairs | **0.000** | **0.992** |
| Minimum of those nine | 0.000 | 0.955 (`anpr` ↔ `insurance`) |
| `insurance` ↔ `morth` (already aligned) | 0.800 | 0.800 (gain 0.000) |

Nothing about the columns changed. Only the comparison's normalizer did. That
single delta is the clearest evidence in the project that `§11` (value
normalization) and `§8` (schema matching) are different problems. A matcher that
folded `canon_vrn` into the name signal would make the ablation meaningless.

### Constraint gate (`C§4.4`, `C§9`)

After scoring, a pair is **demoted — never promoted** — when types are
incompatible, when a declared key is paired with a nullable attribute, or when
the pair is on the `H13` false-friend blocklist. Demotion records its reason; it
is evidence, not a silent filter. A test that attempts a promotion fails.

`H13` is three columns called status, none equivalent:

| Source attribute | Means | True global target |
|---|---|---|
| `insurance.policy.pol_status` | whether a policy is in force | `InsuranceCover.cover_status` |
| `theft.theft_report.recovery_status` | whether a stolen vehicle was recovered | `Adverse.resolution` |
| `morth.enforcement_case.status` | whether a Ministry case is open | `Enforcement.case_status` |

Similarity is not equivalence (`C§9`). The gold set labels all six wrong pairings
as non-matches; the blocklist is why the matcher is allowed to say no. They are
not the same object — the gold set measures, the blocklist decides — and a test
asserts they cover the same six pairs so neither can drift.

The gate's most expensive catch is not a low score. `morth.enforcement_case.status
→ Adverse.resolution` scores **Wsim 0.946** (L 1.000, S 0.814, I 0.951). Names
agree, structure agrees, values look like status vocabularies. Without the gate
this is a proposed correspondence. With it, the pair is rejected with the reason
`H13 false-friend blocklist: morth.status is not Adverse.resolution — three
columns called status, none equivalent (C§9)`. A matcher that never says no has
not been demonstrated.

## Measured precision and recall

Against the 60-pair gold set labelled in `SETU-0020` **before any score existed**
— 42 matches, 18 non-matches, of which 6 are the `H13` false friends. Precision
and recall are computed only on proposed pairs (`Wsim ≥ 0.75` after the gate).
The review band is not a yes.

```
precision  1.000
recall     0.667
```

28 true positives, 0 false positives, 14 false negatives. Every `H13` pairing is
among the true negatives. The five-way shared key is among the true positives,
including `morth.enforcement_case.vehicle_id → Vehicle.vrn` at Wsim 0.801.

The gold set is hand-labelled by us. Precision and recall against a self-labelled
set is weaker evidence than against an independent one; it is still the number
`§8.3` asked the system to report, and it is honest about what it is.

### Ablation

| Signal | Precision | Recall |
|---|---|---|
| `Lsim` | 1.000 | 0.714 |
| `Lsim + Ssim` | 1.000 | 0.690 |
| `Lsim + Ssim + Isim` | 1.000 | 0.667 |

Names alone recall more gold matches than the hybrid. That is `C§4.6`'s
`Address ↔ Location` arriving as a number, not a defect: a high `Lsim` with a
weak instance profile falls into the review band once `Isim` is in the formula.
The four dropped true positives all land in `needs_review`, not `rejected`:

| Pair | Lsim | Wsim (hybrid) | Verdict |
|---|---|---|---|
| `anpr.cameras.location_name → Sighting.location` | 0.781 | 0.630 | needs review |
| `rto.owner.address_line → Owner.address` | 0.786 | 0.736 | needs review |
| `theft.scrappage.cert_no → Adverse.reference` | 0.818 | 0.747 | needs review |
| `theft.theft_report.recovery_status → Adverse.resolution` | 0.825 | 0.733 | needs review |

**So why keep the hybrid, when names alone score better?** Because the table is
measuring the wrong thing to decide that question. Recall here counts what the
matcher proposes *without being asked*, and the four it gives up are not lost — they
land in `needs_review`, where a reviewer sees them next to their scores and accepts
them. Precision is identical either way, so nothing is gained in correctness by
dropping `Ssim` and `Isim`; what is lost is the two `morth` shared-key pairings
below, which names alone would never raise at all. Trading four pairs that arrive
one screen later for two that would otherwise never arrive is the trade `§1.3` ranks
**trust over completeness**: a reviewer who is shown the evidence and asked can
correct an under-proposal, and cannot correct a correspondence nobody surfaced.
That is also why the cost is an honest one to report rather than tune away — raising
`propose` recall by lowering the threshold would buy it back by proposing pairs the
instance evidence does not support, which is the failure `H13` exists to catch.

What the hybrid uniquely proposes, names cannot: `morth.enforcement_case.vehicle_id
→ Vehicle.vrn` (L 0.694, I 1.000, W 0.801) and `morth.challan.vehicle_id →
Vehicle.vrn` (L 0.694, I 1.000, W 0.799). Ablation of `Isim` drops both into the
review band, which is the demonstration `D-027` asked for.

Of the 14 false negatives, 13 sit in the review queue. One true correspondence is
rejected: `insurance.policy.end_dt → InsuranceCover.valid_to` at Wsim 0.432
(L 0.200 — they share no token — I 0.763). `start_dt → valid_from` is the sibling
at 0.458, one hundredth above the reject line. `H3`'s date-format heterogeneity
is a name-signal failure; the review queue is where that recall is recovered,
and a human accepting those two pairings is how they become mapping rules
`MR-012` and `MR-013`.

## Review — the screen's data, and the `/review` GUI (`C§4.11`, `C§6`, `F36`)

Practical matching is semi-automatic plus domain-expert validation. Only
`ACCEPTED` correspondences are visible to the compiler. The accepted set is
versioned and content-addressed; re-running the matcher merges, and a human
accept or reject survives.

The GUI for this queue is `/review` (`§19.4`). The data it draws is the
`GET /match/queue` document: three sections (proposed / needs review / rejected),
the three sub-scores, the constraint verdict with reason, sampled values from the
source side, matcher precision and recall, the `SETU-0023` probe-set delta, and
completeness per `§7` relation.

Captured from a review session against a fresh ingest of the offline corpus
(wrappers need not be up; a missing live profile is not scored as a blank one):

```
matcher precision 1.000 · recall 0.667 · labelled 60
normalization delta  0.000 → 0.992   (nine cross-format pairs; insurance/morth held out)

queue  proposed 112 · needs_review 294 · rejected 317
```

### Evidence-aware review priority

The review band is deliberately not alphabetical. It remains a human-only
decision, but the queue ranks uncertain pairings by the global relation they
could complete, the Q1--Q4 views that relation serves, closeness to the proposal
threshold, agreement from sibling mappings in the same source relation, and
disagreement among Lsim, Ssim and Isim. The rank never changes Wsim, overrides
the H13 gate, or makes a pairing visible to the compiler. It answers a separate
operator question: **which uncertain mapping is worth reviewing first?**

For example, `insurance.policy.end_dt → InsuranceCover.valid_to` can be shown
early because it helps complete an insurance view used by Q1, Q2 and Q4, and
because other `insurance.policy → InsuranceCover` mappings already support the
relation. A high-scoring H13 look-alike remains rejected: priority is triage,
not a path around semantic safety.

### One accepted correspondence

`rto.registration.registration_mark → Vehicle.vrn`

| | |
|---|---|
| Lsim / Ssim / Isim / Wsim | 0.861 / 0.772 / 1.000 / 0.892 |
| Matcher verdict | proposed |
| Constraint | none |
| Sample values | `ZZ-0A-AA-0001`, `ZZ-0A-AA-0002`, `ZZ-0A-AA-0003`, `ZZ-0A-AA-0004` |
| Reviewer | `examiner` accepted |

The identity anchor, in the source's own hyphenated spelling (`H2`).

### One rejected correspondence

`insurance.policy.pol_status → Adverse.resolution`

| | |
|---|---|
| Lsim / Ssim / Isim / Wsim | 0.825 / 0.708 / 0.576 / 0.714 |
| Matcher verdict | rejected (gate) |
| Constraint | `H13 false-friend blocklist: insurance.pol_status is not Adverse.resolution — three columns called status, none equivalent (C§9)` |
| Sample values | `A`, `C`, `L`, `X` |
| Reviewer | `examiner` rejected |

A lapsed policy (`pol_status = 'L'`) is not an unrecovered theft. The reviewer
here is confirming a rejection the gate already made; the `H13` pair the gate
had to *overrule* a proposed score on is the one above, `morth.status →
Adverse.resolution` at Wsim 0.946.

The three source-to-source false friends the report also prints — including
`theft.recovery_status ↔ insurance.pol_status` — are the same three columns
shown not to be equivalent to *each other* either.

### The `Vehicle.vrn` group, as `/review` draws it

Nine members proposed (Wsim ≥ 0.75). The five shared-key spellings are marked.

| Source attribute | Lsim | Ssim | Isim | Wsim | Samples |
|---|---|---|---|---|---|
| `theft.theft_report.veh_reg_num` **[shared key]** | 1.000 | 0.791 | 1.000 | 0.958 | `zz0aaa0005`, `zz0aaa0006`, `zz0aaa0360` |
| `theft.scrappage.veh_reg_num` | 1.000 | 0.778 | 1.000 | 0.956 | `zz0aaa0009`, `zz0aaa0298`, `zz0aaa0315` |
| `insurance.policy.vehicle_regn` **[shared key]** | 1.000 | 0.815 | 0.949 | 0.945 | `ZZ0AAA0001`, `ZZ0AAA0002`, `ZZ0AAA0003` |
| `rto.hypothecation.registration_mark` | 0.861 | 0.776 | 1.000 | 0.893 | `ZZ-0A-AA-0003`, `ZZ-0A-AA-0005`, `ZZ-0A-AA-0008` |
| `rto.registration.registration_mark` **[shared key]** | 0.861 | 0.772 | 1.000 | 0.892 | `ZZ-0A-AA-0001`, `ZZ-0A-AA-0002`, `ZZ-0A-AA-0003` |
| `rto.fitness.registration_mark` | 0.861 | 0.768 | 1.000 | 0.891 | `ZZ-0A-AA-0001`, `ZZ-0A-AA-0002`, `ZZ-0A-AA-0003` |
| `morth.enforcement_case.vehicle_id` **[shared key]** | 0.694 | 0.691 | 1.000 | 0.801 | `ZZ0AAA0002`, `ZZ0AAA0004`, `ZZ0AAA0005` |
| `morth.challan.vehicle_id` | 0.694 | 0.682 | 1.000 | 0.799 | `ZZ0AAA0002`, `ZZ0AAA0004`, `ZZ0AAA0005` |
| `anpr.plate_reads.plate_text` **[shared key]** | 0.757 | 0.704 | 0.845 | 0.777 | `ZZ 0A AA 0001`, `ZZ 0A AA 0002` |

`vehicle_id` is the member `Lsim` cannot carry. `Isim` 1.000 is best-peer overlap
after `canon_vrn`. The group is what `§9` compiles; a source-to-source
`plate_text ↔ vehicle_regn` pair would not have told the compiler the target.

The matcher also records two global attributes as **unmapped**: `Adverse.kind` and
`Adverse.detail`. Those are constants and a concatenation in the mapping
(`'THEFT'` / `'SCRAPPAGE'`, `police_station || ' / ' || recovery_status`), not
source columns the matcher failed to find. An unmapped global attribute is
visible rather than silently absent.

### Completeness is the compiler's gate

After the one accept above, completeness is 1 of 50 global attributes (`Vehicle.vrn`
only). `compile_relation(..., accepted=store)` refuses every other relation and
names the unmapped attributes. That is the gate, not a statistic.

The seven views in the next section compile from the `§9` operational catalog
(`python -m src.mapping.compile --show`), so an examiner can read the GAV without
waiting on a fully reviewed accepted set. No correspondence is invented into
`var/correspondences/` to make that possible. A mapping that compiled proposed
pairs would defeat `C§4.11`.

### Live review enforcement

Live `/lookup` and `/trace` requests validate the query's required relations
against a snapshot of the accepted correspondence set before dispatching source
queries. Missing approvals return HTTP 409 with the relation and missing attributes;
the GUI displays the review error. A blocked lookup does not reach automatic case
filing. Successful lookup envelopes carry the accepted-set version used for the query.

Accepting the required catalog pairings enables execution. Rejecting a required
pairing blocks subsequent requests until the mapping requirements are satisfied
again. A fresh store therefore requires review before live searches work. Existing
shared registration-key approvals retain the compiler's cross-relation semantics.
Review authorizes the existing catalog's mappings and transforms; accepting an
arbitrary alternative pairing does not generate a new transform or rewrite the catalog.
Standalone explanatory compiler and federation demonstrations can still use the
catalog without a review set.

## Mapping is execution

Correspondences are uninterpreted (`C§6`). A mapping is an operational rule that
can be compiled and run. Setu keeps the three Clio artifacts distinct:
correspondences, the operational mapping, and the emitted query. The middle one
compiles to more than one runtime — here, a tree of wrapper requests plus local
transforms, with explanatory pseudo-SQL alongside (`D-011`, `§9.3.1`).

There is no `CREATE VIEW` that runs somewhere. Nowhere could run it: the mediator
holds no database connection (`D-009`), the wrappers accept predicates rather
than SQL (`§10.4`), and no dialect spans PostgreSQL, MariaDB, SQLite, CSV text
and JSON documents. Wherever SQL appears below it is labelled explanatory; it is
what `/trace` renders, and it is never handed to a database driver. Real SQL
lives only inside the owning wrapper, in that wrapper's own dialect.

```
-- explanatory pseudo-SQL; not executed (D-011, §9.3.1)
```

### Why GAV, and the question an examiner will ask (`D-004`, `C§5.1`, `F32`)

Each of the seven global relations is a view over sources. Chosen because the
mediator's situation is the one `C§5.1` names as GAV's: **five sources, stable,
and completely known to us**. We designed them. LAV's price — reformulation as
answering-queries-using-views — buys nothing here. Query reformulation reduces to
view unfolding, which is what makes `§10` tractable and the trace screen
(`§19.3`) legible.

`F32` is the slide any GAV choice has to answer. GAV destroys a relationship
when a source encodes one across several global relations while carrying too few
columns to reconstruct the global key. The movie-schedule source `S4(cinema,
genre)` is the worked case: padded into `Movie` and `Schedule` with nulls, the
link between cinema and genre is gone, and "which cinemas are playing comedies?"
cannot be asked.

Setu re-runs that check as a test, not a paragraph. A source is lossy when it
feeds two or more global relations and at least one split cannot reconstruct
`vrn`. The test would fail if `rto.owner` lost its join to `registration`.

| Source | Spans several global relations? | Carries the global key in each? | Lossy? |
|---|---|---|---|
| `anpr` | No — `Sighting` only | Yes (`plate_text`) | No |
| `insurance` | No — `InsuranceCover` only | Yes (`vehicle_regn`) | No |
| `rto` | **Yes** — `Vehicle`, `Owner`, `Legal` | Yes, in every one of them | No |
| `theft` | No — `Adverse` only | Yes (`veh_reg_num`) | No |
| `morth` | No — `Enforcement` only | Yes (`vehicle_id`) | No |

`rto` is the only multi-relation source. `registration_mark` appears in
`registration`, `fitness` and `hypothecation`, and reaches `owner` through
`owner_id`. The `owner` table itself does **not** carry the shared key — the
join is what answers `F32`, and a tidy "simplification" that dropped
`registration` from the Owner view would put `rto` in `F32`'s position.
No source is there now, so GAV is safe rather than lucky.

The trigger for revisiting is written into `D-004`: a sixth source that spans
several global relations without carrying `vrn` in each. Adding one requires
re-running the table, not assuming this decision still holds.

A mapping rule is a compilable object (`C§5.3`): target, source, transform,
join path, filter, provenance. Transforms cover identity, scaling and derived,
plus `normalize` and `concat`. Rules compose, `M₁₃ = M₂₃ ∘ M₁₂`. The property is
proven on the real chain `theft` forces: CSV text → typed value → canonical
`vrn`. `to_date` on that chain is a **local transform** — `theft` is SQLite
behind CSV and has no such function.

## The seven compiled views

Each block is `python -m src.mapping.compile --show <Relation>`. The SQL is the
explanatory artifact; the plan is what will execute.

### Vehicle

Single-source, the only global relation with an authoritative provider (`§9.4`).

```sql
Vehicle := SELECT canon_vrn(r.registration_mark) AS vrn,
                  r.make, r.model, r.variant, r.fuel, r.vehicle_class,
                  r.chassis_no, r.engine_no, r.registered_on, r.rto_code
           FROM   rto.registration r;
```

```
plan (single)
  fetch  rto / relation=registration / predicates=[registration_mark = <inverted vrn>]
  apply  MR-005 canon_vrn(registration_mark) -> vrn
  apply  MR-004 identity(make) -> make
  apply  MR-006 identity(model) -> model
  apply  MR-007 identity(variant) -> variant
  apply  MR-008 identity(fuel) -> fuel
  apply  MR-009 identity(vehicle_class) -> vehicle_class
  apply  MR-010 identity(chassis_no) -> chassis_no
  apply  MR-031 identity(engine_no) -> engine_no
  apply  MR-032 identity(registered_on) -> registered_on
  apply  MR-033 identity(rto_code) -> rto_code
```

The predicate is an inverted `vrn` — `canon_vrn` is invertible per source from
the wrapper descriptor (`D-005`), so the wrapper sees `ZZ-0A-AA-0009`, not a
canonical form it does not store.

### Sighting

The join shape (`§9.5`). `LEFT JOIN observed_vehicle` is the case where a camera
saw a plate and did not classify a body; that absence is not a missing source.

```sql
Sighting :=
SELECT canon_vrn(p.plate_text) AS vrn, p.read_id,
       p.captured_at AS seen_at, c.location_name AS location,
       p.camera_id, p.ocr_confidence AS confidence, p.speed_kmph,
       o.body_type AS body_type_seen
FROM   anpr.plate_reads p
JOIN   anpr.cameras c        ON c.camera_id = p.camera_id
LEFT JOIN anpr.observed_vehicle o ON o.read_id = p.read_id;
```

```
plan (single)
  fetch  anpr / relation=plate_reads / predicates=[plate_text = <inverted vrn>]
  fetch  anpr / relation=cameras / predicates=[(none)]  join=inner
  fetch  anpr / relation=observed_vehicle / predicates=[(none)]  join=left
  apply  MR-001 canon_vrn(plate_text) -> vrn
  apply  MR-034 identity(read_id) -> read_id
  apply  MR-035 identity(captured_at) -> seen_at
  apply  MR-036 identity(location_name) -> location
  apply  MR-037 identity(camera_id) -> camera_id
  apply  MR-038 identity(ocr_confidence) -> confidence
  apply  MR-039 identity(speed_kmph) -> speed_kmph
  apply  MR-040 identity(body_type) -> body_type_seen
```

### Owner

Granularity conflict `H4` (`§9.7`, `C§5.4`). `rto.owner.owner_full_name` is one
column; `morth.reported_by` is two. The global schema takes one. The join through
`registration.owner_id` is the `F32` answer from the table above.

```sql
Owner := SELECT canon_vrn(r.registration_mark) AS vrn,
                o.owner_full_name AS owner_name,
                o.father_name,
                o.address_line AS address,
                o.city, o.state, o.pincode, o.mobile
         FROM   rto.registration r
         JOIN   rto.owner o ON o.owner_id = r.owner_id;
```

```
plan (single)
  fetch  rto / relation=registration / predicates=[registration_mark = <inverted vrn>]
  fetch  rto / relation=owner / predicates=[(none)]  join=inner
  apply  MR-041 canon_vrn(registration_mark) -> vrn
  apply  MR-042 identity(owner_full_name) -> owner_name
  apply  MR-043 identity(father_name) -> father_name
  apply  MR-044 identity(address_line) -> address
  apply  MR-045 identity(city) -> city
  apply  MR-046 identity(state) -> state
  apply  MR-047 identity(pincode) -> pincode
  apply  MR-048 identity(mobile) -> mobile
```

The reverse direction is a mapping, not a field copy, because `§17`'s write path
must not drop the surname:

```
Owner.owner_name  ← identity(rto.owner.owner_full_name)     MR-042
morth.reported_by ← split(Owner.owner_name)                MR-049
```

This is `π_Author(Books) = π_FirstName+LastName(AuthorInfo)` in both directions.

### InsuranceCover

Derived `cover_status` (`§9.8`, `H7`, `C§5.5`). No source stores "is insured".
`:asof` is a **parameter**, never `now()` inside the view, so a verdict is
reproducible for the moment the vehicle was sighted.

```sql
InsuranceCover := SELECT canon_vrn(p.vehicle_regn) AS vrn,
                         p.policy_no,
                         i.insurer_name,
                         p.cover_type,
                         to_date(p.start_dt,'DD-MM-YYYY') AS valid_from,
                         to_date(p.end_dt,'DD-MM-YYYY') AS valid_to,
                         CASE
                           WHEN p.pol_status <> 'A' THEN 'INACTIVE'
                           WHEN to_date(p.end_dt,'DD-MM-YYYY') < :asof THEN 'EXPIRED'
                           WHEN to_date(p.start_dt,'DD-MM-YYYY') > :asof THEN 'NOT_STARTED'
                           ELSE 'ACTIVE'
                         END AS cover_status
                  FROM   insurance.policy p
                  JOIN   insurance.insurer i ON i.insurer_code = p.insurer_code;
```

```
plan (single)
  fetch  insurance / relation=policy / predicates=[vehicle_regn = <inverted vrn>]
  fetch  insurance / relation=insurer / predicates=[(none)]  join=inner
  apply  MR-014 canon_vrn(vehicle_regn) -> vrn
  apply  MR-015 identity(policy_no) -> policy_no
  apply  MR-017 identity(insurer_name) -> insurer_name
  apply  MR-016 identity(cover_type) -> cover_type
  apply  MR-013 to_date(start_dt,'DD-MM-YYYY') -> valid_from
  apply  MR-012 to_date(end_dt,'DD-MM-YYYY') -> valid_to
  apply  MR-011 derive(cover_status, :asof)(pol_status) -> cover_status
-- parameters: :asof
```

`--show InsuranceCover --asof 2026-01-01` and `--asof 2026-09-01` leave the SQL
unchanged (the parameter is not substituted) and evaluate a 2026-06-01..2026-08-31
active policy to `NOT_STARTED` and `EXPIRED` respectively.

The limit of that claim, stated honestly: `pol_status` is *current* state. The
insurance source keeps no history of when a policy became cancelled, so a policy
cancelled today reads as cancelled for every historical `:asof`. `:asof`
reproduces the date arithmetic of a past verdict, not the source's past state.

### Legal

```sql
Legal := SELECT canon_vrn(f.registration_mark) AS vrn,
                f.fitness_valid_upto,
                f.puc_valid_upto,
                h.hp_active,
                h.financier_name AS financier
         FROM   rto.fitness f
         LEFT JOIN rto.hypothecation h ON h.registration_mark = f.registration_mark;
```

```
plan (single)
  fetch  rto / relation=fitness / predicates=[registration_mark = <inverted vrn>]
  fetch  rto / relation=hypothecation / predicates=[(none)]  join=left
  apply  MR-050 canon_vrn(registration_mark) -> vrn
  apply  MR-051 identity(fitness_valid_upto) -> fitness_valid_upto
  apply  MR-052 identity(puc_valid_upto) -> puc_valid_upto
  apply  MR-053 identity(hp_active) -> hp_active
  apply  MR-054 identity(financier_name) -> financier
```

### Adverse

Exactly `F30`'s `UNION ALL` shape (`§9.6`). Two `theft` relations, one global.
`to_date` is applied locally; composition `normalize(canon_vrn) ∘ identity` is
the CSV text → typed → canonical chain.

```sql
Adverse :=
SELECT canon_vrn(t.veh_reg_num) AS vrn, t.fir_no AS reference,
       'THEFT' AS kind, to_date(t.reported_on,'YYYY/MM/DD') AS occurred_on,
       t.police_station || ' / ' || t.recovery_status AS detail,
       t.recovery_status AS resolution
FROM   theft.theft_report t
UNION ALL
SELECT canon_vrn(s.veh_reg_num), s.cert_no,
       'SCRAPPAGE', to_date(s.scrapped_on,'YYYY/MM/DD'),
       s.facility_name,
       'OPEN'
FROM   theft.scrappage s;
```

```
plan (union)
  branch theft_report
  fetch  theft / relation=theft_report / predicates=[veh_reg_num = <inverted vrn>]
  apply  MR-055 normalize(canon_vrn) ∘ identity(veh_reg_num) -> vrn
  apply  MR-056 identity(fir_no) -> reference
  apply  MR-057 derive('THEFT') -> kind
  apply  MR-058 to_date(reported_on,'YYYY/MM/DD') -> occurred_on
  apply  MR-059 concat(sep=' / ')(police_station) -> detail
  apply  MR-030 identity(recovery_status) -> resolution
  branch scrappage
  fetch  theft / relation=scrappage / predicates=[veh_reg_num = <inverted vrn>]
  apply  MR-060 normalize(canon_vrn) ∘ identity(veh_reg_num) -> vrn
  apply  MR-061 identity(cert_no) -> reference
  apply  MR-062 derive('SCRAPPAGE') -> kind
  apply  MR-063 to_date(scrapped_on,'YYYY/MM/DD') -> occurred_on
  apply  MR-064 identity(facility_name) -> detail
  apply  MR-065 derive('OPEN') -> resolution
```

### Enforcement

```sql
Enforcement := SELECT canon_vrn(e.vehicle_id) AS vrn,
                      e.case_ref,
                      to_date(e.opened_on,'DD/MM/YYYY') AS opened_on,
                      e.category, e.severity,
                      e.status AS case_status
               FROM   morth.enforcement_case e;
```

```
plan (single)
  fetch  morth / relation=enforcement_case / predicates=[vehicle_id = <inverted vrn>]
  apply  MR-066 canon_vrn(vehicle_id) -> vrn
  apply  MR-067 identity(case_ref) -> case_ref
  apply  MR-068 to_date(opened_on,'DD/MM/YYYY') -> opened_on
  apply  MR-069 identity(category) -> category
  apply  MR-070 identity(severity) -> severity
  apply  MR-071 identity(status) -> case_status
```

`morth.status` maps here, to `Enforcement.case_status`, and not to
`Adverse.resolution` or `InsuranceCover.cover_status`. That is the `H13`
rejection from matching, compiled as a mapping that does the right thing.

## What an examiner can check

Every command below was run on this box before being written down. From `app/`:

1. `uv run python -m src.match.report`. Precision **1.000**, recall **0.667**, the
   ablation table, the `Vehicle.vrn` group with all five shared-key members
   proposed, and the rejected `theft.recovery_status ↔ insurance.pol_status`
   pair with its reason.
2. Open this file. The weights `w_L = 0.45`, `w_S = 0.20`, `w_I = 0.35` equal
   `config/matcher.toml`.
3. Find the rejected `status` false friends. `morth.enforcement_case.status →
   Adverse.resolution` at Wsim 0.946 is rejected with the `H13` blocklist
   reason, not because the score was low.
4. `uv run python -m src.mapping.compile --show Adverse`. The SQL contains
   `UNION ALL` across `theft_report` and `scrappage`; the plan has two branches
   and a composed `canon_vrn`.
5. `uv run python -m src.mapping.compile --show Vehicle`. The SQL selects from
   `rto.registration` only.
6. `--show InsuranceCover --asof 2026-01-01` and again with `2026-09-01`. The
   `cover_status` expression still reads `:asof`; the example evaluation
   changes.
7. The `§9.2` table in this file has Lossy = No on every row, including `rto`.

Plate values in every sample are from the reserved `ZZ` test block. `ZZ` is not
a MoRTH-issued state code, so no example here can name a real vehicle.
