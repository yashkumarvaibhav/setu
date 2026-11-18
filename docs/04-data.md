**Rubric item 4 — populating the data sources.**

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

Five isolated stores, one seeded generator, and a cohort design that makes every verdict
reachable. Every count in this document is checked against the running stores by
`tests/manage/test_docs.py`; if a loader or the generator changes, this file fails rather
than quietly becoming wrong.

## How the data is produced

```
bin/setu seed
```

One command, one RNG seed (`65601`), committed. Re-running reproduces the corpus byte for
byte. It writes five per-source datasets to `var/corpus/` and then runs **five separate
loaders**, each opening only the store it owns.

There is deliberately **no shared staging table**. A single loader writing to two sources —
or one staging schema every source is filled from — would concede exactly the isolation the
assignment is testing. The five loaders run one after another as a convenience for the
operator; they share no code path to a database and no source module imports another.

Plate values are written into each source **in that source's own format** by that source's
own loader. Nothing downstream may assume a canonical form on the wire.

## What is in each store

| Source | Engine | Distinct vehicles | Rows |
|---|---|---|---|
| `anpr` | SQLite | 460 | `plate_reads` 4000, `cameras` 12, `observed_vehicle` 4000 |
| `insurance` | MariaDB | 430 | `policy` 620, `insurer` 5, `claim` 30 |
| `rto` | PostgreSQL | 500 | `registration` 500, `owner` 480, `fitness` 500, `hypothecation` 80 |
| `theft` | SQLite | 45 | `theft_report` 20, `scrappage` 25 |
| `morth` | filesystem JSON | 40 | `enforcement_case` 40, `challan` 20 |

Those are **seed** counts (`bin/setu seed`). After STP files a case, live `morth`
holds one extra `enforcement_case`; that write is not a generator change, and
`tests/manage/test_docs.py` reseeds before it counts.

560 distinct vehicles across the federation, of which 500 are registered. Verify with
`bin/setu coverage`, which also prints how many sources hold each vehicle:

```
  5 of 5 sources       3
  4 of 5 sources      61
  3 of 5 sources     284
  2 of 5 sources     152
  1 of 5 sources      60
```

`rto.owner` holds 480 rows for 500 vehicles because twenty owners hold two vehicles each —
`§12` needs a real owner-level duplicate rather than two people who happen to share a name.

## The cohorts

Data is generated so that each verdict has vehicles that land on it, plus the awkward cases
that make the demo honest. Tests assert against **named** vehicles, never against row counts,
so a cohort that changes size does not silently break an unrelated assertion.

| Cohort | n | What it proves |
|---|---|---|
| Clean insured | 180 | the happy path |
| Expired < 30 days | 45 | `EXPIRED`, and that recency matters |
| Expired > 1 year | 60 | `EXPIRED`, long lapsed |
| Never insured | 70 | `UNINSURED` — absent from `insurance` entirely |
| Stolen, unrecovered, still sighted | 12 | theft overrides insurance standing |
| Stolen then recovered, still sighted | 8 | the recovery rule must **not** override |
| Cancelled policy only | 15 | `NOT_COVERED`, distinct from `EXPIRED` |
| Future policy, not yet started | 10 | `NOT_COVERED`, the other way |
| Scrapped, still sighted | 15 | the strongest suspicion signal in the system |
| Overlapping policies | 20 | data fusion has real conflicting input |
| Sighted, not in `rto` | 25 | unregistered or misread |
| OCR-corrupted plates | 35 | fuzzy identity resolution |
| Owner with two vehicles | 20 | owner-level resolution |
| Insured but never sighted | 90 | a vehicle can be known without being seen |

Named fixtures, usable directly with `bin/setu inspect`:

