# Final-main local rehearsal results

**Local runtime rehearsal passed. Physical four-laptop acceptance is pending.**
Use the [cold team runbook](rehearsal.md) and command cards for
[Yash](laptops/yash.md), [Pinaksh](laptops/pinaksh.md), [Harsha](laptops/harsha.md)
and [Priyanshu](laptops/priyanshu.md). The [machine receipt](rehearsal/results.json)
contains individual mutation cells, current native evidence, OCR output, audits,
cornerstones, conflicts and restart checks. Full-gate, cold-command and exact
native-restoration receipts are finalized below.

## Tested code and boundaries

The finished integrated baseline was `e7a15fb`. Product runtime changes in this
rehearsal are only two CSS grid-containment declarations in `173cd41`; matching,
cleansing, source stores, deployment, dependencies, frozen settings and Part A
schema-matcher weights are unchanged. The [rendered regression](rehearsal/layout-regression.md)
shows the demonstrated defect and both-theme repair. The existing 108-route GUI
matrix, keyboard/reset/unknown-write/completeness evidence is reused for unchanged
surfaces; it was not needlessly repeated. `stored-correction-dark-390.png` is an
initial **failing-width** capture, not an after-fix claim.

All mutation work used disposable `setu-rehearsal-0073` containers/volumes and real
PostgreSQL, MariaDB, two SQLite stores and JSON documents. Main had no database
credentials; independent scoped keys and wrong-source refusal passed. SQL networks
were separate, SQL/mediator unpublished, and test-driver ports stayed in the existing
loopback Setu band. This is local Linux/x86-64 integration, not four physical laptops.
GUI matrix requests used actual authenticated CSRF review/save forms over HTTP;
30 complete browser-click sequences are not claimed.

Host: uv 0.12.15, Python 3.12.3, Docker 29.8.2, Compose v5.6.0.
Image: Python 3.12.15, Tesseract 5.3.0, OpenCV 4.12.0, Pillow 11.3.0.
The runtime-image ID and cold-start commands/timings are in the cold receipt.

## Frozen benchmark, no retune

Executed:

```sh
uv run python tools/match_benchmark.py reproduce --out /tmp/setu0073-match-repro
```

**All four deterministic comparisons identical:** validation, selection, test and
dense reports (timings excluded). Reproduction reused committed raw OCR hypotheses;
local OCR was independently exercised live below. It did not reopen test selection
or rewrite the frozen reports/configuration. References:

- [Frozen selection](../../benchmarks/part-b/match-v1/selection.json),
  [held-out report](../../benchmarks/part-b/match-v1/test.json),
  [dense report](../../benchmarks/part-b/match-v1/dense.json),
  [explained benchmark](benchmark.md), [GUI report](match-evidence.json).
- [Matcher config](../../config/record-matcher.toml), file SHA-256
  `e120bac71bcffb498dc10a9c9aef100547cf75b7afbb44cfab1270c3f58f365a`.
- Frozen selection file SHA-256
  `79ff304cdae75059a91bd80e2b9ec5139ba375dad4ebcf7dd5d4959aa25c9bd6`.
- Runtime version `setu-0068-mix3-1`: 0.4 OCR-weighted edit + 0.3 Jaro-Winkler +
  0.3 padded-bigram Dice, similarity at least 0.8. Validation primary F1 0.948;
  held-out forward/reverse F1 0.946/0.934, primary 0.940. It is not uniquely better
  than every alternative on test; the frozen validation choice stands.

## Mutation and current-data results

**30/30 passed:** every combination of five sources × GUI-form/direct ×
Insert/Modify/Delete, both directions on every cell. Total observed cell time
223.008 s (includes mutation, source reads and both searches, under concurrent
benchmark load; not an isolated performance benchmark).

- ANPR, insurance, RTO, theft and MoRTH each passed all six cells.
- Changes appeared in native current values/hashes and completeness metadata;
  all five equal-row-count edits passed. Direct MoRTH replacement also retained
  file byte size. All source projection baselines were restored.
- Every source's cleansing scan observed Insert/Modify/Delete digests immediately;
  request-local TF-IDF changed on equal-count edits. Five stale Save and five
  direct-edit Undo attempts returned 409 without overwriting the later value.
- Fifteen ordinary CRUD inverses passed. After the cutoff, manual row/audit
  readback proved ANPR's three inverses had already completed; those writes were
  not repeated. The other four sources' inverses were then completed.

