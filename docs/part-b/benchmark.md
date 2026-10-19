# Matching benchmark and method selection — SETU-0068

Rubric item 1 asks for the matching algorithm with the best accuracy for a noisy plate,
in both directions, and a justification. This benchmark chooses it. The two-minute
version is the operator page **`/match/evidence`**; this file is the full record.

**Chosen:** `0.4 × OCR-weighted edit + 0.3 × Jaro-Winkler + 0.3 × Dice (padded bigrams)`,
eligible at **similarity ≥ 0.8**. It is now the live search's config
([`config/record-matcher.toml`](../../config/record-matcher.toml)).

**Why, in two sentences.** On the 50-vehicle validation split it tied for the best combined
pair F1 (0.948) with five other measures, and the predeclared tie-break chose it on forward
top-1 (1.000). The weighted-edit part prices O/0 and B/8 confusions at 0.3, while the
Jaro-Winkler and Dice parts forgive the swaps and insertions that cost two full edits, so it
keeps both kinds of noisy read without admitting the dense block's two-edit neighbours.

**What the held-out test can and cannot say.** On 48 test vehicles it is separably better
than weighted and plain edit distance, Jaro-Winkler, Soundex and both Part A baselines. It
**cannot be separated** from nine others, and four of those (bigram overlap, trigram Dice,
Ratcliff-Obershelp, TF-IDF) scored slightly higher (+0.011 primary, interval reaching 0).
The frozen choice stands: switching after seeing the test would mean selecting on the test.

## Reproduce

```sh
uv run python tools/match_benchmark.py reproduce --out var/match-repro
```

This re-runs integrity checks, the validation sweep and selection, the held-out run and the
dense query into a new directory, then diffs every deterministic field against the
committed results (timings excluded). It reuses the committed raw OCR hypotheses by default;
add `--rerun-ocr` to call Tesseract again. Individual phases:
`verify`, `validate`, `test`, `dense`, `publish` (see `tools/match_benchmark.py --help`).
Raw outputs: [`benchmarks/part-b/match-v1/`](../../benchmarks/part-b/match-v1/), which is
offline and absent from the runtime image. The page's data is
[`match-evidence.json`](match-evidence.json), regenerated from those files by `publish`
(a test checks it is current).

## Corpus, splits and integrity

The labelled corpus is [part-b-v1](data.md): 98 vehicles in twelve noise cohorts, with
entity-disjoint splits of **50 validation / 48 test**. A split's search universe is what a
live deployment holds minus the other split: the unchanged Part A baseline (500 registered
vehicles, including the dense sequential `ZZ0AAA` block, and 4,000 ANPR reads), the shared
Part B camera and insurer, and that split's labelled rows. All rows reach the matcher as
wrapper-shaped snapshots; labels stay in `tools/matchbench`.

`verify` (also run first by `validate`) fails the run unless every check passes:

| Check | What it proves |
|---|---|
| `checksums` | manifest, split and smoke files match `checksums.json` |
| `regenerated_native_hash` | the generator reproduces the manifest's native hash and split labels |
| `split_membership` | split files equal the manifest; no shared entity; none missing |
| `entity_disjoint` | no native record belongs to two vehicles |
| `hard_negative_coverage` | both members of each planted one-character pair share a split; ≥ 2 pairs per split |
| `no_match_queries` | ≥ 4 empty-label queries per split, none naming a vehicle |
| `label_isolation_snapshots` | no snapshot value is a label key, entity ID or fixture name |
| `label_isolation_imports` | no request-time package imports the generator's truth or this benchmark, or names the label directory |

## What is measured

- **Forward** (plate → vehicles). Each non-RTO native record of a labelled vehicle is a
  noisy query; the expected answer is its RTO registration (none for orphans and no-match
  queries). Registered vehicles are ranked with the live formula
  (`0.75 × plate + context`); **top-1 and recall@k are measured on vehicles only**.
- **Reverse** (vehicle → records). Each RTO registration is a query; the expected answer is
  every native record of that vehicle in the other four sources. The anchor's own RTO rows
  are excluded, not scored.
- **Pair precision/recall/F1** in both directions (pooled pairs) and per-query F1;
  **no-match false-positive rate**; **ambiguity rate** (top two rank scores tied, as the GUI
  flags it); **candidate completeness and reduction** of each method's index;
  **p50/p95 latency** per query including index build and corpus fit.
- **Intervals**: 95% percentile bootstrap, 2,000 resamples, resampling whole vehicles
  (clusters), seed 68. Method comparisons use a **paired** bootstrap on the same draws.
