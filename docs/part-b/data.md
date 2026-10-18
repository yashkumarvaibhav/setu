# Part B labelled data, version part-b-v1

This is the noisy demonstration and offline evaluation corpus for SETU-0060. It
adds 98 synthetic vehicles to the unchanged Part A allocation. Ninety are in RTO;
eight are deliberately absent from RTO. Native data contains 204 ANPR reads and
observations, 98 policies, 98 theft reports, 98 scrappage records, 98 closed MoRTH
cases and 98 challans. There is one additional camera and insurer, plus 90 owners
and fitness rows. No benchmark labels enter a registry.

The Part B seed is **65660**, independent of Part A seed 65601. The twelve cohorts
below each contain **eight vehicles**, with four assigned to validation and four
to test. Every vehicle has a named `FIXTURE_B_...` entry in the offline manifest.

- `clean`: clean controls, including eight extra duplicate ANPR reads with distinct
  native keys. There are three reads per vehicle here, two elsewhere.
- `ocr_substitution`: OCR confusions, including the fixed read described below.
- `prefix_damage`: leading jurisdiction characters damaged, across plate sources.
- `insertion`: an extra character inside the recorded plate.
- `deletion`: a missing internal character.
- `transposition`: adjacent, unequal plate characters exchanged.
- `separators`: case, spacing and punctuation differences.
- `model_colour`: ANPR model/colour errors and RTO registration-desk model/colour typos.
- `combined`: prefix/insertion errors combined with model/colour errors.
- `context_missing_conflict`: four missing-context and four contradictory-context
  vehicles; each split has two of each. Missing context remains unknown.
- `close_negative`: four deliberately planted pairs of different vehicles, each
  one character apart with different context. Both members of a pair share a split.
- `orphan`: eight vehicles with noisy records in all four other sources and no RTO row.

Two additional validation-only `cornerstone` vehicles supply `GT` observations:
`FIXTURE_B_GT_A` has make `TESTMAKE_A`, clean model `GRAND TOURER`;
`FIXTURE_B_GT_B` has make `TESTMAKE_B`, clean model `GRAN TOURISMO`.
There are also **eight no-match queries**, four per split, with explicit empty
identity labels. These are inputs, not fabricated registry vehicles.

The total split is **50 validation / 48 test vehicles**. The smoke corpus is a
**15-vehicle validation subset**, including both members of a negative pair and
both GT cornerstones. All reads, native variants and field labels belonging to a
vehicle stay in its one split. Test data does not select a matcher or threshold.

## Allocation and truth boundary

Generated clean plates remain inside `^ZZ[0-9][A-Z][A-Z]{2}[0-9]{4}$`. Part B
allocation varies the RTO digit, RTO letter, series and number. Except for declared
negative pairs, plates have ordinary edit distance at least four from each other
and from Part A. Tests additionally check that the default weighted-distance
threshold of two produces no undeclared neighbours among these clean identities.
The one mandatory exception is `ZZ0ABA0060`: its pinned spelling is close to the
unchanged sequential Part A block. This fixture still exercises that dense legacy
block; the rest of Part B does not inherit its accidental numbering pattern.

The reserved block is a **generator constraint**, never an input validator.
Recorded noise can damage the prefix; evaluators can insert any plate. MoRTH now
validates plate text shape (nonempty, at most 128 characters), preserving case and
separators rather than rejecting recorded anomalies. Its clean generator spelling
stays compact uppercase; the other sources retain their own plate names, date
formats, typed PostgreSQL DATE, MariaDB DECIMAL/ENUM, SQLite and nested JSON shapes.

`benchmarks/part-b/v1/manifest.json` contains clean identity attributes, exact native
before/expected field values, per-field noise families, native locators and entity
split labels. `validation.json`, `test.json` and `smoke.json` pin entity membership.
`checksums.json` pins those artifacts. Input hashes use SHA-256 over compact,
key-sorted JSON for each native relation's ordered row array; `native_hash` covers
the full source/relation structure. Generator source hashes and generation
parameters are included. These are reproducibility artifacts, not measured accuracy.

These labels are outside `src`, `config` and `docs`, and both Docker's context
allow-list and its COPY instructions exclude `benchmarks/` and `tools/`. Request
modules never import the generators or read benchmark paths. Source slices contain
no entity label, split, clean target, shared truth key or plate-derived image hint.
Chassis/engine and other opaque keys are source-specific. `image_ref` is NULL until
the generated-image task; no clean image is invented for an existing read.

## Offline generation and inspection

From the app checkout, inspect the committed fixed fixture:

```sh
uv run python tools/part_b_corpus.py inspect FIXTURE_B_OCR_SUBSTITUTION
```

It prints split `validation`, clean plate `ZZ0ABA0060`, make `TESTMAKE`, model
`TEST MODEL`, colour `BLUE`, and exact recorded values by source/key. ANPR read
**900060** records plate **ZZOABA006O**, model **TST MODEL** and colour **BLU**.
Its RTO row is `ZZ-0A-BA-0060`, with clean model and colour. Other fixtures explicitly
put desk typos `TSET MODEL` / `BULE` in RTO; RTO is not assumed infallible.

Reproduce into a new, empty directory (existing output is refused):

