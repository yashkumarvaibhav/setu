# Part B similarity measures — conventions and lecture reproduction

`record-measures-1` implements the nine numeric components and two phonetic code
functions in [`record_match.measures`](../../src/record_match/measures/). It uses only
the Python standard library. This is component evidence, with no selected winner,
combination weights, retrieval strategy or identity decision. The existing provisional
search still uses its original `record-matcher.toml` and implementation. Part A's
`matcher.toml` and schema matcher are separate and unchanged.

The definitions follow the course's W6–8 **Data and Text Matching** deck, PDF pages
16–37, and C§14–C§15. Page references below are PDF page numbers: the deck has a few
inconsistent printed footer numbers. The deck's worked values are reproduced when
they follow its formula. Differences and underspecified choices are explicit below.

## Calling the pure library

From the repository root, run `PYTHONPATH=src uv run python` and paste:

```python
from dataclasses import asdict, replace
from pathlib import Path
from record_match.measures import (
    compare_numeric, fit_tfidf, jaro_winkler, levenshtein,
    load_measure_config, soundex, tfidf_cosine,
)

cfg = load_measure_config(Path("config/record-measures.toml"))
assert levenshtein("dva", "dave", config=cfg).distance == 2
assert soundex("Banarjee", config=cfg).code == "B562"
assert round(jaro_winkler("Vishwanathan", "Vishvnahtan", config=cfg).value, 7) == 0.9084848

# Corpus fitting is explicit and separate from comparison. In an evaluation,
# use only the permitted frozen corpus, never labels or held-out query strings.
corpus = fit_tfidf(["dave", "dav"], representation="qgrams", config=cfg)
components = compare_numeric("dave", "dav", corpus=corpus, config=cfg)
assert components.overlap.value == 3
assert components.jaccard.value == 0.5
assert len(asdict(components)) == 9

# Reproduce the lecture's deliberately two-document corpus and unsmoothed log IDF.
documents = ["Data Mining Techniques", "Database Mining Methods"]
lecture_cfg = replace(cfg, idf_mode="log")
lecture_corpus = fit_tfidf(documents, config=lecture_cfg)
assert tfidf_cosine(*documents, corpus=lecture_corpus).value == 0.0
```

Individual calls are `levenshtein`, `weighted_levenshtein`, `jaro`, `jaro_winkler`,
`overlap`, `jaccard`, `dice`, `tfidf_cosine` and `ratcliff_obershelp`.
`soundex` and `plate_soundex` produce codes rather than numeric similarity.
`q_grams` and `word_tokens` expose the representations. `compare_numeric` returns
a frozen `NumericComparisons` dataclass with exactly the nine independent components.
Its cosine uses the explicitly supplied corpus's own representation/configuration;
it need not use the same representation as the q-gram set components.

## Typed evidence and configuration

Each numeric result is a frozen, typed dataclass with `measure`, `value`, `missing`,
`explanation`, `config_version` and `config_digest`. Normalized similarities are in
[0,1]. `overlap.value` is an integer count and can exceed 1. Edit results additionally
carry distance and normalization length. Jaro exposes its radius, matching sequences,
match count, ordered mismatch count and half-mismatch transpositions. Winkler carries
that complete Jaro result and the capped prefix length/boost decision. Set results
carry the exact sorted token sets, intersection and union. Cosine exposes each term's
TF, DF, IDF and weighted value, both norms, dot product, unseen terms and corpus digest.
Ratcliff exposes matched blocks as original left/right offsets and lengths, sorted
by left offset. Code results have their code, a missing flag, an explanation and both
configuration identifiers; plate codes also retain the labelled raw runs.

[`config/record-measures.toml`](../../config/record-measures.toml) publishes variable
settings and fixed convention names. `load_measure_config(path)` rejects missing or
unknown settings, unsupported fixed definitions, wrong types and invalid ranges.
The frozen executable defaults are tested against that file. Loading is explicit;
imports and measure calls do not read files, make network calls or use any source
store. The Docker context explicitly includes this public config file.

The SHA-256 `config_digest` hashes the parsed settings **and** the fixed conventions,
not TOML formatting or comments. Explicit `q`, padding, IDF or representation overrides
are reflected in the effective config digest. A new convention requires a version
change; benchmark selection/freezing remains SETU-0068. No new package is required.

Character comparisons operate on Unicode code points and preserve case, whitespace
and punctuation. They do not strip metadata, normalize Unicode forms, fold case or
change `canon_vrn`. Callers select their representation explicitly. Word TF-IDF uses
Unicode `casefold()` followed by whitespace splitting; it retains punctuation and
does no stemming or stopword removal. Ordinary Soundex intentionally accepts only
ASCII-letter words, and the plate extension only ASCII alphanumerics. Invalid input
raises `ValueError`; callers tokenize/normalize separately.