| Fixture | Plate | Cohort |
|---|---|---|
| `FIXTURE_CLEAN_INSURED` | `ZZ0AAA0001` | insured, the happy path |
| `FIXTURE_EXPIRED_LT_30` | `ZZ0AAA0002` | expired inside 30 days |
| `FIXTURE_NEVER_INSURED` | `ZZ0AAA0004` | never insured |
| `FIXTURE_STOLEN_UNRECOVERED` | `ZZ0AAA0005` | stolen, still on the road |
| `FIXTURE_STOLEN_RECOVERED` | `ZZ0AAA0006` | recovered — must not be penalised |
| `FIXTURE_CANCELLED_ONLY` | `ZZ0AAA0007` | cancelled policy only |
| `FIXTURE_FUTURE_ONLY` | `ZZ0AAA0008` | policy has not started |
| `FIXTURE_SCRAPPED_STILL_SIGHTED` | `ZZ0AAA0009` | scrapped, still sighted |
| `FIXTURE_OVERLAPPING_POLICIES` | `ZZ0AAA0010` | two live policies at once |
| `FIXTURE_OCR_CORRUPTED` | `ZZ0AOI1508` | one OCR substitution |
| `FIXTURE_SIGHTED_NOT_IN_RTO` | `ZZ9ZAA0001` | seen, never registered |

## The gaps are the design

Not every vehicle appears in every source, and that is the point. Three cohorts exist
specifically to be missing, and `bin/setu coverage` checks each one against the source it
should be missing from:

| Cohort | n | Absent from | Why |
|---|---|---|---|
| `never_insured` | 70 | `insurance` | no policy was ever written — this is what `UNINSURED` is made of |
| `sighted_not_in_rto` | 25 | `rto` | seen on the road, never registered |
| `insured_no_anpr` | 90 | `anpr` | a vehicle can be known without being seen |

A vehicle missing from a source is **signal**, and it is not the same thing as a source that
failed to answer. A store that is unreachable contributes nothing and says so; it never
contributes an empty result that reads as "holds no record". That distinction is enforced in
`bin/setu inspect` and `bin/setu coverage` and pinned by tests, because collapsing it is what
turns a database outage into a fine issued to a citizen who did nothing wrong.

## Synthetic data only

Plates come from the reserved test block `^ZZ[0-9][A-Z][A-Z]{2}[0-9]{4}$`. `ZZ` is not a
MoRTH-issued state or union-territory code, so no generated plate can collide with a real
registration. Owner names, father's names, addresses, mobile numbers, chassis numbers, engine
numbers, policy numbers and FIR numbers are all generated. No real person, vehicle, policy or
case appears anywhere in this repository, and none ever will.

## Part B noisy fixtures

The counts and named fixtures above describe the reproducible **Part A baseline**.
Fresh portable source volumes additionally receive the separate 98-vehicle Part B
set. Existing volumes are migrated in place without row generation or reseeding.
The complete cohort sizes, offline labels/splits/hashes, smoke generation and
explicit insert-only installation for retained volumes are documented in
[`part-b/data.md`](part-b/data.md). Runtime source rows contain recorded noise only.

## Part C extension rows and documents

The extension tables (`docs/03-schemas.md`, *Part C extension tables*) are generated by
`src/sources/generator/context.py` from a random stream independent of the Part A stream, so no Part A
value moves, and written beside their Part A slices (`var/corpus/<source>/…`). Loaders treat them as
optional: an older corpus slice loads with them empty.

| Source | Extension rows |
|---|---|
| `anpr` | `speed_violation` 626, `violation_notice` 430 |
| `insurance` | `surveyor` 10, `claim_assessment` 30 |
| `rto` | `ownership_transfer` 120 |
| `theft` | `theft_investigation` 20, `recovery_event` 8, `scrap_inspection` 25 |
| `morth` | `officer` 6, `case_action` 86, `challan_payment` 8 |

`recovery_event` exists only for the eight recovered thefts; a claim is assessed by a surveyor of the
policy's own insurer; every named context fixture (`ZZ0AAA0001`, `…0005`, `…0006`, `…0009`, `…0012`) has
at least one violation, and `ZZ0AAA0005` has an ownership transfer. The unstructured corpus is **339**
free-text documents (`var/corpus/documents`, installed to `var/db/documents` on the console host by
`bin/setu seed` or `bin/setu documents`): 70 violation notices, 40 case dossiers, 40 transfer letters,
36 bulletins, 30 surveyor reports, 30 lien letters, 25 scrappage certificates, 20 FIRs, 20 challan
notices, 20 grievances and 8 recovery memoranda. They carry no keys — plates appear in four spellings
and identifiers in running text. See [`10-context.md`](10-context.md).
