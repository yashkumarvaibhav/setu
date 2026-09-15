#  Improvements — Part A

**CSE656 Information Integration and Applications · Project 1 · Part A**
**Date of record:** 16 September 2026

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

---

## 1. Purpose and scope

This document records nine defects identified during a systematic stress test of the
Part A deliverable against the project brief, and the Improvement applied to each. The
stress test exercised the running system rather than the source alone: all seven
services and both database engines were provisioned, seeded and queried, and each
claim made in the report was tested against live behaviour.

Each entry below states the defect, the Improvement, and the justification for the
approach taken. Reproduction commands and expected output are held separately in
[`docs/09-verification.md`](docs/09-verification.md); this document explains the
reasoning, and is intended to be read alongside the eight rubric files in
[`docs/`](docs/README.md).

The defects are ordered by the severity of their consequence for evaluation, not by
the effort required to correct them.

---

## 2. Summary of changes

| # | Defect | Consequence if unremediated | Status |
|---|---|---|---|
| 1 | Cold installation could not answer any query | Demonstration failure | Resolved |
| 2 | Published setup instructions were incomplete | Demonstration failure | Resolved |
| 3 | Stale evidence could produce a wrongful enforcement case | Contradicted innovation claim 1 | Resolved |
| 4 | Identity-resolution subsystem was unreachable | Rubric item 5 under-demonstrated | Resolved |
| 5 | Mediator write endpoints were unauthenticated | Unauthorised state change | Resolved |
| 6 | Mapping completeness was permanently misreported | Reviewer could not confirm completion | Resolved |
| 7 | Malformed input produced HTTP 500 | Contradicted the `§14.2` distinction | Resolved |
| 8 | Ablation result stated without a decision | Rubric item 5 argument incomplete | Resolved |
| 9 | Brief §9 left unpopulated | Non-compliance with the brief | Resolved |

---

## 3. Defects and Improvement

### 3.1 A cold installation could not answer any query

**Defect.** Following the documented installation sequence produced a system that
returned an error for every lookup. The cause is the `§8.3` review gate: only
correspondences in the `ACCEPTED` state compile into mappings, and a fresh
installation holds none. Every one of the seven global relations therefore failed to
compile, and the mediator refused all queries.

Reaching an operable state required 127 individual review actions through the browser.
One required correspondence — `MR-064`, pairing `theft.scrappage.facility_name` onto
`Adverse.detail` — was unreachable by acceptance at all, because the matcher proposes
that source attribute only against `Owner.owner_name`. It could be obtained solely by
re-targeting an existing proposal, a step documented nowhere.

**Improvement.** A new management command, `bin/setu baseline`, restores the
correspondence baseline in approximately four seconds.

While this work was in progress a parallel change on `main` (SETU-0056) introduced
`restore_demo_mapping_baseline` in [`src/mediator/demo.py`](src/mediator/demo.py),
which solves the same problem behind the GUI's demo control. That implementation is
retained as the single implementation and the command delegates to it; the
independent one written here was discarded. The command remains necessary because the
GUI control is reachable only after `up` has succeeded and an operator has signed in,
whereas the documented installation sequence must work before either is true.

**Justification.** The command must not become a means of circumventing the review
gate that `§8.3` exists to enforce. Three properties constrain it:

1. It accepts only pairings that a declared GAV rule already names. It draws its work
   list from `GAV_VIEWS` and therefore cannot enlarge the mapping beyond the design.
2. It attributes every row to the actor `committed-demo-baseline` rather than to a
   person, so the correspondence ledger continues to distinguish a shipped baseline
   from a reviewer's own decision.
3. It modifies no other review state. The matcher's rejections, its `needs_review`
   band and all scores remain exactly as produced.
4. It refuses rather than inventing. Where a published pairing has no review evidence
   at all, it raises `DemoBaselineError` instead of fabricating a correspondence.

The third property is verifiable after installation: the review screen continues to
show 317 rejected pairs, including the three `H13` false friends, against 52 accepted.
The demonstration that the matcher is capable of refusal — which `§8.3` identifies as
the substance of the exercise — is preserved intact.

### 3.2 Published setup instructions were incomplete

**Defect.** Both [`README.md`](README.md) and the walkthrough in
[`docs/08-gui-demo.md`](docs/08-gui-demo.md) specified a four-command installation that
did not produce a working system, for the reason given in §3.1. Separately, the command
that populates the enforcement dashboard's count table was absent from both, with the
result that screen S5 would present as empty.

