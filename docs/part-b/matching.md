# Five-source matching in both directions

At `/match`, a typed plate or the union of selected distinct OCR readings searches
current native records in **ANPR, insurance, RTO, theft and MoRTH**. Identical OCR
texts appear once, with agreement counts such as **5 of 6 OCR variants read X**.
Every underlying raw hypothesis, region, transform and confidence remains in the
input evidence. Agreement is descriptive: correlated OCR variants are not five
independent identity witnesses. Separate **Correct read** retains the raw hypotheses.

RTO registrations are vehicle anchors. Exact comparison forms can associate native
records with an anchor. Approximate spellings remain unresolved native alternatives,
even when an anchor is plausible; no transitive identity merge is performed. An RTO
outage leaves the other four registries searchable with **Results incomplete**.
Candidates do not file cases. **Select vehicle — open 360** makes the explicit selection
and enters the original mapping/verdict/enforcement gates.

**Show noisy records** opens `/match/records?plate=...`. It compares the selected
plate approximately against every eligible native record in all five current snapshots.
**Refresh results** repeats the reads. This is not an exact-key fan-out. Both directions
keep raw values, native relation/key, row hash, mapping/transforms, source observation
time/digest/completeness, input origins, selected components, config version/hash and
retrieval traces. SQL sources do not expose credentials to main.

Plate-bearing relations: ANPR `plate_reads`; RTO `registration`, `fitness`,
`hypothecation`; insurance `policy` and `claim` (the latter follows the explicit native
`claim.policy_no → policy.policy_no` FK); theft `theft_report` and `scrappage`; MoRTH
`challan` and `enforcement_case`. Cameras/observations and policy rows remain supporting
native evidence. Owner/insurer rows without a plate are projection support, not invented
noisy plate records. Missing FK targets do not fabricate plate values.

## Scorer contract and context

`config/record-matcher.toml` selects comma-separated `plate_measures` and
`plate_weights`, plus `eligibility="distance"` / `max_distance` for one edit measure,
or `eligibility="similarity"` / `min_similarity` for a single measure or a hand-set
combination. Supported normalized components are `levenshtein`,
`weighted_levenshtein`, `jaro`, `jaro_winkler`, `jaccard`, `dice`, `tfidf_cosine` and
`ratcliff_obershelp`. All configured components are returned. Raw q-gram overlap remains
a count in the measure library; phonetic codes remain a non-identifying baseline.
Neither can silently become a probability or establish identity.