- **Slices** by noise family, query source, context state and noisy/clean plate text.

## Predeclared plan (no learned weights, no optimiser)

Fourteen single-measure baselines, all from the published [measure library](measures.md)
or Part A's own resolver: Part A exact; Part A weighted (length + state-code block, then
confusion distance); plain and OCR-weighted edit distance; Jaro; Jaro-Winkler; bigram
overlap; Jaccard and Dice at q = 2 and 3; TF-IDF cosine over the snapshot's plate corpus;
Ratcliff-Obershelp (query on the left); plate Soundex code equality. Four hand-set
combinations: weighted edit with Jaro-Winkler, Jaccard or Ratcliff (0.5/0.5 each), and
`0.4 weighted edit + 0.3 Jaro-Winkler + 0.3 Dice`.

Threshold policies: absolute distance (edit measures, grid 0.0–3.0 by 0.1; unit 0–3),
normalised similarity (0.50–1.00 by 0.05) and shared-bigram count (1–15). Context weights
are the fixed SETU-0067 values and were not tuned.

Selection rule, fixed before any result was seen and hashed into every output
(`plan_sha256`):

1. **Primary** = mean of forward vehicle-pair F1 and reverse record-pair F1, on validation.
2. Each method's threshold maximises the primary; equal scores take the middle grid point of
   the tied set (the stricter middle when even).
3. Methods within **0.01** of the best are tied. Tie-breaks, in order: forward top-1; lower
   no-match false-positive rate; a proved lossless live index; a single measure over a
   combination; method id.

`validate` writes `validation.json` and freezes `selection.json` (method, threshold,
per-method thresholds, rationale, SHA-256 of the plan and validation file). `test` refuses
to run unless the plan, the validation file and `config/record-matcher.toml` all match the
freeze, and refuses to run a second time.

One honest note on the primary: pooled pair counts let a single dense query dominate. At
the old weighted ≤ 2, the reverse query `ZZ-0A-BA-0060` alone returns 245 wrong records. We
kept the predeclared pooled metric and also report per-query F1, which ranks the same method
first on validation (0.966).

## Validation result and freeze

| Within the tie margin | Primary | Forward top-1 |
|---|---:|---:|
| **0.4 weighted edit + 0.3 JW + 0.3 Dice, ≥ 0.8** | 0.948 | **1.000** |
| Bigram overlap, ≥ 8 | 0.948 | 0.991 |
| Ratcliff-Obershelp, ≥ 0.85 | 0.948 | 0.991 |
| Dice q = 3, ≥ 0.55 | 0.947 | 0.991 |
| TF-IDF cosine, ≥ 0.5 | 0.944 | 0.994 |
| Jaro, ≥ 0.9 | 0.942 | 0.979 |

The first tie-break (forward top-1) decided. Next came the combinations with weighted edit
plus Ratcliff (0.905), Jaccard q = 2 (0.903) and OCR-weighted edit distance (0.857 at ≤ 1.1).

## Held-out test (single run)

344 forward queries, 44 reverse, 4 no-match; 52 bootstrap clusters. Each method uses its
validation threshold. "vs chosen" is the method's primary minus the chosen one's.