```sh
uv run python tools/part_b_corpus.py generate --out var/part-b-reproduction
cmp benchmarks/part-b/v1/manifest.json var/part-b-reproduction/manifest.json
cmp benchmarks/part-b/v1/checksums.json var/part-b-reproduction/checksums.json
```

The command also emits five isolated native slices under `native/` and the small
validation subset under `smoke/`. Their files are reproducible and gitignored in
the committed artifact directory. Generation opens no database. The old
`python -m src.sources.generator --out ...` and `bin/setu seed` still reproduce the
Part A baseline, with the new optional context fields. **Seed replaces data** and
is not an upgrade command; it can destroy corrections/cases and must not be used
to install this demo on retained volumes.

## Fresh startup and existing-volume upgrade

Build the existing shared image using the README's normal command. A genuinely
new source initializes its Part A baseline, appends the separate Part B set, then
writes its initialization marker. This is source-local and automatic, regardless
of which combination of registries that laptop hosts. No truth manifest is emitted
into a source volume. A restart with an existing marker never generates or loads
rows. Wrapper startup adds nullable RTO `colour` and ANPR `make_seen` / `model_seen`
in place; existing values stay intact and legacy unknowns remain NULL. Review
state, operator rules, cases, audit rows and private write keys are preserved.

To deliberately add the demonstration rows to an **already populated** source,
run the following on its owning laptop, after the rebuilt image is available.
Substitute `rto`, `insurance`, `theft` or `morth` in all three positions to install
that source's slice. Its SQL engine, if any, stays running:

```sh
docker compose -f compose.demo.yaml stop anpr
docker compose -f compose.demo.yaml run --rm --no-deps anpr demo-data anpr
docker compose -f compose.demo.yaml up -d anpr
```

Only that registry's adapter opens a store. The command prints `inserted N demo
rows; existing rows preserved`; repeating it without intervening edits prints
`inserted 0`. An existing key with differing content causes a `demo key conflict`
and is never overwritten. In SQL/SQLite the entire preflight/insert is transactional;
a conflict leaves all prior data unchanged. Native documents are preflighted then
published individually without overwrite. Run with the owning wrapper stopped:
the filesystem batch is not an all-or-nothing transaction, and a failure can leave
some newly inserted demonstration documents. Re-run only after inspecting the
reported state. Existing documents are preserved; MoRTH's source manifest advances
its sequence/count metadata monotonically. Installation is a direct synthetic data
operation, not a fabricated operator correction audit. A later direct or GUI edit
is not silently undone by re-running it.

## Owner check

1. On the ANPR and RTO hosts, follow the upgrade commands above once if the volumes
   predate Part B. Keep their existing volumes. Start main normally and attach those
   two sources using their private IPs; supply ANPR's existing write key in Sources.
2. Open `http://127.0.0.1:7200/match`, enter `ZZ0ABA0060`, click **Find vehicles**.
   Expand **Vehicle evidence and all ANPR read evidence** on `ZZ0ABA0060`.
   RTO native evidence includes `"colour": "BLUE"`. Other legacy candidates may
   appear because of the fixed fixture's deliberately retained Part A neighbours.
3. Restart the RTO source with `docker compose -f compose.demo.yaml restart rto`.
   Repeat the search: the same colour and existing native rows remain.
4. Open `http://127.0.0.1:7200/data/900060`. Its before plate is `ZZOABA006O`.
   Set **After plate_text** to `ZZ0ABA0060`, enter a reason, tick confirmation,
   click **Save plate_text**, and confirm the before/after dialog.
5. Search `ZZ0ABA0060` again. Expand **ANPR raw plates and read IDs**: read 900060
   shows `ZZ0ABA0060` immediately. Restore `ZZOABA006O` using the same editor; the
   history retains both edits. This task does not add Undo or RTO editing.
6. Run the offline inspection command above. Its truth/split information is printed
   locally; neither the source `/records` response nor running search contains
   entity IDs, split labels, expected field values or benchmark truth paths.

Generated images/OCR, final context scoring across five sources, method selection,
cleansing/RDR and Undo remain in their separate tasks. This corpus supplies exact
labels for their tests; it makes no claim that recorded anomalies are already repaired.


## Schema regression evidence

With `anpr-2` / `rto-2`, the offline Part A profiles contain 90 columns, including
all three new fields (previously 87). The unchanged structural matcher now yields:
ANPR plate → Vehicle.vrn **0.709464**; RTO registration → Vehicle.vrn **0.771625**;
RTO fitness → Vehicle.vrn **0.767260**; RTO hypothecation → Vehicle.vrn **0.774774**.
Other shared-key structural values stay unchanged. This is measured descriptor
change, not a change to either matcher's weights.

The structural ordering tests still hold. RTO registration/fitness relation
similarity is **0.565934**, above unrelated ANPR cameras **0.399433** and observed
vehicle **0.404527**. The all-attribute mean is **0.502647** for fitness against
**0.456011** for unrelated ANPR, and best-per-attribute means are **0.628013** and
**0.579424**. The FK vicinity increases the registration/fitness versus cameras
margin from **0.067513** to **0.166501**. Historical D-030/D-031 and the Part A
report retain their schema-v1 measurements; tests pin the current values too.
