# Lossless course blocking

`course-blocking-1` implements C§16 / B§6.2 with the standard library only.
Indexes belong to one current request snapshot. They are never saved, reused between
requests, or keyed by a digest, count, timestamp or TTL. A partial source snapshot
still has partial coverage; perfect filtering inside it cannot repair missing rows.

## Set filters and their preconditions

`record_match.blocking.TokenIndex` accepts **sets** of tokens, including the padded
q-gram sets emitted by `record_match.measures.q_grams`. Word sets work too. It stores
postings, set-size buckets, document frequencies and a single total token order:
ascending document frequency, then lexical order. `order_documents` can supply the
whole join corpus (X + Y), as in the lectures. Default order uses the indexed corpus;
both query and candidate use that same order, including a shared deterministic order
for unseen query tokens. Rarity improves efficiency; the total order proves safety.

For set overlap at least k, size must be at least k. An arbitrary query subset of size
`|A|-k+1` must touch the full candidate set. With **one global order**, the corresponding
prefixes of both sets must intersect. `prefix_candidates(..., indexed=False)` probes
full postings; `indexed=True` builds/probes prefix postings. These are distinct stages.
For Jaccard ≥t, size obeys `t|A| ≤ |B| ≤ |A|/t`; pair overlap must be at least
`ceil(t(|A|+|B|)/(1+t))`. Each individual prefix uses at least `ceil(t|set|)` required
overlap. For Dice ≥t, the pair bound is `ceil(t(|A|+|B|)/2)` and each prefix uses
`ceil(t|set|/(2-t))`. Bounds apply only to these representations and comparisons.

Position filtering merges the globally sorted full sets. At every step,
`matched + min(unseen_left, unseen_right)` bounds the final overlap. Advance the side
with the earlier token; a discarded earlier token cannot match a later token on the
other side. If this bound is below the required overlap, skip exact verification.
Returning true only means “verify this candidate.” The exposed `position_possible`
primitive also reproduces the position-only lecture exercises independently of size
or prefix stages that may already reject the pair.

Strict raw overlap `>k` requires `floor(k)+1`; inclusive overlap `≥k` requires `ceil(k)`.
Normalized-score bounds use the float immediately below the threshold, then exact
rational arithmetic. This conservatively includes a rational score that float division
rounds up onto a boundary. Exact verification uses the requested float comparison
without an epsilon. At t=0, or another zero overlap lower bound, include zero-shared-token
possibilities. Empty/empty Jaccard and Dice are 1; empty overlap is 0. A threshold of
zero never licenses postings-only retrieval. Repeated tokens are deduplicated here.

## Edit bounds use bags, not sets

`EditIndex` uses **unpadded q-gram multisets**, with multiplicities in its postings.
For unit edit distance ≤k, lengths differ by at most k. One ordinary edit changes at
most q old grams, so multiset intersection is at least
`max(gram_count(A), gram_count(B))-q*k`. Query posting accumulation sums the minimum
of the two multiplicities. A nonpositive bound enumerates the full compatible length
bucket, including strings shorter than q and pairs with no shared gram. It is explicitly
reported as a fallback. There is no padding-marker assumption for edit retrieval.

For positive minimum edit cost c, an exact-real arithmetic ordinary edit budget is
`floor(weighted_budget/c)`. The generic floating-cost API deliberately rounds this
budget outward (ceil of the next representable ratio), admitting at most a little
extra work instead of losing boundary matches to DP addition rounding. Zero minimum
cost has no such bound and uses a labelled exhaustive fallback. Callers must supply
a valid lower bound on **every nonidentity edit operation cost**. If any such
operation is free, pass zero (or use a separately proved fold); a positive bound
would be invalid.