| Method | Threshold | Top-1 | Recall@3 | Forward F1 | Reverse F1 | Primary | vs chosen |
|---|---|---:|---:|---:|---:|---:|---|
| Bigram overlap | ≥ 8 bigrams | 1.000 [1.00, 1.00] | 1.000 | 0.957 [0.92, 0.99] | 0.946 [0.90, 0.99] | 0.951 | +0.011 [0.00, 0.04] tie |
| Dice q=3 | ≥ 0.55 | 1.000 [1.00, 1.00] | 1.000 | 0.957 [0.92, 0.99] | 0.946 [0.90, 0.99] | 0.951 | +0.011 [0.00, 0.04] tie |
| Ratcliff-Obershelp | ≥ 0.85 | 1.000 [1.00, 1.00] | 1.000 | 0.957 [0.92, 0.99] | 0.946 [0.90, 0.99] | 0.951 | +0.011 [0.00, 0.04] tie |
| TF-IDF cosine | ≥ 0.5 | 1.000 [1.00, 1.00] | 1.000 | 0.956 [0.92, 0.99] | 0.946 [0.90, 0.99] | 0.951 | +0.011 [0.00, 0.04] tie |
| **0.4 weighted edit + 0.3 Jaro-Winkler + 0.3 Dice** | ≥ 0.8 | 0.978 [0.93, 1.00] | 0.978 | 0.946 [0.90, 0.99] | 0.934 [0.87, 0.99] | 0.940 | **chosen** |
| Jaro | ≥ 0.9 | 0.926 [0.85, 0.99] | 0.926 | 0.919 [0.86, 0.97] | 0.907 [0.85, 0.96] | 0.913 | -0.027 [-0.06, 0.00] tie |
| 0.5 weighted edit + 0.5 Ratcliff | ≥ 0.85 | 0.910 [0.81, 0.98] | 0.910 | 0.910 [0.85, 0.97] | 0.899 [0.84, 0.96] | 0.904 | -0.035 [-0.09, 0.00] tie |
| Dice q=2 | ≥ 0.7 | 0.910 [0.81, 0.98] | 0.910 | 0.910 [0.85, 0.97] | 0.899 [0.84, 0.96] | 0.904 | -0.035 [-0.09, 0.00] tie |
| Jaccard q=2 | ≥ 0.55 | 0.910 [0.81, 0.98] | 0.910 | 0.910 [0.85, 0.97] | 0.899 [0.84, 0.96] | 0.904 | -0.035 [-0.09, 0.00] tie |
| Jaccard q=3 | ≥ 0.5 | 0.910 [0.81, 0.98] | 0.910 | 0.910 [0.85, 0.97] | 0.899 [0.84, 0.96] | 0.904 | -0.035 [-0.09, 0.00] tie |
| 0.5 weighted edit + 0.5 Jaccard | ≥ 0.7 | 0.843 [0.73, 0.94] | 0.843 | 0.872 [0.80, 0.93] | 0.861 [0.79, 0.93] | 0.867 | -0.073 [-0.14, -0.02] separably worse |
| OCR-weighted edit distance | ≤ 1.1 | 0.843 [0.73, 0.94] | 0.843 | 0.872 [0.80, 0.93] | 0.861 [0.79, 0.93] | 0.867 | -0.073 [-0.14, -0.02] separably worse |
| Edit distance | ≤ 1 | 0.821 [0.70, 0.93] | 0.821 | 0.859 [0.78, 0.92] | 0.848 [0.77, 0.91] | 0.853 | -0.087 [-0.16, -0.03] separably worse |
| 0.5 weighted edit + 0.5 Jaro-Winkler | ≥ 0.9 | 0.811 [0.69, 0.91] | 0.811 | 0.853 [0.77, 0.92] | 0.842 [0.76, 0.91] | 0.848 | -0.092 [-0.17, -0.04] separably worse |
| Jaro-Winkler | ≥ 0.95 | 0.766 [0.65, 0.88] | 0.766 | 0.826 [0.75, 0.90] | 0.814 [0.73, 0.89] | 0.820 | -0.120 [-0.20, -0.06] separably worse |
| Plate Soundex | ≥ 1 | 0.551 [0.40, 0.69] | 0.551 | 0.711 [0.57, 0.82] | 0.711 [0.58, 0.83] | 0.711 | -0.229 [-0.39, -0.10] separably worse |
| Weighted, blocked (Part A) | ≤ 0.7 | 0.542 [0.40, 0.68] | 0.542 | 0.703 [0.57, 0.81] | 0.703 [0.57, 0.81] | 0.703 | -0.237 [-0.39, -0.11] separably worse |
| Exact (Part A) | ≥ 1 | 0.462 [0.31, 0.61] | 0.462 | 0.632 [0.47, 0.76] | 0.632 [0.49, 0.75] | 0.632 | -0.308 [-0.48, -0.16] separably worse |

No method had a no-match false positive at its threshold except TF-IDF (1 of 32 empty-label
queries). The chosen method's only test misses are one `combined` vehicle:
`XZ7LXQL3569` (damaged prefix plus an inserted Q) against `ZZ7LXL3569` scores 0.786 on
all seven of its records, just under 0.8.

## Where each losing measure fails

Each claim on `/match/evidence` cites a real validation query; the main ones:

- **Jaro-Winkler rewards a shared prefix.** Every plate starts `ZZ` and the dense block
  shares `ZZ0AAA`, so wrong vehicles are inflated and validation needs ≥ 0.95. The same Jaro
  0.9333 becomes JW 0.9333 when OCR damages the state code (`2Z 7T GA 9172`, no bonus) but
  0.96 when the error is late (`ZZ1ORX4Z47`, prefix 4). Below 0.95, the damaged read is lost.