**Improvements.** Both documents now specify the complete sequence and explain the
purpose of each addition:

```sh
uv sync
bin/setu configure
bin/setu provision
bin/setu seed
bin/setu baseline
bin/setu up
uv run python -m src.mediator.matview --rebuild
```

The `matview` rebuild requires approximately two minutes and produces 2,028 rows.

### 3.3 Stale evidence could produce a wrongful enforcement case

**Defect.** This is the most consequential defect identified, because it contradicts
the innovation claim on which the project's argument rests.

When a verdict-critical source is silent, the verdict engine correctly returns
`INSUFFICIENT_EVIDENCE` and `apply_stp` correctly declines to file automatically,
placing the vehicle in the review queue instead. Both behaviours are sound.

The queue entry, however, retains the evidence envelope captured at that moment,
including a null insurance record. `file_queued` operated on that stored envelope
without re-evaluation, and `_category_from_item` assigned the fall-through category
`UNINSURED` to any verdict other than `STOLEN_OR_SCRAPPED`. A queue entry created while
the insurance registry was unavailable could therefore be filed as an `UNINSURED`
enforcement case after that registry had returned and disclosed a live policy.

This was confirmed against the running system: a MoRTH case of category `UNINSURED` was
filed for `ZZ0AAA0001`, a vehicle whose current verdict was `INSURED`. Innovation
claim 1 states that the separation of "the source said no" from "the source said
nothing" is what prevents a network timeout from becoming a fine. In the human filing
path, it did not.

**Improvements.** `FILEABLE_VERDICTS` in [`src/mediator/stp.py`](src/mediator/stp.py)
restricts filing to `UNINSURED`, `EXPIRED` and `STOLEN_OR_SCRAPPED`. Any other verdict
is refused with a message directing the operator to re-open the vehicle and file from a
current verdict.

**Justification.** `decide_action` declines to auto-file for two materially different
reasons, and the distinction determines what a reviewer may properly overrule. Where it
declines `UNINSURED` for falling below a confidence threshold, it is expressing
uncertainty that warrants human judgement; the review queue exists for precisely that
case, and a reviewer may overrule it. Where it declines `INSUFFICIENT_EVIDENCE`, the
evidence supports no verdict at all, and no degree of reviewer conviction supplies the
missing evidence. The appropriate remedy is re-examination, not authorisation.

### 3.4 The identity-resolution subsystem was unreachable

**Defect.** The `§12.1` stage-one identity resolution described in the report —
candidate blocking against the identity anchor, ranking by OCR confusion distance, and
corroboration against independent sighting evidence — was fully implemented and
covered by tests, but was never invoked by the running system. `resolve_and_fetch` and
`resolve_against_rto` had no callers anywhere in `src/`. The live path called
`resolve_identity(fusion.vrn)` without candidates, which admits only the exact path.

The practical consequence was that `H12`, listed in the heterogeneity inventory as a
designed conflict, could not be demonstrated: a query on an OCR-damaged plate raised an
uncaught `NeedsIdentityResolution` and returned HTTP 500. The wrapper `/candidates`
endpoints were serving correctly and were never called.

**Improvement.** `lookup_vehicle` now routes any plate that does not invert exactly
through stage one before planning. `evaluate_query` accepts an optional `identity`
argument so that the resolution which actually identified the vehicle is the one
recorded in the evidence envelope, rather than a retrospective exact-path
reconstruction. Sighting evidence is accepted on `/lookup` as the optional `body_type`
and `jurisdiction` parameters, representing what the camera observed in addition to the
characters.

**Resulting behaviour.** For the damaged plate `ZZOAOI15O8`, which differs from
`ZZ0AOI1508` by two OCR-plausible substitutions at a confusion distance of 0.6:

| Query | Outcome |
|---|---|
| `vrn=ZZOAOI15O8` | `UNRESOLVED` — a unique candidate is identified and explicitly not accepted, for want of corroboration |
| `vrn=ZZOAOI15O8&body_type=TRUCK` | `RESOLVED` to `ZZ0AOI1508`; verdict `INSURED` |
| `vrn=ZZOAOI15O8&jurisdiction=ZZ0A` | `RESOLVED` on the alternative corroborating signal |