### Newly chosen evaluator-style record

Chosen during this execution with system randomness, without a fixture ID, truth
lookup or expected-match list: **`ZZ9QLU2462`**, ANPR read **`24431009`**.
Entered through reviewed GUI forms:

- RTO registration: make `TATA`, model `NEXON`, colour `BLUE`, owner FK `1`,
  date `2026-01-01`, chassis/engine `REHEARSAL-C08D4CF7`.
- ANPR read: plate `ZZ9QLU2462`, camera FK `CAM-628F80F256E8F9`, capture
  `2026-10-19T00:00:00Z`, confidence `0.87`. No image was fabricated for this read.
- Value-only edits: RTO colour **BLUE → GOLD**, ANPR confidence **0.87 → 0.73**,
  unchanged row counts. Both directions recorded actual entered native values and
  current model/colour; cleansing observed each source's committed digest.
- Delete: both native keys absent in both directions and current cleansing snapshots;
  both complete source baselines restored. Other approximate matches were allowed.
  Full raw observations are retained in `results.json` under `unpredictable`.

## Inputs, provenance and latency

On final GUI/API paths: typed noise, stored synthetic image, uploaded synthetic full
photos, multiple hypotheses/regions and a separate reasoned manual correction all ran.
The browser showed registered vehicles before unresolved records, source states,
native locators, transforms, snapshot digests and raw hypotheses beside correction
actor/time/reason. Search/correction alone did not edit an ANPR record.

Single live GUI-HTTP observations (descriptive, not an SLA): clean `ZZ0ABA0060`
9 candidates / 2.112 s; noisy `ZZOABA006O` 4 / 1.587 s; dense hard-neighbour block
`ZZ0AAA0001` 153 / 17.246 s; no-match `ZZ9QQQ9999` 0 / 1.524 s. The actual held-out
close-negative pairs are included in the identical frozen benchmark, rather than
being inferred correct merely from a dense candidate count.

Stored `900060` OCR retained six variants. Uploaded full-photo fixtures: `white.png`
6 hypotheses / 1.941 s; `two-plates.png` 12 / 3.225 s with both regions;
`rotated-blurred.png` 6 / 1.816 s; `no-plate.png` `no_region`, zero hypotheses /
0.510 s. A separate browser two-plate attempt under load exposed the time budget
(4.988 s, ten calls, partial output); its regions and contradictory reads remained
visible. OCR is bounded and fallible; crop/manual correction is a fallback, not an
accuracy guarantee. No real photograph was supplied or tested.

Unchanged quiet SETU-0071 n=3 GUI medians are reused: noisy 1.576 s, dense 15.373 s;
[the original transport evidence](deployment-evidence.json) retains 153 dense
candidates, 151 RTO anchors and 255565 links, approximately 16.255 MB decoded /
1.592 MB gzip. No result/evidence cut or retune was made. A 10 Mbit/s / 40 ms model
is a model, not physical Wi-Fi. Avoid overlapping tests/builds when measuring speed.

## Cleansing, knowledge, conflicts and restart

Nested model `GT` cases returned `GRAND TOURER` for `TESTMAKE_A` and `GRAN TOURISMO`
for `TESTMAKE_B`, with except/else traces. A new `BLU_EVAL` exception was checked
against **14/14** colour cornerstones and published as **version 2 / colour-R14**.
Publication left the source row unchanged. Its initial reviewed source edit was Undone.

Reviewed plate/model/colour Apply actually committed ANPR audits **18 and 19**:
`ZZOABA006O→ZZ0ABA0060`, `TST MODEL→TEST MODEL`, `BLU→BLUE`. Row/audit readback confirmed
all three. Undo restored both exact before-images and the complete projection digest,
including all other rows. A final targeted pass also observed the published R14
rule on live `BLU_EVAL`, then both search directions and cleansing immediately after
three-field Apply and again after Undo, with the entire baseline restored.
Two driver continuation errors were excluded as passing
stage runs; committed actions were read back and compensated once, never resubmitted.
These were rehearsal-driver errors, not product write failures.

Restart/forced recreation preserved rows/cases, images, audit history, source/main
keys, mappings and rules, including newly acquired version 2 and completed inverse
audits. Stale Undo **after restart** returned 409 and retained the later direct value
`ZZ9PBA9971`; explicit probe cleanup restored baseline. Over 4200 retained asset/private
files were compared (exact count in the receipt).