- **Weighted edit distance models O/0 and B/8 directly** (`ZZOABA006O` is 0.6 from its
  vehicle), which is why it is 40% of the chosen score. Alone, a distance cannot tell a swap
  (2 edits, `ZZ I0 DW 1816`) from two substitutions (2 edits) in the dense block.
- **Plain edit distance** charges 1 per O/0: `ZZOABA006O` is distance 2, above the ≤ 1 that
  validation needs.
- **Plate Soundex.** The expected failure ("discards what makes a plate unique") is *not*
  what this corpus shows: its digit runs are literal, and 546 registered plates give 546
  distinct codes. It fails the other way: one O/0 confusion changes the letter/digit runs
  and so the whole code, so `ZZOABA006O` never matches `ZZ0ABA0060`.
- **Part A weighted** never compares `2Z…` or `XZ…` reads: its length + state-code block
  keeps 60.9% of true test pairs and drops 18 that its own distance would have accepted.
- **q-gram sets and TF-IDF**: one substitution destroys q grams; TF-IDF up-weights the rare,
  damaged grams (`ZZ0A8A0060` scores 0.358 with its vehicle, 0.558 with `ZZ0AAA0060`).

## Ablations

- **Plate only vs plate + context.** Context reranks and never gates, so pair metrics are
  identical by design. On test it changed **no** top-1 (0 of 344 queries): plate evidence
  already ranks the true vehicle first in this corpus. Context matters for ties the corpus
  does not contain; the weights remain hand-set.
- **Blocking vs exhaustive.** The chosen combination has no live index. Its algebra does
  prove one (with the other two parts at most 1, `0.3 × Dice ≥ 0.8 − 0.7` so Dice ≥ 1/3).
  Offline that set filter drops **96.6%** of forward candidate pairs and loses **0** true
  pairs. The live scorer instead verifies every pair with **exact bound-based rejection**:
  cheap parts first, then a banded integer edit DP against the remaining budget, plus a
  symmetric cache. On 40 test queries `rank_all` returned identical results with and without
  it, p50 297 vs 394 ms. The old folded q-gram index for weighted ≤ d is still lossless
  (0 lost, 99.8% reduction).
- **Typed oracle vs recorded vs real OCR.** Tesseract 5.3.4 read the 100 generated images of
  test vehicles through the live OCR pipeline (all distinct hypotheses selected, as the UI
  does). Vehicle top-1 for the chosen method: typed truth **1.000**, recorded ANPR text
  **0.978** [0.93, 1.00], OCR **0.978** [0.95, 1.00]. Every method's OCR arm is in the
  results. On test TF-IDF reaches 1.000; on validation OCR most methods tie at 0.938.

## Dense query at the frozen threshold

A clean `ZZ0AAA0001`, measured offline with `rank_all` over in-memory snapshots built from
the Part A + Part B generators (projection, verification, context and evidence; no HTTP or
rendering), 5 rounds:

| Setting | Vehicles | Evidence links | p50 | p95 |
|---|---:|---:|---:|---:|
| **Frozen: combination ≥ 0.8** | 151 | **255,714** | 6,879 ms | 6,960 ms |
| Provisional: weighted ≤ 2 | 175 | 359,537 | 5,161 ms | 5,504 ms |

The combination returns 29% fewer links but is about 1.7 s slower, because it has no index
and each returned vehicle verifies its own record set. Without the exact rejection added
here it took 12.4 s.

## Changes to the live system

- `config/record-matcher.toml` executes the frozen selection; a test pins it to
  `selection.json`. The old weighted ≤ 2 remains selectable by config.
- `Scorer` rejects hopeless pairs exactly and caches symmetric pairs; a differential test
  checks eligibility and components against unpruned scoring on 1,500 adversarial pairs
  under four combinations and five thresholds.
- Forward results list **registered vehicles first as their own group**, then unresolved
  native records. For `ZZOABA006O` the vehicle `ZZ-0A-BA-0060` now heads the list, although
  the identical ANPR read keeps its higher rank score as evidence.

## Known gaps

- **Multiple OCR confusions.** Labelled records carry at most one. `ZZOAAAOOO1` (four O/0)
  scores below 0.8 under the combination, although weighted distance alone keeps it (1.2).
  The route test now searches a one-confusion read; the real-OCR arm covers part of this.
- **Small test.** 48 vehicles cannot resolve differences under about 0.04 primary.
- **Synthetic data.** A reproducible measurement, not a real-photo accuracy estimate.
- **Thresholds are coarse** (0.05 steps), so the chosen 0.8 sits close to a two-edit
  boundary; the `combined` miss above is the visible cost.
