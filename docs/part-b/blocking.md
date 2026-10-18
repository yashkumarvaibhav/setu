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
a valid lower bound on **every nonzero operation cost**; a lie is not a proved filter.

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

W6–8 page 56's y5 omission contradicts its own postings and subset rule. Page 59's
frequency table has malformed Research/University cells; counting literal sets gives
both frequency 1 and the printed rare-first order. Pages 61–63 print O>2 but use
k=2 / `|x|-1` prefixes, valid as a **looser** filter for that strict request. For >2,
exact verification still requires three common tokens. Page 65's line “4 > k” is false
at k=4; that is precisely why strict >4 can skip verification. The two length-three
suffixes shown there must not be used as a generic bound without respecting merge
positions and possible cross-prefix/suffix matches. Tests use the safe ordered merge.