Insurance outage/recovery passed. A bootstrapped `/vehicle/ZZ0ABA0060` showed
**Insufficient evidence**, no MoRTH case from silence, then recovered without
reattachment. Answered-empty theft stayed distinct from outage. A 10001-row theft
projection returned 10000 with explicit `row_cap`, incomplete results in both
directions and partial scoring coverage; exact baseline restored.

Dropped acknowledgement after a real committed write: HTTP 502 **Write outcome
unknown**, exactly one source write, explicit current-row/audit readback, then a
compensating Undo. No automatic resend. MoRTH append failure: HTTP 503 **Record changed;
audit failed — reload and inspect**, changed document, no new audit, no automatic
Undo. The disposable test document was inspected and cleaned manually. Atomic file
replacement plus later audit append is not crash-atomic data-and-audit or exactly-once.

Remaining cleansing limits are retained from the unchanged
[measured coverage report](cleansing-coverage.md): 235 correct repairs, zero false
corrections, 164 residual truth fields across 24098 scored fields; unsupported plate
evidence, missing context, conflicts and eight undetected canonical body values remain.
This session's three-field Apply/Undo is a rehearsal, not a new corpus-wide accuracy run.
No approximate candidate establishes identity, merges records or files a case.

## Final delivery checks

The [cold-command receipt](rehearsal/cold-commands.json) records **36 successful
commands**, including main-first fresh startup, every role block, all five owning
write-key commands, all five insert-only installs (each inserted zero rows on the
populated volumes), and the common `down` / `git pull --ff-only` / build / start
preface. That preface preserved all five projection digests/audits and **4213**
asset/private/SQL-secret file hashes. Disposable containers were stopped; volumes
remain for inspection. Initial clone objects came from the local finished repository
with its existing GitHub origin; the receipt records that fetch explicitly. This
local trial does not test teammates' GitHub authentication or network access.
Historical unupgraded Part A-image migration evidence is reused from unchanged
SETU-0071; this run executes the literal upgrade commands on populated final stores.

Observed first-start waits: main **6.575 s**; main + ANPR + theft **80.859 s**;
insurance **37.612 s**; RTO **16.848 s**; MoRTH **12.151 s**. These include actual
initialization/image generation under concurrent test load, with cached base images;
they are not build-time or physical-platform guarantees. Cold delivery image:
`sha256:30abdbe672db9a2a250849b3f9fa71e989856f759a6db76edb3a50dc5e598927`.

The [final complete gate](rehearsal/full-gate.json), on code `6351937`, passed:
**1702 tests / 902.01 s** (CLI wall 904.044 s), two existing deprecation warnings;
**Ruff passed** (0.053 s), **mypy passed / 202 source files** (12.285 s).
All three exits are zero. The 251-file runtime/config digest is
`c0aa7c472dacad91974213dd9ee2e19066e0a840a265f2c93f69beef7027237e`.
Subsequent publication changes only documentation/receipts; code is identical to
the tested revision.

[ORIGINAL native restoration](rehearsal/restoration.json) passed: **4432 runtime
files/.env exact**, **five PostgreSQL COPY blocks**, **three MariaDB INSERT groups**;
normalized full project-database dumps also match (comments/dump nonce excluded).
The original source logins read **500 RTO registrations / 620 insurance policies**.
The four original private backup artifacts' hashes are unchanged. Existing edits,
cases, audits, assets, main knowledge and credentials are covered by those file/SQL
comparisons. Seven original applications remain stopped and the two original owned
SQL engine services are healthy, as before rehearsal. No original data was reseeded
as a restoration mechanism. Disposable test containers are stopped, volumes retained.

All authorized local work is complete. Physical four-laptop/OS/architecture/firewall/
Wi-Fi acceptance, actual peer reachability and evaluation-slot confirmation remain
with the team under the [literal runbook](rehearsal.md). No physical test or real-photo
result is claimed. Git delivery and relay close-out are recorded in coordination.

The first concurrent full gate is excluded: 1701 passed, one foreign-container
preservation test failed in 1106.60 s because the rehearsal driver removed its own
containers during that inventory assertion. No product or guard was weakened.
The final complete gate is run with Docker lifecycle work stopped.
