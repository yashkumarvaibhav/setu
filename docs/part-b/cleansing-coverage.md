# Cleansing coverage — SETU-0074

This extends the SETU-0070 Apply/Undo workflow under B§8 and course C§18–C§19.
The [full measurement](cleansing-coverage-results.json) uses the same generator, labelled
manifest, three owning registries, field equality and authenticated HTTP Apply/Undo as
[SETU-0070](cleansing-apply-results.json). Expected values are read only by the offline tool.

## Versioned vehicle knowledge

`config/cleanse/dictionaries.json` is `cleanse-dict-4`, with policy `coverage-2`:
38 canonical makes, 191 models, 16 base colours and 12 body classes; 15 make aliases,
8 model aliases and 34 colour aliases. All previous synthetic entries remain. The
28 real make families include the requested Indian passenger brands, two-wheelers and
commercial makers. This is a bounded hand-curated vocabulary, not an exhaustive catalogue.

Examples include Hyundai CRETA, Maruti Suzuki SWIFT, Royal Enfield CLASSIC 350,
Tata ACE, Ashok Leyland DOST and Eicher PRO 3015. The source links in the dictionary
record official vocabulary references. For example, Maruti's [Swift page](https://www.marutisuzuki.com/arena/swift)
names Pearl Arctic White, Magma Grey and Splendid Silver; Hyundai's
[Creta brochure](https://www.hyundai.com/content/dam/hyundai/in/en/data/brochure/creta-suv-brochure.pdf)
provides Polar White, Phantom Black and Typhoon Silver; Tata's
[commercial range](https://trucks.tatamotors.com/) supplies Prima, Signa and Ultra.
These are product terms, not persons or registry records. Marketing names map only when
an explicit single-colour alias is published. Two-tone descriptions retain both colours
and abstain; no rule strips a roof colour or an unexplained token.

Parsing, standardisation and validation remain distinct. Leading make phrases are
parsed before interpreting the remaining model: `Hundai Creta` records both HYUNDAI and
CRETA; `Maruti Suzki Swfit` records MARUTI SUZUKI and SWIFT. Raw text, phrase evidence,
all residue, canonical alternatives and make-family compatibility stay in the proposal.
Case/spacing alone are clean and are not rewritten. Missing values remain missing.

New exceptions are acquired by `add_rule`, checked against frozen cornerstones, and
traced through the existing except/else trees. An independent witness can still support
the existing published fuzzy policy. Without one, a spelling proposal needs a unique
nearest value within one ordinary edit or one adjacent transposition, at least four
non-space characters, and the published 0.05 score margin. Known make/model mismatch,
one contrary witness, or several disagreeing witnesses blocks correction. Approximate
text never establishes a vehicle identity or files a case. Weights remain hand-set;
no learned matcher, dependency or Part A schema-weight change was added.

The knowledge store appends the supported dictionary upgrade; it retains earlier
versions, operator rules and drafts. A prior draft becomes stale and must be acquired
again on the new version before publication. The upgrade also rebuilds dictionary-derived
target features from each preserved raw cornerstone and its recorded context, so legacy cases missing new features cannot hide
a regression. A regression refuses the upgrade with the original file intact. Knowledge
publication never changes a source.

## What the original residuals meant

The 180 truth residuals after SETU-0070 divide into general families:

- 100 plate readings: 71 ANPR and 29 insurance values lack the complete image/identity/
  context evidence needed for a supported plate repair.
- 32 absent descriptors: eight each of make, model, colour and body. No guesses fill them.
- 24 contradictory ANPR descriptors: eight each of make, model and colour. Correcting
  to the registry automatically would erase independent dissent.
- 16 RTO spelling values: eight `BULE`, eight `TSET MODEL`, with no usable linked ANPR
  witness. Bounded dictionary spelling rules now cover the general transposition cause.
- Eight wrong but canonical body values have no independent RTO body witness. They
  remain an explicit missed-detection family; vocabulary alone cannot discover truth.

The 247 clean review flags divide into 235 well-formed ANPR plates without an RTO
identity, plus 12 correct RTO descriptors contradicted by the observations. The first
family is now **Identity unverified**, separate from noise. The second remains a
legitimate conflict review; the system cannot know from the recorded disagreement
which side is correct. Neither family is silently removed or relabelled clean.

## Measurement

Both runs start with **24,098 scored fields, 399 truth anomalies and 638 listed review items**. After each complete cleanse:

| Metric | SETU-0070 | SETU-0074 |
|---|---:|---:|
| Listed review items (legacy flags) | 419 | 403 |
| Truth residuals | 180 | 164 |
| False corrections | 0 | 0 |
| Truth abstentions | 172 | 156 |
| Missed canonical-body detections | 8 | 8 |
| Correct repaired fields | 219 | 235 |
| Source transactions | 163 | 171 |

The current 403 review items comprise **136 noise/conflict flags, 32 missing values and 235 unverified identities**. The 235 clean orphan plates remain visible as unverified rather than noise. Clean noise/conflict flags fall from 247 to 12; the remaining correct RTO values are genuinely contradicted by other recorded evidence. This reclassification is separate from the 16 additional correct repairs.

All **171 inverse audits** restored the three native projection digests exactly. False corrections on previously clean fields are also zero. Individual stale-witness conflicts required fresh scans/reviews; no unknown write was automatically retried.

Remaining truth families are explicit:

| Attribute | Status | Why retained | Count |
|---|---|---|---:|
| body_type | missing | missing context | 8 |
| body_type | undetected | undetected canonical | 8 |
| colour_seen | conflict | witness conflict | 8 |
| colour_seen | missing | missing context | 8 |
| make_seen | conflict | witness conflict | 8 |
| make_seen | missing | missing context | 8 |
| model_seen | conflict | witness conflict | 8 |
| model_seen | missing | missing context | 8 |
| plate_text | unresolved | plate evidence insufficient | 71 |
| vehicle_regn | unresolved | plate evidence insufficient | 29 |

Every queued image page was attempted in the final stable sweep. The aggregate report converts a first-page deferred assessment to insufficient plate evidence when no page supplied a supported proposal; the live page still accurately reports its own deferred images. The raw run is retained in coordination evidence.

**All 31 pinned evaluator inputs pass** (46 evaluator/migration/safeguard checks in pytest).

| Field | Input | Recorded make | Expected outcome |
|---|---|---|---|
| model | Hundai Creta | Hyundai | proposed CRETA |
| make | Hundai | unknown | proposed HYUNDAI |
| model | Maruti Suzki Swfit | Maruti Suzuki | proposed SWIFT |
| model | Swfit | Maruti Suzuki | proposed SWIFT |
| colour | WHT | unknown | proposed WHITE |
| colour | BLK | unknown | proposed BLACK |
| colour | SLVR | unknown | proposed SILVER |
| colour | GRY | unknown | proposed GREY |
| colour | Pearl Arctic White | unknown | proposed WHITE |
| colour | Polar White | unknown | proposed WHITE |
| colour | Midnight Black | unknown | proposed BLACK |
| colour | gray | unknown | proposed GREY |
| model |   cReTa   | Hyundai | clean  |
| make |  maruti   suzuki  | unknown | clean  |
| model | Royal Enfield Classic 350 | Royal Enfield | proposed CLASSIC 350 |
| model | Tata Ace | Tata | proposed ACE |
| model | Creta | Toyota | conflict  |
| model | Hyundai Creta | Toyota | conflict  |
| model | Swfit | Toyota | conflict  |
| colour | Pearl Arctic White | unknown | conflict  |
| model | Uncatalogued Prototype | Hyundai | unverified  |
| colour | Mystic Aurora | unknown | unverified  |
| colour | BLU_EVAL | unknown | unresolved  |
| colour | BULE | unknown | proposed BLUE |
| model | TSET MODEL | unknown | proposed TEST MODEL |
| colour | missing | unknown | missing  |
| colour |     | unknown | missing  |
| model | GT | TESTMAKE_B | proposed GRAN TOURISMO |
| model | GT | TESTMAKE_A | proposed GRAND TOURER |
| colour | White Black | unknown | unresolved  |
| colour | Pearl Arctic White with Midnight Black Roof | unknown | unresolved  |

The legacy `detected_anomalies` key counts every listed review item, including missing
and unverified. It is retained for exact comparison with SETU-0070. The new `noise_flags`,
`missing` and `unverified` counters expose that aggregate's categories; a drop in noise
flags from reclassification is not counted as a repair. `detection` retains the legacy
all-review precision/recall; `noise_detection` excludes missing and unverified.

Every remaining item includes its native locator, current value, status and reason;
every truth residual additionally has an offline expected value and fixture. None of
these expected values enters a request or role image. On `/cleanse`, current per-item
reasons and grouped counts explain what can be applied, what is missing, what lacks a
verified identity, where witnesses conflict, and which image checks are deferred. Detailed cards are paged
50 at a time with **Next 50 review items** / **Previous 50 review items**. Counts and
reason totals cover the entire scan; each page change reads current data again.
A dead/capped source remains **Results incomplete**, never clean. The page also discloses
the canonical-value detection limit that only offline truth can quantify.

## Reproduce and inspect

On a disposable installation with Part A and all three source-local Part B slices:

```bash
uv run pytest tests/cleanse/test_evaluator_coverage.py -q
uv run python tools/cleansing_rehearsal.py --task SETU-0074 --apply --undo \
  --output docs/part-b/cleansing-coverage-results.json
```

The three source write keys must be configured on main. The harness rejects read-only
setup before scanning and refuses a quality report when every reviewed write conflicts.
It checks source coverage before scoring, stops on an unknown write outcome,
re-scans after stale witness conflicts, and undoes successful transactions in reverse.
It is an offline assessment tool; it is excluded from the application image with the
truth-bearing JSON reports. Ordinary operator corrections and audits must be preserved
before setting up a disposable measurement installation.

The pinned cases cover the owner's five examples, abbreviations/case/spacing,
commercial/two-wheeler vocabulary, dual tones, mismatches, missing and unknown values,
both synthetic GT branches, contrary witnesses and multiple-witness disagreement.
The page was rendered in both themes and checked with keyboard focus visible. Real-world
accuracy, physical multi-laptop deployment and the later GUI overhaul are not claimed.