For the provisional scorer's disjoint OCR pairs O/0, I/1, S/5, B/8, Z/2, a stronger
necessary condition is available. Fold each pair to one character **for retrieval only**.
Every cheap substitution becomes equality; each other edit remains a unit edit or
becomes equality. Thus unit distance between folded strings is no larger than the
original weighted distance. A weighted budget of 2 permits folded unit distance at
most 2, independent of how many 0.3 substitutions occurred. Build the same bag/length
index on folded strings. This does not canonicalize identity or alter stored evidence;
verify every survivor using the original strings and published weighted scorer. Fold
pairs must be disjoint. No jurisdiction/state prefix, context or Soundex code gates a
candidate. Unsupported measures and ensembles need exhaustive verification until a
necessary bound has been separately proved.

## Lecture examples pinned by name

W8 means `Week-8 RDR.pptx`, physical slide numbers; W6–8 means
`Week-6-8 Data String Matching.pdf`, physical PDF pages. Tests in
`tests/record_match/test_blocking.py` and `test_blocking_oracles.py` use literal tokens.
Numbers below are candidate sets **before exact scoring**, unless marked final.

| Example | Lecture | Reproduced result |
|---|---|---|
| W8 slide 2, x1 full inverted index | {x3,x5} | {x3,x5} |
| W8 slide 3, Jaccard size t=0.9 | {x4,x5} | {x4,x5}; final matches ∅ |
| W8 slide 4, x1 subset Block/Jeevan/Cinema, O≥3 | {x3,x5} | {x3,x5}; final {x3} |
| W8 slides 5–6, global order + prefix index, O≥3 | {x3} | {x3} |
| W8 slide 7, x1/x3 position, O>4 | skip verification | ∅; upper bound 4; inclusive O≥4 retains x3 |
| W6–8 page 41, exhaustive Lake overlap table | rows (1,0,2), (2,2,3), (2,1,3) | same; strict >2 returns (x2,y6),(x3,y6) |
| W6–8 page 42, Lake Jaccard table | (x2,y5)=0.4; (x3,y4)=0.2 | **0.5; 0.4**; exact rows 1/4,0,1/2; 1/2,1/2,3/4; 2/5,1/6,3/5 |
| W6–8 page 45, vishwanathan/vishvnahtan bigrams, k=4 | counts 11,10; overlap 5; bound 3 | same; ordinary edit distance 4; candidate retained |
| W6–8 pages 49–50, Lake/Mendota inverted | {y4,y6} | {y4,y6} |
| W6–8 page 51, same query, O>2 | counts y4=1,y6=2 | final ∅ for >2; {y6} for ≥2 |
| W6–8 page 54, size t=0.8, Lake/Mendota | ∅ | ∅ |
| W6–8 page 56, query Lake/Monona/Area, subset Lake/Monona | {y4,y6} | **{y4,y5,y6}**; y5 contains Monona |
| W6–8 page 61, prefix index, x1, k=2 | {y6} | {y6}; final ∅ under printed >2 |
| W6–8 page 62, prefix index, x2, k=2 | {y4,y5,y6} | {y4,y5,y6}; final {y6} under >2 |
| W6–8 page 63, prefix index, x3, k=2 | {y4,y6} | {y4,y6}; final {y6} under >2 |
| W6–8 page 65, position, O>4 | skip verification | ∅; upper bound 4; inclusive ≥4 retains pair |

The W8 slide 3 postings mistakenly add x4 to Block; x4's literal set contains Building,
not Block. Size filtering still gives its stated answer. Building is absent from slide
2's posting table, but the x1 probe is unaffected. W8 slide 6 prints x3 as Cinema before
Agra despite its declared order Agra before Cinema; both tokens are in its length-two
prefix, so the answer is unaffected. W8 slide 7 uses O>4 while continuing a prior O≥3
exercise; these are separate requests, not permission to discard the inclusive match.

W6–8 page 42's (x2,y5) Jaccard cell is 0.4, but Monona/Area are shared and the
union has four tokens: 2/4=0.5. Its (x3,y4) cell is 0.2, but the sets share Lake and
Monona and have a five-token union: 2/5=0.4. Its 0.16 cell represents 1/6 with
truncation; exact comparisons never use that displayed decimal. Page 45's full
q-gram example reproduces (11,10 grams, overlap 5, lower bound 3), but the preceding
single w→v substitution must create “hv” and “va”, not “hv” and “vn”.