Since SETU-0068 the default is the [benchmark's frozen selection](benchmark.md):
`0.4 × weighted Levenshtein + 0.3 × Jaro-Winkler + 0.3 × Dice`, eligible at similarity
≥ 0.8 (OCR costs 0.3 for O/0, I/1, S/5, B/8, Z/2). `/match/evidence` explains the choice.
A combination has no proved index, so every pair is verified, with exact bound-based
rejection and a symmetric cache (`scoring.py`); `exhaustive=True` keeps the unpruned oracle.
The SETU-0060 provisional weighted Levenshtein ≤ 2 remains selectable and keeps its proved
folded q-gram filter. No prefix, context or phonetic hard gate, no top-k cut, and no
persistent candidate cache exists. The old schema matcher is unchanged.

Forward results show **registered vehicles first, as their own group**, then unresolved
native records as a second group; rank order holds within each group. An unresolved read
identical to the query keeps its higher rank score as evidence but no longer heads the list.

Supply optional **Make, Model, Colour, Body, Jurisdiction** in Find vehicles. These are
operator observations, labelled unverified. Stored-image searches also read the selected
ANPR read's current observed context; supplied fields override those individual fields.
Reverse search defaults to independently stored attributes of the selected registration.
Self-comparison of one native context row is explicitly excluded from corroboration.
A proposed plate never derives its own jurisdiction. Camera location jurisdiction is
retained as native support, not equated with a registration jurisdiction.

Context compares uppercase whitespace-collapsed strings with the same measure library:
provisionally `0.5 × normalized Levenshtein + 0.5 × Jaro-Winkler`. `BLU`/`BLUE` and
`Swfit`/`Swift` therefore receive explained partial scores, rather than exact-equality
failure. A score ≥0.75 is labelled near-agreement; lower scores retain a conflict.
Missing/empty or self-derived fields have no score and no agreement. Dictionaries and
aliases arrive separately; no spelling is rewritten here. Character measures retain
spaces, and TF-IDF context uses word tokens from the current observed projection corpus;
plate TF-IDF uses character q-grams. Corpus construction is request-local, with partial
source coverage labelled in the same completeness report.

Rank = `0.75 × plate similarity + 0.05 × make + 0.08 × model + 0.08 × colour +
0.02 × body + 0.02 × jurisdiction`. Missing/self terms contribute zero, without
renormalizing weights. Components show values, origins, measures, weights, missingness
and conflict. Context can rerank but never changes plate eligibility. Ties remain
ambiguous with deterministic comparison/source/relation/native-key ordering.

## Completeness and display

One fresh combined response per source per search, cap **10,000 combined rows**.
Cap+1 observation detects overflow. **Results incomplete: source row cap exceeded**
names source/cap/returned rows and differs from **no response**, answered-empty and a
complete no-match. No incomplete result claims unique identity or an exhaustive set.
SQL/SQLite use source-local read transactions. MoRTH takes `.registry.lock`, also used
by its case writer; direct document writers must cooperate. Sorting MoRTH native keys
requires document enumeration under that lock, so its output cap is not a bound on
filename enumeration. No global simultaneous snapshot is claimed.

Native evidence is transferred once in `record_pool`; scored groups reference its array
indices. Per-vehicle `record_sets` group identical score components without dropping any
native link. Only referenced records cross the wire. Twelve candidate summaries are
rendered at once; expanding a vehicle pages fifty native records at once. Both controls
reuse the same response, with no network request/cursor/retry. Closing details releases
the expanded DOM. Gzip compresses JSON transfer without truncating arrays. The browser
still parses the full response; this is a bounded synthetic-corpus implementation,
not a claim of arbitrary-scale retrieval. Detailed live numbers are in
[matching-performance.json](matching-performance.json).

## Safe direct mutation/readback, on the owning source host

The following probe inserts a new, explicitly disposable synthetic row, refuses an
existing key, changes it to a distant spelling, then deletes only that probe. It does
not reset the corpus or edit existing operator data. `insert` adds its needed support
rows and `delete` removes them. It uses read `990067`, marker `MATCH-PROBE-0067` and
plate `ZZ0PBA0067`; these differ from the labelled corpus fixture `900060`.
One invocation opens **one** store. Direct edits create no fabricated application audit.

On each relevant host, from the submitted checkout:

```bash
uv run python tools/direct_match_probe.py anpr insert
uv run python tools/direct_match_probe.py anpr update
uv run python tools/direct_match_probe.py anpr delete
```

Replace `anpr` by `insurance`, `rto`, `theft` or `morth` **on that source's own host**.
Every command prints its committed native readback. After each command, refresh both
`/match` for `ZZ0PBA0067` and `/match/records?plate=ZZ0PBA0067`. Insert is visible
immediately; update to `ZZ9PBA9967` removes that probe from this plate's threshold set;
delete readback is empty. No restart, reseed, TTL or manual index rebuild is involved.
When main and wrappers are distributed, run the commands separately on their owners.
For Compose, the equivalent literal commands are:

```bash
docker compose -f compose.demo.yaml exec -T insurance python - insurance insert --root /opt/setu < tools/direct_match_probe.py
docker compose -f compose.demo.yaml exec -T insurance python - insurance update --root /opt/setu < tools/direct_match_probe.py
docker compose -f compose.demo.yaml exec -T insurance python - insurance delete --root /opt/setu < tools/direct_match_probe.py
```

Use the corresponding service/source name for the other four. These Bash commands
stream the helper from the checkout on the owning host; tools/ and benchmark labels
are deliberately absent from the image. On PowerShell, pipe
`Get-Content -Raw tools/direct_match_probe.py` into the same `docker compose ... python - ...`
command instead of using `<`. Rebuild/transfer the current shared image before testing
new matching code on another laptop. The filesystem probe
holds the same MoRTH lock and uses atomic document replacement for update. It does not
promise an audit/Undo path for direct writes.

For the labelled `ZZ0ABA0060` / `900060` example, use a source deployment with the
Part B smoke/native fixture installed. Baseline-only stores are not silently reseeded.
The repeatable probe above exercises the same five-source contract on an existing
baseline while preserving it. For an authenticated ANPR edit, insert its probe, open
`/data/990067`, edit the plate with a reason and confirmation, then refresh both
matching directions. Restore `ZZOPBAOO67` before deleting the probe. The audit remains
as the honest history of the explicit edit/restore; direct deletion does not erase it.

## Rechecking the dense response

Run a typed `ZZ0AAA0001` search in the browser. In its developer console,
`window.setuMatchMetrics` reports response bytes, body-read time, JSON parse time,
DOM construction time, visible cards and result DOM nodes. Resource timing reports
compressed versus decompressed bytes for `/match/query`. DOM construction excludes
layout/paint; those are not asserted as a measured number. The report includes three
HTTP samples and a fresh post-restoration sample, with source snapshot/config hashes.
It describes this synthetic local deployment, not a physical multi-laptop latency SLA.