## Missing, empty and zero-vector inputs

- `None` means a missing input. Even `None`/`None` yields `value=None`, with `missing`
  naming the absent side(s). Missingness is never agreement. A valid present side's
  token/vector evidence may still be included. Soundex's missing code is `None`.
- Two present literal empty strings yield 1 for normalized similarity; one empty and
  one nonempty yields 0. Edit distance is respectively 0 or the nonempty length.
- Empty strings generate **no q-grams**, even with padding. Their raw overlap is 0;
  Jaccard and Dice empty/empty are 1 by explicit convention, not a division by zero.
- Cosine returns 0 whenever either vector has zero norm, except literal `""`/`""`
  returns 1. Thus an identical nonempty unseen string, an identical all-common string
  under log IDF, or two whitespace-only word inputs do **not** establish agreement.
  `zero_norm` remains true even in the explicit empty/empty exception.
- Empty phonetic input yields a present empty code `""`, not a padded code for a
  nonexistent initial letter. Codes never imply identity, including empty codes.

## Exact definitions

### Plain and OCR-weighted Levenshtein — pages 16–19

The dynamic program uses `D(i,0)=i`, `D(0,j)=j` and the minimum of deletion,
insertion and substitution at each cell. Plain costs are 1, 1 and 0 for equality / 1
otherwise. An adjacent swap costs two edits: this is **not** Damerau-Levenshtein.
Time is O(mn), auxiliary memory O(min(m,n)) using a rolling row. Similarity is
`1-distance/max(m,n)` with the empty exceptions above.

The weighted variant uses the same recurrence and unit insertion/deletion/ordinary
substitution. Only the bidirectional configured pairs `O↔0, I↔1, S↔5, B↔8, Z↔2`
cost 0.3 by default. Pair membership must be disjoint: otherwise a cheap A→B→C
chain could undercut the stated direct A→C cost and invalidate the recurrence's
minimum-transformation-cost interpretation. Overlapping pairs are rejected.
Case stays significant, so `o/0` costs 1 unless the caller first
chooses to uppercase. The cost is validated in [0,1], keeping the max-length bound
compatible with the normalized similarity. The 0.3 baseline is hand-set, not learned
or asserted to win. This new implementation does not import or modify Part A's
resolver, its published costs, or the provisional search.

### Jaro and Jaro-Winkler — pages 20–22

The inclusive matching radius is `max(0, floor(max(m,n)/2)-1)`. Scan the shorter
string first; for equal lengths scan the lexicographically smaller string first.
For each position choose the earliest unused equal character inside the window.
This canonical orientation makes repeated-character tie handling reproducible and
symmetric. Return matching sequences in the caller's original left/right order.

Let `c` be the number of matches and `h` the mismatching positions in those ordered
sequences. Then `t=h/2` and `J=(c/m+c/n+(c-t)/c)/3`. Halve **once**, not twice.
No matches gives 0 except empty/empty. Fractions are combined exactly before the
final float conversion, so a mathematical score of 0.7 stays at the strict gate.

`JW=J+l*p*(1-J)`, with `l=min(common_prefix_length,4)` and `p=0.1`. Boost only
when `J>0.7`; the equality case is not boosted. No intermediate score is rounded.
The deck specifies the prefix formula and weight, but not this cap/gate/tie policy.
The selected variant follows C§14.2/D-055; long shared plate prefixes can inflate
similarity and are not identity evidence.

### Padded q-gram set overlap, Jaccard and Dice — pages 24–26

Default q=2, with q=3 a predeclared benchmark comparison. Add q−1 `#` characters
at **each** boundary of each nonempty string, then take all length-q windows.
`#` is reserved: input containing it is rejected, rather than silently aliasing an
input character with padding. A different single-character marker can be configured.
`q_grams` supports any positive integer q, but that does not expand the benchmark's
predeclared q=2/q=3 comparison. Convert windows to sets: repeated grams collapse.

For sets A and B, overlap=`|A∩B|`, Jaccard=`|A∩B|/|A∪B|`,
Dice=`2|A∩B|/(|A|+|B|)`. Raw overlap is unbounded. A later blocking task must not
apply multiset bounds to these deduplicated sets without proving the bound.

### Corpus-based TF-IDF cosine — pages 27–31

`fit_tfidf(documents, ...)` materializes an explicit, nonempty corpus of documents.
N counts documents (including empty documents), and DF counts documents containing
each term **once**, regardless of repetitions. Query TF is raw occurrence count.
Word or character-q-gram bags retain repetition, unlike q-gram sets. The fitted
corpus stores immutable, sorted DF statistics and its effective settings.