W6–8 page 56's y5 omission contradicts its own postings and subset rule. Page 59's
frequency table has malformed Research/University cells; counting literal sets gives
both frequency 1 and the printed rare-first order. Pages 61–63 print O>2 but use
k=2 / `|x|-1` prefixes, valid as a **looser** filter for that strict request. For >2,
exact verification still requires three common tokens. Page 65's line “4 > k” is false
at k=4; that is precisely why strict >4 can skip verification. The two length-three
suffixes shown there must not be used as a generic bound without respecting merge
positions and possible cross-prefix/suffix matches. Tests use the safe ordered merge.

## Runtime integration and trace

The provisional `rank_vehicles` now builds one folded edit index over current RTO
registration comparison strings and one over current ANPR read comparison strings.
Every eligible vehicle queries the ANPR index too. Equal comparison strings share
computations, then expand back to **every** native locator; this is not deduplication
of evidence. A request-local cache reuses frozen ANPR evidence objects with identical
read/distance/normalizer/channel across vehicles. Nothing survives the request.

Verification uses the same integer-tenths costs and exact eligible scores as the
original scorer. `bounded_edit_tenths` restricts DP to `|i-j| ≤ floor(budget/10)`
(insert/delete costs 10) and stops if a row minimum exceeds budget. It returns a
sentinel only for rejected pairs, never an approximate distance for a returned match.
The independent grid oracle checks every eligible distance and rejection on exhaustive
small alphabets. `rank_vehicles(..., exhaustive=True)` retains full unbounded scoring
as the ongoing differential oracle; it uses the same result-construction machinery.

`union_candidates` unions hypotheses/eligibility arms in the same candidate universe.
A `None` arm, or no arms, explicitly denotes an unproved scorer/ensemble and expands
to the entire universe with a reason. Jaro/Ratcliff/context-weighted eligibility has
no inherited edit or set bound. Future callers must use that fallback unless they
prove a necessary condition for their actual ensemble. A shared function name is not
a proof. `verify_candidates` runs any supplied full scorer/ensemble on the union,
excludes missing scores and records actual verified-pair count/time even for an
exhaustive fallback. The current provisional ranker has a single proved weighted-edit arm.

`VehicleMatches.retrieval` is a typed per-source trace: current source rows, indexed
native rows and distinct comparison values, projection/index build milliseconds,
score config version/digest, possible/candidate/verified pairs, matched native records,
verification milliseconds, and fallback reasons/counts. Each query includes named
filter stages and their candidate counts/times plus the blocking version. Pair counts
refer to distinct comparison strings; matched-record counts include all duplicates.
Verified pairs include request-local distance-cache hits. Verification time includes
threshold checking and expansion to locators; evidence construction/sorting is included
in the overall elapsed time. Source RPC/scan/JSON-validation time is separately exposed
as `sources[].latency_ms`; it is not falsely called pure database execution time.
No-response/incomplete/answered-empty semantics remain independent of retrieval.

## Reproducible local latency measurement

With the existing source stores running, run from the checkout:

```sh
uv run python tools/benchmark_blocking.py --mode original --rounds 4 --output /tmp/setu-before.json
uv run python tools/benchmark_blocking.py --mode indexed --rounds 4 --output /tmp/setu-after.json --compare /tmp/setu-before.json
```

The original mode reads the pre-task ranker from git at `f7d0f32`; it does not modify
the checkout. Both modes perform fresh HTTP source snapshots on every typed query.
The six published query strings cover dense matches, a second dense location,
OCR/prefix damage, and no-match. Each mode measures 24 sequential samples, including
projection, parsing, fresh index creation and all returned evidence. The comparison
checks source digests and a hash of **all** native values/locators, distances and
contexts. The benchmark retains only metrics and hashes, never source projections
or an index. No store is seeded or edited. Percentiles use nearest rank. Four samples
per query describe this local run; they do not estimate a production tail reliably.
Response serialization, transfer of the huge result to the GUI and browser rendering
are outside the measured interval. The tool states this in its output.