**Justification.** The refusal in the first row is the substance of the demonstration
rather than a limitation of it. Proximity in edit distance is not identity, and the
system declines to treat it as such. Corroboration by an attribute the camera observed
independently of the characters — body type against vehicle class, or jurisdiction
against issuing office — is what converts a candidate into an identification. This is
the distinction between entity resolution and conjecture, and it is now observable.

### 3.5 Mediator write endpoints were unauthenticated

**Defect.** The GUI enforces operator authentication, but the mediator is a separate
process listening on its own port and enforced none. All state-changing endpoints,
including `POST /stp/file`, were reachable without credentials. Any local process could
therefore file an enforcement case.

**Improvement.** Mutating endpoints now require the header `X-Setu-Token`. The token is
derived, not stored: `HMAC-SHA256(GUI_OPERATOR_SECRET, "setu-mediator-api-v1")`,
implemented in [`src/common/apitoken.py`](src/common/apitoken.py). The GUI supplies it
automatically. Read endpoints remain open.

**Justification.** Three decisions warrant statement. First, reads are left open
deliberately: they are bound to loopback, and the trace, queue and review screens are
the demonstration itself, so gating them would impose cost without benefit. Writes
alter what the Ministry holds and are treated differently. Second, the token is derived
from the existing operator secret rather than introduced as a new configuration key, so
installations that have already run `configure` acquire the control without
reconfiguration and no second secret must be kept in step. Third, it is derived under a
fixed purpose label rather than reused directly, which provides key separation:
possession of the API token discloses nothing about the cookie-signing key.

### 3.6 Mapping completeness was permanently misreported

**Defect.** `CorrespondenceStore.completeness` enumerated every attribute of the
mediated schema and required an accepted correspondence for each. It did not account
for rules carrying `requires_accepted=False`. `Adverse.kind` is supplied by `MR-057`
and `MR-062` as a constant determined by the branch a row arrived on, and has no source
attribute and no pairing key. It was therefore reported as unmapped irrespective of any
reviewer action, and the review screen could never indicate completion.

**Improvement.** `STRUCTURAL_ATTRIBUTES` in
[`src/match/global_schema.py`](src/match/global_schema.py) declares the exemption, and
`completeness` honours it. The report now returns `complete: true` with zero unmapped
attributes.

**Justification.** The compile gate in `_satisfied` was always correct; only the
reporting function was in error, and the two had diverged. Because `match` may not
import `mapping` — the dependency runs the other way — the set is declared in the
schema layer rather than computed from the rules. A test in
[`tests/mapping/test_compile.py`](tests/mapping/test_compile.py) recomputes it from
`GAV_VIEWS` and asserts equality, so the declaration cannot drift from the rules it
describes.

### 3.7 Malformed input produced HTTP 500

**Defect.** `NeedsIdentityResolution` is a designed control-flow signal whose message
directs the caller to stage-one resolution. It escaped `/lookup` uncaught and surfaced
as HTTP 500, which asserts a server fault where none had occurred.

This is of particular consequence for this project. The `§14.2` commitment is that
distinct categories of negative answer are never conflated. Reporting invalid input as
an internal failure is an instance of exactly the conflation the design undertakes to
avoid.

**Improvement.** An exception handler returns HTTP 400 with `"kind": "malformed"`.

**Resulting behaviour.** Two mechanisms now apply, and the distinction is worth
recording. On `/lookup`, the malformed path is largely no longer reached: the
Improvement in §3.4 routes non-exact plates through stage one, which answers
`not_found` where the anchor responded without a match, or `unavailable` where the
anchor was silent. On `/trace`, which has no identity stage, a plate that will not
invert returns HTTP 400. Across 22 combinations of endpoint and hostile or malformed
input, no HTTP 500 was observed.

No injection attempt succeeded at any point. The sources are parameterised throughout,
and the `rto` store reported its full 500 registrations after the sweep. The defect was
confined to the status code and its implied meaning.

### 3.8 The ablation result was stated without a decision

**Defect.** [`docs/05-matching-mapping.md`](docs/05-matching-mapping.md) reports that
the lexical signal alone achieves higher recall (0.714) than the three-signal hybrid
(0.667) at identical precision (1.000). The document explained the mechanism by which
this arises but did not state the decision it implies, leaving the obvious examination
question unanswered.