Three named modes are available: default `smoothed_log` is
`1+ln((N+1)/(df+1))`; lecture `log` is `ln(N/df)`; lecture `ratio` is `N/df`.
The vocabulary is frozen at fit time: unseen query terms have df=0, weight=0 in
**all** modes, and are reported separately. We never divide by zero, invent corpus
documents or refit on comparison queries. A corpus with no documents is rejected.

Term weight is `tf*idf`. Cosine is the dot product divided by both L2 norms.
Positive finite inputs give a nonnegative value; floating-point boundary error is
clamped to [0,1]. Zero-norm handling is explicit above, so cosine identity is only
asserted for nonzero vectors. The corpus digest hashes the sorted multiset of
represented documents (including term multiplicity and duplicate/empty documents)
and effective configuration. Document order does not change it. It contains no
ground-truth labels, and it identifies this supplied corpus, not a corpus chosen by
the library. Persisting and freezing the benchmark's permitted corpus is later work.

### Recursive Ratcliff-Obershelp — pages 33–34

Find a longest common **contiguous** block. Among equal longest blocks choose the
earliest left start, then earliest right start. Partition both inputs at that block
and recursively process their left portions and their right portions. Continue down
to length-one blocks; no heuristic cutoff, `difflib` or autojunk is used. An explicit
stack implements the recursive partition to avoid Python's recursion-depth limit.
Return `2*M/(m+n)` where M is the sum of nonoverlapping matched block lengths.

This is not longest common subsequence. A rolling-row substring DP is used per
partition; there is no claimed O(mn) bound for the entire recursive algorithm.
The chosen tie rule can be **directional**: `tide/diet=0.25`, `diet/tide=0.5`.
No symmetry property is asserted for Ratcliff. Later evaluation must preserve or
explicitly name its orientation rather than silently symmetrizing it.

### Word Soundex and digit-preserving plate extension — pages 36–37

For a nonempty ASCII word, uppercase and retain the first letter. Its consonant code
participates in duplicate suppression. Remove subsequent H/W without breaking a
run. Map `BFPV→1, CGJKQSXZ→2, DT→3, L→4, MN→5, R→6`. Vowels AEIOUY break
duplicate-code runs; consecutive equal consonant codes emit one digit. Take three
digits after the initial, truncating or padding with zeros.

The separately named `plate_soundex` groups adjacent letter and digit runs.
Letter runs get ordinary word Soundex with an `L:` label; digit runs retain every
literal digit, including leading zeros, with a `D:` label. Join labelled runs with
`|`. For example, `ZZ0AAA0001 → L:Z000|D:0|L:A000|D:0001`.
`B12` and `BF12` collide phonetically while `B12` and `B13` do not; none of these
codes establishes literal equality. Both result types expose `identity_evidence=False`.

## Worked lecture values and named tests

The tests are in `tests/record_match/test_sequence_measures.py`,
`test_token_phonetic_measures.py` and `test_measure_contract.py`.

- Pages 16–17, `test_slide_16_17_david_smiths_four_edits`:
  `David Smiths / Davidd Simth`, distance **4**, similarity **2/3 = 0.666666667**,
  rounded to the deck's **0.67**. Both lengths are 12, including the space.
- Page 19, `test_slide_19_dva_dave_entire_prefix_table`: distance **2**, similarity
  **0.5**. Every cell of the literal worked table is asserted:

  ```text
          ∅  d  a  v  e
      ∅   0  1  2  3  4
      d   1  0  1  2  3
      v   2  1  1  1  2
      a   3  2  1  2  2
  ```

- Page 21, `test_slide_21_jon_john_and_jon_ojhn`:
  `jon/john`, c=3, h=0, **11/12 = 0.916666667**, rounded **0.917**;
  `jon/ojhn`, c=3, h=2, **29/36 = 0.805555556**, rounded **0.81**.
- Page 22, `test_slide_22_vishwanathan_exact_arithmetic_not_rounded_intermediate`:
  `Vishwanathan/Vishvnahtan`, lengths 12/11, radius 5, edit distance **4**,
  c=10, h=4. Jaro **839/990 = 0.847474747**; capped prefix l=4, p=0.1,
  Winkler **1499/1650 = 0.908484848**. See rounding discrepancy below.
- Pages 25–26, `test_slides_25_26_dave_dav_padded_sets`:
  `dave/dav`, overlap **3**, Jaccard **3/6 = 0.5**. Dice **6/9 = 0.666666667**
  follows its formula; the deck lists Dice but has no worked Dice value.
- Pages 29–30, `test_slides_29_30_log_idf_mining_common_term_has_zero_weight`:
  the exact two-document Mining corpus, `log` IDF, cosine **0.0**. The only shared
  word `mining` has df=N=2 and ln(1)=0. The default smoothed mode is a different
  declared variant: **1/(2*(1+ln(1.5))²+1) = 0.201993092**.