## Measured result: current local corpus

Recorded 2026-10-18 UTC (2026-10-19 local), on this checkout's existing synthetic
stores: **500 RTO registrations / 4,000 ANPR reads**, plus their current native context.
This is the actual local corpus, not a regenerated benchmark stand-in. RTO returned
1,560 total projection rows; ANPR returned 8,012, both complete under the 10,000-row
cap. No Part B demo insertion, seed, edit or reset was performed for measurement.
Original ranker: `f7d0f32`; indexed ranker: `be10c3f`. Both use the same published
weighted-baseline-1 config/digest. All 24 indexed samples matched the original full
native evidence/distance/context hash, and source digests stayed identical throughout.

Overall nearest-rank **p50: 1,284 → 892 ms; p95: 7,841 → 3,323 ms** across 24 samples
per mode. Per-query figures have four samples each; p95 is consequently their maximum.

| Typed query | Original p50 / p95 (ms) | Indexed p50 / p95 (ms) | Vehicles / ANPR evidence links |
|---|---:|---:|---:|
| `ZZ0AAA0001` | 7,067 / 7,841 | 3,083 / 3,305 | 175 / 239,564 |
| `ZZ0ABA0060` | 1,258 / 1,376 | 882 / 1,004 | 22 / 29,407 |
| `ZZ0AAA0499` | 7,132 / 9,584 | 3,080 / 3,834 | 175 / 234,949 |
| `ZZOAAAOOO1` | 1,029 / 1,445 | 779 / 928 | 14 / 19,079 |
| `Z0AAA0001` | 1,211 / 1,873 | 879 / 1,138 | 22 / 29,949 |
| `FARAWAY987654321` | 544 / 690 | 480 / 567 | 0 / 0 |

The dense query `ZZ0AAA0001` still returns **239,564 evidence links**. The corpus's
shared prefix makes folded q=2 filtering relatively weak: RTO survivors are 499/500
comparison strings, ANPR survivors 76,137/80,500 potential distinct-value pairs (about
5.4% fewer). There are only 460 distinct nonempty ANPR comparison strings among 4,000
native reads; all duplicate locators expand back into the output. The speedup combines
index-based lookup/expansion, bounded exact integer DP, symmetric distance memoization
and request-local frozen evidence reuse. It is **not an index-only speedup claim**.
The largest observed indexed sample was 3,834 ms. This does not measure full GUI
response serialization or browser rendering; a result this large can remain expensive.

The default weighted path had **zero fallback queries** in these 24 samples. A separate
forward-only control fetched the same current RTO projection for every sample, then
measured three fallback cases (four samples each, all **500/500** values verified):

| Forward-only fallback diagnostic | p50 / p95 including RTO HTTP scan/index/verification (ms) |
|---|---:|
| Unfolded weighted bound, budget 2 / minimum cost 0.3 | 115 / 147 |
| Jaro, no proved bound, threshold ≥0.8 | 98 / 142 |
| Illustrative 0.4 Jaro + 0.6 Ratcliff, no proved bound, threshold ≥0.8 | 125 / 144 |

Those control times are **not full vehicle+ANPR query times**. They demonstrate honest
exhaustive fallback and measured verification cost; the illustrative ensemble is not a
selected matcher. Every control's verified set also equalled a fresh exhaustive oracle.
Raw individual timings, counts, config/source/result hashes and source trace totals
are published in [blocking-latency.json](blocking-latency.json). The full per-query
stage traces were inspected during validation. No corpus/index is persisted.

This report describes the blocking measurements. Current five-source behavior and
contextual reranking are documented in [matching.md](matching.md), image input in
[ocr.md](ocr.md), and the frozen method selection in [benchmark.md](benchmark.md).
The Part A schema matcher uses its separate published configuration.