**Improvement.** A justification has been added, argued in the terms of the project's
own value ranking.

**Summary of the argument.** The measure is not decisive on its own, because recall
here counts what the matcher proposes unprompted. The four correspondences the hybrid
forgoes are not discarded: they enter `needs_review`, where a reviewer sees them beside
their scores and accepts them. Precision is unchanged, so no correctness is purchased
by removing the additional signals. What removal would cost is the two `morth`
shared-key correspondences the hybrid uniquely proposes, which the lexical signal
would never raise. Exchanging four correspondences that arrive one screen later for two
that would not arrive at all is the trade `§1.3` ranks as trust over completeness: a
reviewer may correct an under-proposal, and cannot correct a correspondence never
surfaced.

### 3.9 Section 9 of the brief was left unpopulated

**Defect.** The brief requires that its §9 record the implementation as built. It
remained the supplied template.

**Improvement.** [`PROJECT_CONTEXT.md`](PROJECT_CONTEXT.md) §9 now records the
technology stack, the location and engine of each of the five stores, the mediated
schema, the shared key and its normalisation, the cold-start sequence, and the elements
of Part A that Part B is intended to extend.

---

## 4. Verification

The three verification gates were run to completion after all changes.

| Gate | Before | After |
|---|---|---|
| `pytest` | 1,147 passed | **1,170 passed** |
| `ruff check .` | clean | clean |
| `mypy src` (strict) | clean, 130 files | clean, 132 files |

Twenty-three tests were added, covering the refusal to file unsupported verdicts, the
three outcomes of stage-one resolution, the write-authentication boundary in both
directions, and the properties constraining the baseline installer.

The five fixture verdicts published in [`docs/08-gui-demo.md`](docs/08-gui-demo.md)
were re-confirmed from a cold installation:

| Fixture | Plate | Verdict |
|---|---|---|
| `FIXTURE_CLEAN_INSURED` | `ZZ0AAA0001` | `INSURED` |
| `FIXTURE_NEVER_INSURED` | `ZZ0AAA0004` | `UNINSURED` |
| `FIXTURE_SCRAPPED_STILL_SIGHTED` | `ZZ0AAA0009` | `STOLEN_OR_SCRAPPED` |
| `FIXTURE_OVERLAPPING_POLICIES` | `ZZ0AAA0010` | `INSURED` |
| `FIXTURE_STOLEN_RECOVERED` | `ZZ0AAA0006` | `INSURED` |

The matcher metrics are unchanged at precision 1.000 and recall 0.667 against the
60-pair gold set, with the three `H13` false friends rejected. All thirteen
heterogeneity rows continue to resolve against the live stores. Queries Q1 through Q4
decompose as documented. The enforcement dashboard reports 792 uninsured sightings
across 4,000 sightings in a 60-day window.

Reproduction commands for each item are given in
[`docs/09-verification.md`](docs/09-verification.md).

---

## 5. Operational notes

1. **The operator credential on the present installation is provisional.** It was
   created during testing as `operator` with a known password. To replace it, remove
   `.env`, run `bin/setu configure`, and run `bin/setu provision` again, as the
   database credentials are regenerated with it.

2. **`uv` is not installed on the present machine.** A virtual environment was
   constructed with `pip` at `.venv`, and all tooling operates correctly from it.
   Either install `uv` before evaluation or invoke `.venv/bin/python` directly.

3. **Re-seeding is non-destructive to the review state.** `bin/setu seed` preserves the
   accepted correspondence set; only removal of `var/correspondences` discards it, and
   `bin/setu baseline` restores it.

4. **No change has been committed.** Fifteen files are modified and seven are new.
   The working tree should be reviewed before committing.

---

## 6. Matters not addressed

Two observations arising from the stress test were recorded but deliberately not
acted upon, and are noted here for completeness.

**Throughput.** The mediator sustains approximately 7.5 queries per second, with
median latency rising from 297 ms at one concurrent request to 2.4 s at twenty. No
request failed at any concurrency tested. Horizontal scale is an explicit non-goal of
Part A (`§1`), and the observed figures are consistent with the single-mediator design;
no Improvement was therefore undertaken.

**Gold-set independence.** Precision and recall are measured against a gold set
labelled by the team. `docs/05-matching-mapping.md` already states this limitation
plainly. It is a property of the evaluation method rather than a defect in the system,
and correcting it would require an independently labelled set.
