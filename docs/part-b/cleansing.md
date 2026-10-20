# Cleansing, source Apply, audit and Undo — SETU-0069 / SETU-0070

Current vocabulary, conservative coverage rules, evaluator cases and the new measurement
are documented in [SETU-0074 coverage](cleansing-coverage.md). The v1/v2 rule layouts and
quality tables below retain the historical baseline; current rule IDs and counts are
shown by `/cleanse`.

`/cleanse` scans current ANPR, RTO and insurance records (a full scan also theft and
MoRTH plates), explains anomalies and
previews source corrections. ANPR holds plates and observed make/model/colour/body;
RTO holds registration plates and make/model/colour; insurance holds policy plates.
No insurance model or colour is invented. A preview, search or rule publication never
changes a registry. **Apply correction** explicitly writes one owning source row,
and **Undo change** performs a conflict-checked, audited inverse.

## Live scan and Apply

1. Open `http://127.0.0.1:7200/cleanse`. Choose **Scan all five registries** or
   **One ANPR read**, clear optional typed/OCR selections and click **Preview corrections**.
2. Read the detected anomaly/missing-value count, per-source outcomes and field counts.
   Every unresolved, missing or conflicting value stays listed. A dead or capped source
   displays incomplete coverage; zero returned rows cannot establish a clean dataset.
3. Plate repairs re-read the immutable stored ANPR image locally. At most eight distinct
   images are read on one scan page. Deferred checks remain **Unresolved anomaly**;
   use page starts `0`, `8`, `16`, ... or select one read. This is bounded image work,
   not a saved candidate set. Every scan fetches current wrapper projections again.
4. Expand **Stored image and independent identity witnesses** and **RDR path**.
   A confident plate proposal needs an OCR reading that agrees with a unique RTO plate
   and non-conflicting independent descriptive context. RTO key repair additionally
   needs a matching independent insurance policy. The hand-set plate tree is
   `plate-repair-1`, separate from the existing descriptive RDR knowledge and Part A
   schema matcher. The raw OCR alternatives, image SHA/reference, context records,
   hashes, rule path and dictionary/config digests travel into the source audit.
5. Click **Review all confident proposals (up to 100 rows)**. Review before-values and
   the proposed fields. Multiple fields within a row are one transaction. Enter a reason,
   confirm the before/after and click **Apply correction**.
6. Read each row's **applied**, **conflict** or **unknown** outcome separately. Sources
   never claim distributed all-or-nothing success. Earlier corrections can legitimately
   invalidate later witness-dependent proposals: re-scan, review the new evidence and act
   explicitly. No automatic mutation retry runs.
7. Re-scan to see the new count and remaining unresolved rows. **Refresh forward search**
   and **Refresh reverse search** read committed current records immediately. No restart,
   seed, TTL, count refresh or index rebuild is needed.

Typed/OCR-selected and draft previews retain 0069's explanatory rule-acquisition path.
Clear those optional selections to produce the stored-image-backed scan for Apply.
A signed review protects the displayed target, hashes, values and evidence against form
changes; it is not a request ID, replay token, operation lookup or delivery guarantee.

## Audit and conditional Undo

Open `/audit`, choose ANPR, RTO, insurance, theft or MoRTH and inspect an entry. It shows exact before/after,
old/new locators, children, actor/reason/time, image/context evidence and rule versions.
Native history persists in the owning `source_edit_audit`, together with SQL/SQLite data
(for MoRTH, in `source_edit_audit.jsonl` beside its documents, appended after the rename).
The initial history list is bounded to 200 recent entries; older entries remain accessible
by reference and through the record's `/data` history. Existing legacy `plate_edit_audit`
entries remain visible in the old ANPR history; this Undo surface targets native
`source_edit_audit` references used by the native editor and cleansing.

Enter an Undo reason, confirm and click **Undo change**. The source locks and compares the
current row, children and image metadata with the original audited after-image, checks
old-key absence and source-local FKs, then commits restored native values and a linked
inverse audit together. This includes supported RTO key changes and their children, and
insert/delete inverses. A later direct edit, new child, occupied key or constraint refuses
Undo without a partial restore. The expected conflict is **Undo conflict: record changed**.
Undo an entire multi-row rehearsal in reverse order: a later child correction must be
undone before its earlier parent audit can match exactly.

