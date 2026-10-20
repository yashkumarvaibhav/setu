# Part B walkthrough and verification

This guide demonstrates image/text matching, reviewed source editing and cleansing,
with reproducible verification commands. Follow the [README](../../README.md#four-laptop-demo--windows-linux-or-macos-with-docker)
for installation, populated-volume upgrades and generic host roles. The console opens
at <http://127.0.0.1:7200>. All examples use synthetic records.

Recorded local results and limits are in [rehearsal-results.md](rehearsal-results.md)
and [the machine-readable receipt](rehearsal/results.json). These measurements do not
establish physical multi-machine, cross-OS, Wi-Fi/firewall or real-photo accuracy.

## Attach the five registries

Log in, open **Sources** in the main navigation (under **Menu** at narrow widths).
Perform these five steps separately, using the keys from the matching host:

1. Source `anpr`, the console host's Wi-Fi IPv4, ANPR **Write key** → **Attach source**.
2. Source `theft`, the console host's Wi-Fi IPv4, theft **Write key** → **Attach source**.
3. Source `insurance`, the insurance host's Wi-Fi IPv4, insurance **Write key** → **Attach source**.
4. Source `rto`, the RTO host's Wi-Fi IPv4, RTO **Write key** → **Attach source**.
5. Source `morth`, the MoRTH host's Wi-Fi IPv4, MoRTH **Write key** → **Attach source**.

Expect **Write access configured**, an answering source and a cleared password field.
Reload: only configured status, never the key. Blank on a new endpoint is read-only;
blank on the same endpoint preserves its existing key. Rejected keys say
**Write key rejected: read-only**. Fix the key on this same form. If HTTP fails,
inspect that registry's `docker compose -f compose.demo.yaml ps` and its private
firewall rule. Do not disable the whole firewall. Ping alone proves no wrapper access.

For a new main's Part A Vehicle 360/dashboard only, after all five attachments, run
this **once on the console host**, replacing the example address with the console host's actual Wi-Fi IPv4:

```sh
docker compose -f compose.demo.yaml exec main python -m manage.container connect anpr 10.20.30.11
```

It installs initial mappings/counts, preserves the attached write key and reloads
mediator once. Wait for **dashboard ready**. An existing mapping snapshot says
**mappings already built**. Part B matching/editing needs no mapping bootstrap.
Never rerun this as a refresh after a mutation.

## Demonstrate the product workflows

Allow cold startup/image generation and mapping bootstrap **before** this timer.
Dense matching can take about 15 seconds and returns a large complete evidence array.
Wait for the completion/source states; do not keep pressing Submit.

1. **Typed matching:** `/match` → **Type plate** → `ZZOABA006O` → **Find vehicles**.
   Show **Registered vehicles** before **Unresolved native records**, scores as
   similarities, all five source states, then expand **Configuration, inputs, context,
   completeness and retrieval trace**. Select `ZZ0ABA0060` → **Show noisy records**.
   Inspect native keys/raw spellings, mapping rule, transforms and snapshot digest.
2. **Stored-image OCR and correction:** return `/match` → **Use ANPR image**, read `900060` →
   **Preview ANPR image** → **Read ANPR image 900060**. The stored raw plate is
   `ZZOABA006O`, its immutable synthetic image shows `ZZ0ABA0060`. Keep raw variants.
   Set **Correct read** `ZZ0ABA0060`, **Correction reason** `Visually checked synthetic
   plate` → **Find vehicles from selected reads**. Expand trace: correction actor/time/
   reason and original OCR remain separate. This search does not edit a source row.
3. **Uploaded full photos:** **Upload photo**, choose
   `docs/part-b/ocr-fixtures/two-plates.png` → **Read uploaded photo**. Inspect both
   regions and all variants, including contradictory strings. Search the selected
   readings. If OCR says time budget/partial, disclose it and use **Use region as crop**
   then **Crop and re-run OCR**. `white.png` is the simpler full-photo fallback.
   `no-plate.png` must not fabricate a read. Do not call a synthetic photo a real photo.
4. **Matching evidence:** `/match/evidence`: frozen
   `setu-0068-mix3-1`, 0.4 weighted edit + 0.3 Jaro-Winkler + 0.3 Dice, threshold 0.8.
   Validation selected it; held-out test did not retune it. Show the [benchmark](benchmark.md),
   OCR ablation and hard negatives. Clean `ZZ0ABA0060`, noisy `ZZOABA006O`, nearby different
   `ZZ0ABA0061`, and no-match `ZZ9QQQ9999` are separate queries. Approximate alternatives
   remain candidates; they never file a case. Dense `ZZOAAAOOO1`/`ZZ0AAA0001` is optional
   here if time permits; keep all results and evidence.
5. **Direct source mutations:** execute the source-owned direct mutation command in the README
   with `--pause`. At each Insert/Modify/Delete pause, the operator searches the printed
   `search_plate` at `/match` and **Noisy records** (`/match/records`), then
   **Refresh results**. Locate the printed native key and actual new value, not only
   the total count. After Delete that row is absent; other approximate matches can
   remain. Each probe ends `baseline_restored: true`. Run all five; the verification matrix below additionally repeats each through GUI review/save.
6. **Cleansing, audit and Undo:** `/cleanse`, **One ANPR read**, `900060` →
   **Preview corrections**. Review `ZZOABA006O→ZZ0ABA0060`, `TST MODEL→TEST MODEL`,
   `BLU→BLUE`, source hashes, image evidence, RTO witnesses and **RDR path**.
   **Review all confident proposals (up to 100 rows)** → review rows → confirm →
   **Apply correction**. Read back both ANPR native relations in
   **Registry data**. Refresh both matching directions and the cleansing preview
   after Apply and again after Undo. **Audit & Undo** shows actor, before/after, rule and evidence.
   Undo the observed-vehicle change first, then the plate change; the exact noisy
   values return. Do not call a preview a completed correction.
7. **Source outage and recovery:** the insurance host stops its wrapper using the README command; refresh
   both matching directions: **Results incomplete**, insurance **no response**.
   In a bootstrapped `/vehicle/ZZ0ABA0060`, expect **Insufficient evidence**.
   No fine from silence. the insurance host starts its wrapper; refresh without reattaching.
8. **Retained restart and keyboard access:** restart the console and its hosted registries with the command below.
   Sign in again if needed; read the same rows, stored image, audit/Undo, rule version
   and configured keys. Toggle both themes, use Tab/Shift+Tab/Enter/Space/arrow keys,
   and narrow to about 390 pixels. Focus stays visible; tables scroll within their
   containers. Native checkbox/radio Space toggles; radio arrows change selection.
9. **Rules and stale-write checks:** show the nested `GT` exception and a live
   cornerstone check as below; perform the stale-write/Undo check. If time is short,
   run these as part of the verification workflow.

## GUI/direct verification matrix and conflicts

Operators can enter new synthetic data. Do not rely on named fixtures or total counts. For
GUI Insert templates, run the following **on each owning host**, replacing both
`anpr` occurrences with `insurance`, `rto`, `theft` or `morth` as appropriate:

```sh
docker compose -f compose.demo.yaml exec anpr python -c "import json; from manage.part_b_verify import recipe,ROOT; print(json.dumps(recipe(ROOT,'anpr'),indent=2))"
```

This prints a valid native relation template using a current FK parent. The main
relations are `anpr.plate_reads`, `insurance.policy`, `rto.registration`,
`theft.theft_report`, `morth.challan`. `/data` → select source/relation → **Load records**
→ **Insert record**; copy the native column values. Replace the probe ID and plate with
new synthetic values in `^ZZ[0-9][A-Z]{3}[0-9]{4}$`; keep valid local
FKs, numeric types and dates. Do not add fixture IDs or expected-match lists.
For ANPR set **Synthetic plate for generated image** separately if an image is desired;
leaving it blank honestly gives unavailable image evidence for the new read.

For **each of five sources**:

1. Insert → **Review changes**, inspect before/after/children, reason and confirmation
   → **Save record**. Note the native key, entered values and resulting audit reference.
2. Refresh both matching directions and a current cleansing scan. Read back the actual
   plate/model/colour values and native locator. For a newly chosen registered vehicle,
   insert a matching ANPR read too; observe the entered values rather than expecting a
   hard-coded candidate list. Registered vehicles remain before unresolved evidence.
3. Edit a value **without changing row count** (for example plate text or RTO colour).
   Repeat both directions and cleansing. No restart/reseed/profile refresh/index rebuild.
4. **Review deletion** → confirm → **Delete record**. Repeat both directions and scan;
   verify this key's absence. Other approximate candidates need not disappear.
5. Undo in reverse chronological order, checking each source's exact native values.
   Then run that host's paused direct probe and repeat all three observations. The
   MoRTH direct probe deliberately changes equal-length JSON text at the same file size.

For stale Save: open the same row in two tabs, commit a direct edit, then submit the
old editor. Expect a conflict and preserve the direct value. For stale Undo: Apply
once more, change a corrected field directly on its owning host, then press
**Undo change** on the earlier audit entry. Expect **Undo conflict: record changed**.
Restart, reread row/audit and verify it still refuses. Restore deliberately with a
fresh reviewed edit; never overwrite someone else's later value to make Undo pass.

If a write says **Write outcome unknown: reload the record before acting**, do not
resend it. Read the current native row **and** its audit, then preview a fresh action
only if still needed. Approximate matches never trigger enforcement or identity merges.
MoRTH's atomic document replacement/deletion precedes audit append; append failure can
leave **Record changed; audit failed — reload and inspect**, with no new audit and no
automatic Undo. No crash recovery or exactly-once guarantee is claimed.

## Nested RDR and a live cornerstone

At `/cleanse`, scan all five registries and find model `GT` under make `TESTMAKE_A`
(proposed `GRAND TOURER`) and make `TESTMAKE_B` (nested exception proposes `GRAN TOURISMO`).
Expand **RDR path**: retain the last satisfied ancestor, traverse except/else; an
unsupported make stays unresolved. These are contextual symbolic rules, not a flat
replacement table or learned weights.

On `/data`, ANPR `observed_vehicle` key `900060`, change only `colour_seen` to
`BLU_EVAL`, review and save. `/cleanse` → **One ANPR read** `900060` → preview:
**Unresolved anomaly**. Choose **Add rule exception for this case**. Use
`value.raw equals BLU_EVAL` and `context.make equals TESTMAKE`, conclusion
**Propose a named dictionary value**, value `BLUE`, a label and the independent RTO witness
as rationale. **Add rule exception**, then **Check cornerstone cases**. All existing
cornerstones must retain their outcomes before **Publish rule**. Read the actual
rule IDs/count/version displayed; they are versioned and may differ after prior
operator acquisitions. Publication changes main knowledge only: raw source still
`BLU_EVAL`. Preview again, review Apply separately, then Undo. Restore the initial
source edit via its audit too. Do not publish a broad rule that regresses a cornerstone.

## Restart without reset

Run on the console host, retaining `.demo/runtime.env` and all volumes:

```sh
docker compose -f compose.demo.yaml restart main anpr theft
docker compose --env-file .demo/runtime.env -f compose.demo.yaml up -d --wait main anpr theft
```

The other hosts use their README `up -d --wait` commands after reboot. Confirm retained
rows/cases, images, audit history, conditional Undo, rules and configured source keys.
No reattachment, seed, reset or new key is part of normal recovery. Planned host
migration is a separate [state transfer](state-transfer.md), not regeneration.

## Developer reproduction of local integration

On a developer checkout, with native app listeners stopped and exact state protected:

```sh
uv sync
docker build -t setu-demo:local .
uv run python tools/evaluation_rehearsal.py setup --work /tmp/setu-0073-gate-new --project setu-rehearsal-new
uv run python tools/evaluation_rehearsal.py matrix --work /tmp/setu-0073-gate-new --project setu-rehearsal-new
uv run python tools/evaluation_rehearsal.py lifecycle --work /tmp/setu-0073-gate-new --project setu-rehearsal-new
uv run python tools/evaluation_rehearsal.py extra --work /tmp/setu-0073-gate-new --project setu-rehearsal-new
uv run python tools/evaluation_rehearsal.py stop --work /tmp/setu-0073-gate-new --project setu-rehearsal-new
uv run python tools/match_benchmark.py reproduce --out /tmp/setu-0073-match-new
uv run pytest
uv run ruff check .
uv run mypy src
```

Run stages sequentially; setup refuses a populated work folder. Finish all Docker
lifecycle commands before pytest: its teardown guard compares the foreign-container
inventory and correctly fails if another script removes those containers concurrently. New project/work names
prevent accidental replacement. Only the existing loopback Setu ports are published;
SQL stays private. Preserve receipts/volumes for inspection. Benchmark reproduction
reuses the committed raw OCR by default, excludes timings from deterministic comparison,
and does not rewrite the frozen config/report. OCR is separately run live above.