- Page 34, `test_slide_34_mathematics_matematica_recursive_blocks`:
  `MATHEMATICS/MATEMATICA`, matched `MAT` plus `EMATIC`, M=9,
  **18/21 = 0.857142857**, rounded **0.857**.
- Pages 36–37, `test_slides_36_37_banarjee_benerji_soundex`:
  `Banarjee`, `Benerji` and `Banergi` all yield **B562**.

## Deck discrepancies and underspecified conventions for the viva

1. **Page 20 gives two different Jaro windows.** The min-length/2 wording and
   max-length/2−1 wording are not equivalent. Use the standard integer max-length
   radius above. `ab/acb` distinguishes them: our radius 0 gives c=1 and J=11/18;
   min-length/2 radius 1 would give c=2 and J=8/9. This is pinned in
   `test_slide_20_conflicting_windows_use_max_floor_minus_one`.
2. **Page 20's transposition wording is ambiguous.** It informally calls an unmatched
   character a transposition, but its page-21 worked example uses h=2 ordered
   mismatches then halves once. Unmatched characters affect c, not h. We expose both
   h and t=h/2, and implement the formula used by the self-consistent example.
3. **Page 22 rounds Jaro before reporting Winkler.** The printed Jaro 0.847 is correct
   to three decimals. Using it in `0.6*J+0.4` gives exactly the printed 0.9082.
   Using the unrounded formula gives 0.908484848, which rounds to **0.9085** at four
   decimals. We preserve precision, with a test that explicitly rejects 0.9082 as
   the exact result. The lengths, edit distance and matching sequences agree.
4. **Winkler cap/gate and Jaro tie pairing are not fully specified.** The deck's
   claim about helping a low Jaro score is broader than the declared `J>0.7` variant.
   C§14.2/D-055 supply l≤4, p=0.1 and the strict gate. The exact 0.7 case and a long
   shared prefix are tested. The canonical scan policy is published above.
5. **Pages 28–30 offer different IDF variants.** N/df and ln(N/df) are both stated;
   the worked zero-cosine example specifically uses the latter. Neither equals our
   task's explicitly requested smoothed `1+ln((N+1)/(df+1))` default. All three are
   separately callable and versioned. This is a variant difference, not a failed
   arithmetic reproduction. Corpus scope, unseen terms, tokenization and zero norms
   are additional explicit Setu conventions rather than assumptions hidden in code.
6. **Page 33 leaves the recursive stopping size and ties unspecified.** Use minimum
   nonempty block length 1 and earliest-left/earliest-right ties (C§14.3). The page-34
   worked example agrees. Directionality under other ties is pinned by `tide/diet`.
7. **Page 37 does not spell out first-letter duplicate suppression.** Its Banarjee
   example cannot distinguish this choice. We follow the ordinary convention required
   by the task: `Pfister=P236`, `BHB=B000`, `BAB=B100`. H/W removal and vowel-run
   separation are explicit; no phonetic-code equality is used as plate equality.
8. **Page 10's normalization example still has unequal strings.** Its displayed
   `mukeshkumarmohania` and `mukeshkumarmohaniya` differ by one inserted `y`.
   Case/space normalization alone cannot make them exactly equal. The discrepancy
   is pinned in `test_slide_10_normalization_does_not_erase_mohania_mohaniya_difference`.
9. **Page 27's motivational inequality is reversed for the displayed strings.**
   With x=`Apple Corporation, CA`, y=`IBM Corporation, CA`, z=`Apple Corporation`,
   plain edit similarity gives s(x,y)=16/21 < s(x,z)=17/21. Our padded-bigram
   Jaccard gives 14/24 < 16/21. Thus the stated s(x,y)>s(x,z) claim does not hold
   under either of these definitions. TF-IDF's general rare-term motivation still
   holds, but a corpus is needed for a numerical TF-IDF conclusion. These literal
   values are pinned in `test_slide_27_apple_motivation_inequality_is_reversed_for_stated_examples`.

The source deck's page-18 recurrence and page-31 cosine formula are images missing
from the text dump; C§14.1/C§15.2 record their prior rendered verification. This
implementation uses those explicit formulas, not a guessed extraction. We do not
claim this work is an audit of every slide outside the implemented measures.

## Verification and scope

Run `uv run pytest tests/record_match` for lecture reproduction, fixed/corpus config
contracts, repeated-character pairing, missing/empty inputs, independent hand-derived
tables and edge cases, plus the existing provisional search/edit/outage regressions.
Sequence/set/vector symmetry and identity are asserted only where supported;
Ratcliff's directional ties and cosine's zero vectors are explicit exceptions.

No acceptance item was cut. OCR/image handling, blocking, benchmark corpus selection,
winner/threshold/weight selection, all-source matching, GUI work and cleansing are
their later tasks. This library alone makes no accuracy claim or operational decision.