A timeout or lost response is **Write outcome unknown: reload the record before acting**.
It does not mean rollback. The console prevents another submission until current row and
ordinary audit have been read; a new explicit Review performs those reads. An active write
cannot be cleared by another Review. Re-read and preview afresh rather than resending.
An unavailable source never becomes an empty or successful write result.

Implementation: [`src/cleanse/`](../../src/cleanse/),
[`mediator/cleanse_apply.py`](../../src/mediator/cleanse_apply.py),
[`sources/editor.py`](../../src/sources/editor.py) and
[`gui/cleanse_view.py`](../../src/gui/cleanse_view.py). No new runtime dependency.
Theft and MoRTH joined Apply/Undo in SETU-0064 (below). MoRTH's file/audit gap is
documented in [editing.md](editing.md); no hidden recovery subsystem was added.

## Theft and MoRTH plate corrections — SETU-0064

A full scan (**Scan all five registries**) also reads theft (`theft_report`,
`scrappage`: `veh_reg_num`) and MoRTH (`enforcement_case`, `challan`: `vehicle_id`).
Single-read and single-registration scans stay on ANPR, RTO and insurance. These records
name a vehicle but hold no identity, so they get exactly the insurance policy rule
(`plate-R2`): the recorded plate must link to one unique RTO registration, a linked ANPR
read must have agreeing independent context, and that read's stored-image OCR must read
the RTO plate. Formatting-only differences (theft's lowercase) are never anomalies. The
proposed value keeps the registry's own spelling: compact lowercase for theft, compact
uppercase for MoRTH. Apply is one owning write per row (SQLite transaction for theft;
the locked document rename plus file audit for MoRTH), and **Undo change** on `/audit`
works for both. A later direct edit makes Undo answer **Undo conflict: record changed**.
A stopped theft or MoRTH wrapper makes its scan incomplete and an Apply **unknown**,
never applied. The 0070 measured results in this document cover ANPR, RTO and insurance; no
theft/MoRTH repair counts are claimed yet.

## Dictionaries and token features

[`config/cleanse/dictionaries.json`](../../config/cleanse/dictionaries.json), version
`cleanse-dict-2`, holds canonical values, aliases (`BLU→BLUE`, `GRAY→GREY`,
`TST MODEL→TEST MODEL`) and ambiguous abbreviations (`GT → GRAND TOURER | GRAN TOURISMO`)
for each field, plus `SWIFT` for the evaluator's `Swfit` example. Its SHA-256 digest travels in every proposal. A dictionary change needs a
new version and a main restart; rule exceptions never need either.

Values are normalized (uppercase; `_ - . / ,` become spaces; whitespace collapsed) and
covered greedily, left to right, by the **longest** dictionary phrase, so `TESTMAKE_A`
is the make `TESTMAKE_A`, not `TESTMAKE` plus residue `A`. The lookup state is one of
`missing`, `canonical`, `alias`, `ambiguous`, `multiple`, `partial` (some tokens
explained, residue kept: `BLU_EVAL` → `BLU` + `EVAL`), `fuzzy` or `unknown`. Only an
uncovered value is compared fuzzily, with the existing measure library:
`0.5 × Levenshtein + 0.5 × Jaro-Winkler` against every canonical and alias phrase,
minimum **0.70** and margin **0.05** over the next value. Case/separator-only
differences are clean, not anomalies.

## Witnesses

An ANPR observation's witness is the RTO registration nearest to its plate evidence;
an RTO registration's witnesses are the ANPR observations whose nearest registration it
is. The link uses the published OCR-weighted distance (record-matcher config) with the
existing lossless index. A witness link is stricter than a review candidate: distance
**≤ 1.0** and no other registration within **best + 1.0**. Otherwise the witness is
`no_link` or `ambiguous_link`. Context never selects a witness, so a witness cannot be
chosen because it agrees. Read 900060 (`ZZOABA006O`) links to `ZZ-0A-BA-0060` at 0.6,
with the nearest rival at 1.6. Only canonical/alias witness values speak for a field.

Plate evidence is the recorded `plate_text` by default. For one read, typed plate text
or OCR hypotheses read from the stored ANPR image replace it, and every proposal
carries that origin (`recorded`, `typed`, `ocr` with hypothesis/region/image hash).
**Images supply plate text only**: they link records and never observe make, model,
colour or body. A missing observation stays `missing` even when a witness exists.

## Ripple Down Rules

One single-classification tree per field (lecture W8, slides 24–32). A rule has a
conjunction of up to four menu conditions, a conclusion, an except (true) link and an
else (false) link. Inference remembers each satisfied rule's conclusion and tries its
except child; an unsatisfied rule hands over to its else child. When nothing deeper
fires, the most recent satisfied rule concludes. The root is the default
**"Unresolved anomaly: no change"**. Every visited rule, each condition with its actual
value(s) and the concluding rule are returned as the path.

Conditions come from a fixed menu ([`menu.py`](../../src/cleanse/menu.py)): 21
features (`value.*`, `lookup.*`, `context.make`, `witness.*`) and the operators
`equals, not_equals, in, is_missing, is_present, starts_with, has_token, at_least,
at_most, same_as, differs_from`. Conclusions are `keep`, `missing`, `unresolved`,
`conflict`, `propose_candidate`, `propose_witness` or `propose_value` (a dictionary
value only). Predicates are data compared by a dispatch table. There is no `eval`, no
user code, and no feature names a label, entity, split or expected value; unknown
features/operators are refused at parse time.

A new exception is attached where inference stopped for its cornerstone case. If the
walk ended on a satisfied rule it becomes that rule's except child, otherwise the last
tried rule's else child. Its conditions must hold for the case and it must change the
case's outcome. It stores the frozen case features, target key/content hash, expected
outcome, rationale, actor and time. **Check cornerstone cases** re-evaluates every
stored cornerstone with the candidate tree. **Publish** requires a passed check on the
same base version and tree digest, re-checks, and appends a version.

Seed knowledge v1 is acquired through the same `add_rule` path, one synthetic cornerstone
per rule (no benchmark label). Colour: R1 default → except R2 missing → else R3 clean
(→ except R4 conflicts with witness) → else R5 alias (→ except R6 alias contradicts the
witness) → else **R7 near spelling corroborated by the witness**. Model adds the
nested contextual exception: **R8** `GT` with a make → GRAND TOURER (cornerstone
TESTMAKE_A) → except **R9** make TESTMAKE_B → GRAN TOURISMO → else **R10** any other
make → unresolved. Make has R1–R5 and body R1–R3 (no body witness).

## State

Main owns `var/cleanse/knowledge.json`: append-only versions (each with complete trees,
dictionary version/digest and digest) and open drafts. Writes are atomic
(temp file, fsync, rename). Knowledge survives restart. An unreadable file is reported
(503) and **never reseeded**. Mediator routes: `POST /cleanse/preview`,
`GET /cleanse/knowledge`, `POST /cleanse/case`, `POST /cleanse/drafts`,
`POST /cleanse/drafts/{id}/check|publish|discard`. All require the operator token. A
draft can be previewed (`draft_id`) before publishing.

## Field-level validation report

`uv run python tools/cleanse_report.py --output docs/part-b/cleansing-validation.json`
runs seed v1 over the generated Part A + B corpus and scores **offline only** against
`benchmarks/part-b/v1/manifest.json`, validation split
([summary](cleansing-validation.json)). Test split untouched.

| Field | Clean values | Clean false positives | Clean flagged (conflict) | Noisy | Corrected | Wrong | Abstained |
|---|---:|---:|---:|---:|---:|---:|---:|
| colour | 110 | **0** | 2 | 40 | 28 | **0** | 12 (4 conflict, 4 missing, 4 unresolved) |
| model | 106 | **0** | 2 | 44 | 32 | **0** | 12 (4 conflict, 4 missing, 4 unresolved) |
| make | 142 | **0** | 2 | 8 | 0 | **0** | 8 (4 conflict, 4 missing) |
| body | 96 | **0** | 0 | 8 | 0 | **0** | 8 (4 missing, 4 kept: no RTO body witness) |

Abstentions are deliberate. Missing context stays unknown. Contradictory clean values
are flagged on both sides (the 2 clean flags are the correct RTO rows contradicted by
both ANPR reads). The 4 unresolved are RTO desk typos (`BULE`, `TSET MODEL`) whose ANPR
plates are damaged beyond the witness link bound. A wrong but canonical ANPR body has
no independent witness. All 17,500 unlabelled Part A values preview clean. The fuzzy
0.70 and the 1.0 link bound/margin were hand-set while looking at validation; they are
not tuned on test and are not a real-data accuracy claim. Full preview of ~18,600
values takes about 1 s locally.

## 0069 owner check (preview and rule acquisition)

1. Start main, ANPR and RTO with a Part B installation; attach both in **Sources**.
   Open `http://127.0.0.1:7200/cleanse` (also linked from the Find vehicles toolbar).
2. **One ANPR read** `900060` → **Preview corrections**. Colour `BLU` → `BLUE`, model
   `TST MODEL` → `TEST MODEL`, witness `RTO registration.colour [ZZ-0A-BA-0060] = BLUE`,
   approximate plate link 0.6 via recorded `ZZOABA006O`. Expand **RDR path**.
3. On the ANPR host, set an unseen value:

   ```bash
   docker compose -f compose.demo.yaml exec -T anpr python - <<'PY'
   from pathlib import Path
   from sources.settings import load_settings
   from sources.anpr.store import connect
   root = Path('/opt/setu')
   with connect(load_settings(root).anpr_file(root)) as conn:
       conn.execute("UPDATE observed_vehicle SET colour_seen='BLU_EVAL' WHERE read_id=900060")
   print('Committed synthetic ANPR context edit.')
   PY
   ```

4. Preview again: colour is **Unresolved anomaly** (partial: `BLU` + residue `EVAL`;
   witness RTO `BLUE`). Choose **Add rule exception for this case**. It reports that
   inference stopped at the current colour rule's else branch. Read the displayed
   placement: later dictionary/rule versions add nodes, so old numeric IDs are not
   instructions. Keep `lookup.state equals partial`,
   add `witness.source equals rto` and `witness.value same_as lookup.candidate`,
   conclusion **Propose the witness's dictionary value**, label and rationale →
   **Add rule exception**.
5. **Check cornerstone cases** → all existing cornerstones keep their outcomes →
   **Publish rule**. The current seed has 13 colour rules; its first added rule is
   `colour-R14`, and its check covers 14 colour cornerstones. Existing operator
   knowledge can have later IDs/counts/versions: use the actual displayed result.
   Preview again: proposed `BLUE`, recorded value still `BLU_EVAL`. No restart and
   no dictionary edit. Re-running step 3 with `UNKNOWN_COLOUR` previews unresolved.
6. A too-broad rule (`witness.value is_present` → propose witness) fails the check:
   `colour-R1`'s `UNKNOWN_COLOUR` cornerstone would become BLUE, so Publish stays disabled.
7. Stop RTO and preview: **RTO no response** and witness-dependent corrections are
   withheld. Restart main: the published knowledge version remains. Toggle both themes; Tab through
   the forms (shared focus ring). Restore the original colour `BLU` with step 3.

## 0070 owner check (source persistence and safe Undo)

1. Run `bin/setu status` and attach source write keys through **Sources** as documented
   in [editing.md](editing.md). On a fresh synthetic installation, the Part B demo includes
   read `900060` and its independent image/RTO witnesses. Existing volumes can use the
   [insert-only demo upgrade](data.md) on each owning laptop; it preserves differing
   existing rows and refuses key conflicts.
2. At `/data`, set ANPR `plate_reads` read `900060` to `ZZOABA006O`, and in
   `observed_vehicle` set `model_seen` to `TST MODEL` and `colour_seen` to `BLU`.
3. At `/cleanse`, choose **One ANPR read**, `900060`, and **Preview corrections** with
   optional typed/selected readings blank. Inspect image/RTO/context evidence. Review and
   explicitly **Apply correction**, reason `Part B rehearsal`. `/data` must contain
   `ZZ0ABA0060`, `TEST MODEL`, `BLUE`. Search both directions; the current values appear.
4. Follow each audit link. Inspect before/after and raw hypotheses. Undo the later
   observed-vehicle correction first, then its earlier plate-read correction. `/data`
   and both searches return the exact original noisy values and linked inverse audits.
5. Apply again, then change `colour_seen` to `RED` directly or at `/data`. The previous
   correction's Undo returns **Undo conflict: record changed**; `RED` remains stored.
6. Preview/review a repair, stop ANPR and Apply. See source unavailable/unknown, never
   success. Restart ANPR, read the current row and audit, then scan and review afresh.
7. Repeat with an RTO descriptive typo and an insurance policy plate. An RTO plate-key
   correction also needs a stored ANPR image, independent context and agreeing insurance;
   supported key changes and Undo preserve its fitness/hypothecation children.
8. Choose the three-source scan, apply its bounded confident rows and re-scan. Use every
   image page. Inspect the exact unresolved list, including missing values and conflicting
   or unrecognised strings. Do not claim the count covers undetectable canonical mistakes.

## Measured full-cleanse rehearsal

`tools/cleansing_rehearsal.py` is an explicit offline evaluation tool. Run it only on a
**disposable synthetic seeded installation**, with all three source write keys attached:

```bash
uv run python tools/cleansing_rehearsal.py --apply --undo \
  --output docs/part-b/cleansing-apply-results.json
```

It uses current authenticated HTTP scans/reviews/writes, assesses generator/manifest truth
only outside the product, lists every labelled residual (including missed detections),
and reverses successful source transactions before checking exact source projection
digests. [Raw full-cleanse results](cleansing-apply-results.json) retain changes, source
outcomes, false corrections, abstentions, residual locators and inverse references.

The original 0069 validation report above measures descriptive **proposals**, not applied
repairs. The full-cleanse report measures actual source writes and readback. Synthetic
results do not establish real-world accuracy. The raw scoring JSON and its expected
values are excluded from the role image; the public repository retains them for review. Wrong but dictionary-canonical values,
severe OCR damage, ambiguous links and missing independent context can remain unresolved
or undetected; none is silently declared repaired.


Measured on the full three-source synthetic installation (24,098 scored fields):

- **638 flagged → 419 flagged** after exhausting the confident proposals across every
  bounded image page. Flagged values include unknown identities and context review,
  so this is not a count of proven errors. Offline truth had **399 noisy fields → 180**.
- **219/219 changed fields correct; zero false corrections**, including zero clean
  fields changed incorrectly. This is 54.9% of the known noisy fields repaired.
- **163 owning transactions:** ANPR 128 (176 fields), RTO 8 (16 fields), insurance 27
  (27 fields). Fourteen stale-witness conflicts were reported individually; a fresh
  scan/review repaired them in the next cycle. No unknown outcome was retried.
- **172 explicit abstentions:** 116 unresolved, 32 missing, 24 context conflicts.
  Another **8 wrong but canonical body values escaped detection**. All 180 truth
  residuals and all 419 remaining flagged locators are in the raw result file.
- Detection recall **391/399 = 98.0%**; precision **391/638 = 61.3%**. The 247 clean
  flags are review cases, chiefly plates without a trusted RTO witness. They were not
  corrected. A lower flag count alone is not the quality claim.
- Undo appended 163 inverse audits and restored the ANPR, RTO and insurance native
  projection digests **exactly**. Source records/children and immutable image bindings
  were included; audit history itself correctly grows rather than being erased.

The rehearsal used three cycles: 149 successful row writes, 14 successful fresh writes
after individual conflicts, then zero confident proposals on every image page. The
published result explicitly distinguishes missed detections from abstentions. The
remaining flag locators were retained after exact Undo by subtracting the 219 audited
repaired fields from the original flag set; unchanged remaining values are identical.
The operational measurements and original raw output are retained in the coordination
verification evidence as well. The product reads no offline expected value.
