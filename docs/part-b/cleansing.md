# Cleansing preview and rule acquisition — SETU-0069

`/cleanse` previews corrections for recorded **make, model, colour and body** in ANPR
`observed_vehicle` and RTO `registration` (RTO holds no body). It reads current
snapshots over wrapper HTTP exactly as `/match` does, so a record inserted, modified or
deleted on a source is reflected by the next preview. **No route in this task writes
to a registry.** Publishing changes only main's rule knowledge. Apply/Undo is the next task.

Code: [`src/cleanse/`](../../src/cleanse/) (pure library), the mediator routes in
[`mediator/cleanse_routes.py`](../../src/mediator/cleanse_routes.py) and the GUI in
[`gui/cleanse_view.py`](../../src/gui/cleanse_view.py). Standard library plus the existing
pydantic/FastAPI stack; no new dependency.

## Dictionaries and token features

[`config/cleanse/dictionaries.json`](../../config/cleanse/dictionaries.json), version
`cleanse-dict-1`, holds canonical values, aliases (`BLU→BLUE`, `GRAY→GREY`,
`TST MODEL→TEST MODEL`) and ambiguous abbreviations (`GT → GRAND TOURER | GRAN TOURISMO`)
for each field. Its SHA-256 digest travels in every proposal. A dictionary change needs a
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

## Owner check (live, one chance)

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
   inference stopped at `colour-R7` (else child). Keep `lookup.state equals partial`,
   add `witness.source equals rto` and `witness.value same_as lookup.candidate`,
   conclusion **Propose the witness's dictionary value**, label and rationale →
   **Add rule exception**.
5. **Check cornerstone cases** (8 kept) → **Publish rule** (version 2). Preview again:
   proposed `BLUE`, rule `colour-R8`, recorded value still `BLU_EVAL`. No restart and
   no dictionary edit. Re-running step 3 with `UNKNOWN_COLOUR` previews unresolved.
6. A too-broad rule (`witness.value is_present` → propose witness) fails the check:
   `colour-R1`'s `UNKNOWN_COLOUR` cornerstone would become BLUE, so Publish stays disabled.
7. Stop RTO and preview: **RTO no response** and witness-dependent corrections are
   withheld. Restart main: knowledge version 2 remains. Toggle both themes; Tab through
   the forms (shared focus ring). Restore the original colour `BLU` with step 3.

Cut from this task: Apply/Undo of proposals (next task), plate_text cleansing as an RDR
target (plate correction remains the audited manual edit and OCR correction search),
cleansing of insurance/theft/MoRTH attributes, and multi-process locking of the
knowledge file (one mediator process owns it).
