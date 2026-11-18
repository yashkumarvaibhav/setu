**Rubric item 8 — query-result integration and GUI.**

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

Rubric item 8 is 3 marks: integrate the query results and present them through a
GUI. Normalization (`§11`), identity (`§12`), fusion (`§13`), the verdict (`§14`)
and the evidence envelope (`§15`) are what the screens *show*. The screens
themselves are `§19`. This file is the walkthrough. Matching numbers live in
[`05-matching-mapping.md`](05-matching-mapping.md); federation numbers live in
[`06-federation.md`](06-federation.md).

Every plate below is from the reserved `ZZ` test block. `ZZ` is not a MoRTH-issued
state code.

GUI: <http://127.0.0.1:7200> (also <https://setu.yashkumarvaibhav.me>).
`/` is the public introduction. The operator screens start after login, at
`/home` — the Overview, which lists every screen by the job it does.

Finding your way once you are in:

- **Overview** (`/home`) is the first rail entry and the brand link. It groups the screens
  as *Check a vehicle*, *Find and repair records* (the five numbered steps) and *Monitor and
  review*, and explains in four lines how a check works. It needs no registry to be up.
- **Quick plate check** — the field at the top of the rail takes a plate from any screen
  (press `/` to focus it) and opens Vehicle search.
- **Trails and jump bars** — Vehicle 360 and a plate's Federation trace show where they sit
  (`Vehicle search / Vehicle 360`); long screens (Vehicle 360, trace, context, schema review,
  matching evidence) carry an *On this page* bar built from their own headings.
- **Workflow pager** — the five repair steps end with *Previous / Next*, so the walkthrough
  can be followed without going back to the rail.

Start from a clone with only this repository:

```sh
uv sync && bin/setu configure && bin/setu provision && bin/setu seed \
  && bin/setu baseline && bin/setu up
uv run python -m src.mediator.matview --rebuild    # S5 counts; ~2 min
```

`baseline` is required, not a convenience. An empty accepted set fails the `§8.3`
gate for every relation, so without it S2–S5 render the mapping-review refusal
instead of a vehicle — the gate doing its job, and not a demo. It runs the same
`restore_demo_mapping_baseline` as the GUI's demo control, accepts only the pairings
the declared GAV rules name, leaves the `H13` rejections and the `needs_review` band
exactly as the matcher left them, and attributes its rows to
`committed-demo-baseline`, so step 2 below still shows the matcher refusing three
pairs.

## Screens, both themes

Five screens. Each pair is the same URL, light then dark. Meaning is never colour
alone: a verdict chip carries an icon *and* a text label.

| Screen | URL | Light | Dark |
|---|---|---|---|
| S1 Search | `/search` | [s1-search-light](screenshots/s1-search-light.png) | [s1-search-dark](screenshots/s1-search-dark.png) |
| S2 Vehicle 360 | `/vehicle/ZZ0AAA0001` | [s2-360-light](screenshots/s2-360-light.png) | [s2-360-dark](screenshots/s2-360-dark.png) |
| S3 Federation trace | `/trace/ZZ0AAA0001` | [s3-trace-light](screenshots/s3-trace-light.png) | [s3-trace-dark](screenshots/s3-trace-dark.png) |
| S4 Schema match review | `/review` | [s4-review-light](screenshots/s4-review-light.png) | [s4-review-dark](screenshots/s4-review-dark.png) |
| S5 Enforcement dashboard | `/dashboard` | [s5-dashboard-light](screenshots/s5-dashboard-light.png) | [s5-dashboard-dark](screenshots/s5-dashboard-dark.png) |

![S1 Search, light](screenshots/s1-search-light.png)

![S1 Search, dark](screenshots/s1-search-dark.png)

![S2 Vehicle 360 for FIXTURE_CLEAN_INSURED, light](screenshots/s2-360-light.png)

![S2 Vehicle 360 for FIXTURE_CLEAN_INSURED, dark](screenshots/s2-360-dark.png)

![S3 Federation trace, light](screenshots/s3-trace-light.png)

![S3 Federation trace, dark](screenshots/s3-trace-dark.png)

![S4 Schema match review, light](screenshots/s4-review-light.png)

![S4 Schema match review, dark](screenshots/s4-review-dark.png)

![S5 Enforcement dashboard, light](screenshots/s5-dashboard-light.png)

![S5 Enforcement dashboard, dark](screenshots/s5-dashboard-dark.png)

### What each screen is for

**S1 Search (`§19.1`).** One field. Any of the five plate spellings, any case.
State plates accept two letters, one or two digits, one to three letters and four
digits: `MH12A1234`, `UP16ABC1234`, `DL8CAB1234` and `RJ14CV0002` all qualify.
Bharat-series plates accept two digits, `BH`, four digits and one or two letters,
such as `22BH1234AB`. These are format examples only; retained registry data stays
in the reserved `ZZ` block. Spaces and hyphens are removed before the shape check.
`NOTAPLATE` remains malformed and is never sent to the mediator. A well-formed
shape permits lookup; it does not establish that any registry holds the vehicle.
The UI labels the canonical value as the **standard plate** and shows it *before* the registries answer, so `§11.1` is visible
rather than magic. Typing `zz 0a aa 0001` must show `ZZ0AAA0001` in the header.

States, all designed: idle (the screenshots above) · loading (five source chips
pending) · not found (the sources answered; none hold the plate — that is
information, not failure) · malformed · error · source-unavailable (the mediator
did not answer; that is not an empty result).

**S2 Vehicle 360 (`§19.2`).** The primary screen. Verdict banner with icon + word
+ colour, never colour alone; confidence; completeness; source strip on the
primary screen; six panels from `§7`; every field attributable on hover or
focus. A dead `theft` source greys Adverse and says so; it does not render it
empty. Compact density. A long evidence table shows five rows first; its labelled
disclosure keeps every remaining row and provenance control reachable.

Live, fleet healthy, `:asof 2026-09-03`:

| Fixture | Plate | Verdict | Completeness |
|---|---|---|---|
| `FIXTURE_CLEAN_INSURED` | `ZZ0AAA0001` | `INSURED` | 1.00 |
| `FIXTURE_NEVER_INSURED` | `ZZ0AAA0004` | `UNINSURED` | 1.00 |
| `FIXTURE_SCRAPPED_STILL_SIGHTED` | `ZZ0AAA0009` | `STOLEN_OR_SCRAPPED` | 1.00 |
| `FIXTURE_OVERLAPPING_POLICIES` | `ZZ0AAA0010` | `INSURED` (both policies shown) | 1.00 |
| `FIXTURE_STOLEN_RECOVERED` | `ZZ0AAA0006` | `INSURED` — recovery must not penalise | 1.00 |

**S3 Federation trace (`§19.3`).** This is how rubric items 5 and 6 are shown
rather than asserted. Global query → unfolding → five source-side literals →
plan (called / pruned / failed) → `§11`–`§13`. Must render for a degraded query
too. Open `/trace/ZZ0AAA0001` and find `anpr` receiving `ZZ 0A AA 0001` while
`theft` receives `zz0aaa0001`.

**S4 Schema match review (`§19.4`).** Precision **1.000**, recall **0.667**
against the 60-pair gold set, plus the `SETU-0023` standardization gain
`0.000 → 0.992`, above the queue. Four bounded bands: proposed / needs review /
rejected / accepted. The rejected `H13` false friends with reasons are as much
of the demonstration as the acceptances. Re-run:
`uv run python -m src.match.report`. Large matcher bands are paginated 10 rows
at a time. A correspondence deep link selects the right band, opens the page
that contains its row and moves keyboard focus there.

**S5 Enforcement dashboard (`§19.5`).** Counts from `uninsured_sighting_daily`
(no plates — opening a 360 from a count row is impossible because there is no
plate there). Staleness marker above the fold, with the high-water mark. STP
queue: queued / filed / dismissed / blocked kept distinct. Empty open queue is
good news, not a failure. Count rows are paginated 20 at a time without changing
the totals. Queue rows show evidence summaries immediately; the exact full `§15`
envelope loads on demand before File or Dismiss.

## States that are easy to miss

- **Idle ≠ not found ≠ unavailable.** Search idle is "no vehicle loaded". Not
  found is "the sources answered and hold nothing". Unavailable is "a source
  did not answer". Collapsing any two of those is the defect `§14.2` exists to
  prevent.
- **Source-unavailable on the 360.** `bin/setu stop insurance`, reload
  `ZZ0AAA0001`. The insurance chip reads "no response", the verdict becomes
  `INSUFFICIENT_EVIDENCE`, completeness drops, no MoRTH case is filed.
  `bin/setu start insurance` restores `INSURED`.
- **Dashboard unread ≠ zero uninsured.** If the hot-view file has not been
  built, the counts panel says the source did not answer. It does not draw a
  table of zeroes.

Both themes always: `data-theme` toggle, `prefers-color-scheme` as fallback,
manual choice winning, pre-paint script so there is no flash of the wrong
theme. Keyboard: skip-to-content is the first focusable element; focus ring is
`outline: 2px solid var(--accent)`.

## The `§21` demo script

Twelve minutes, in this order. Named fixtures, not row counts. Expected results
were taken from the live fleet with all seven services `HEALTHY` and `:asof
2026-09-03`. The 2026-09-05 cold rehearsal (below) ran the ten steps, including
step 9 through <https://setu.yashkumarvaibhav.me>, in well under the budget.

### Step 1 — sources are real and separate *(rubric 3, 4, 7)*

`bin/setu status`. Seven services healthy. Four engines: PostgreSQL (`rto`),
MariaDB (`insurance`), SQLite (`anpr` and `theft`, two files), filesystem JSON
(`morth`). `bin/setu inspect ZZ0AAA0009` prints five attribute names and five
spellings, nothing normalized. Three wire formats: JSON, XML, CSV — see
[`07-communication.md`](07-communication.md).

### Step 2 — matching *(rubric 5)*

Open `/review`, or run `uv run python -m src.match.report`. Precision **1.000**,
recall **0.667**. The five-way shared key is proposed, including
`morth.enforcement_case.vehicle_id → Vehicle.vrn`. The three `status` false
friends are **rejected** with the `H13` reason, not because the score was low
(`morth.status → Adverse.resolution` scores Wsim 0.946 and is still rejected).

### Step 3 — mapping *(rubric 5)*

`uv run python -m src.mapping.compile --show Adverse`. The SQL contains
`UNION ALL` across `theft_report` and `scrappage`. The SQL is explanatory; the
mediator never sends it to a database.

### Step 4 — federation *(rubric 6)*

On S1, type `zz 0a aa 0001` (lowercase, spaced). The header shows `ZZ0AAA0001`
before results load. Open the trace. One global predicate, five source-side
literals:

| Source | Literal |
|---|---|
| `anpr` | `ZZ 0A AA 0001` |
| `insurance` | `ZZ0AAA0001` |
| `rto` | `ZZ-0A-AA-0001` |
| `theft` | `zz0aaa0001` |
| `morth` | `ZZ0AAA0001` |

Wall time sits near the slowest source, not the sum. `SELECT` does not appear.

### Step 5 — a clean insured vehicle *(rubric 8)*

Vehicle 360 for `FIXTURE_CLEAN_INSURED` `ZZ0AAA0001`. Banner: **Insured**,
confidence 1.00, completeness 1.00. Hover Make: source `rto`, relation
`registration`, rule `MR-004`, value `Dualfuel`. Theft and morth answered empty
on a never-stolen, never-cased vehicle — that is evidence, not silence.

### Step 6 — an uninsured vehicle *(rubric 8)*

`FIXTURE_NEVER_INSURED` `ZZ0AAA0004`. Banner: **Uninsured**, confidence 1.00.
Insurance chip: **answered, nothing found** — that is an empty answer, not
silence. `§17.1`: `UNINSURED` at confidence ≥ 0.90 **auto-files**
`MORTH/UNINSURED`, severity MEDIUM, with the evidence envelope inside the case.
The write is idempotent on `(vrn, category, sighting_window)`, so six cameras
do not become six cases. On a freshly seeded store this is the first MoRTH
write Setu makes; the seed itself has 40 enforcement cases and 20 challans.
Filing needs MoRTH attached in **Sources** with its write key
(`write-token morth`, [editing.md](part-b/editing.md)); without it nothing is filed and
the vehicle is queued for review instead.

The 360 does not render `case_ref`. Show the write with
`bin/setu inspect ZZ0AAA0004`: morth `enforcement_case` goes 1 → 2, and the new
row is `MORTH/2026/000041`.

### Step 7 — a contested vehicle *(rubric 2)*

`FIXTURE_OVERLAPPING_POLICIES` `ZZ0AAA0010`. Verdict `INSURED`. Both live
policies are shown; neither is hidden. Contested is a flag on the field, not a
dropped alternative.

### Step 8 — a scrapped vehicle still being sighted *(rubric 2, 8)*

`FIXTURE_SCRAPPED_STILL_SIGHTED` `ZZ0AAA0009`. Banner: **Stolen or scrapped**.
Adverse shows the scrappage row. `§17.1` auto-files at confidence ≥ 0.80,
severity HIGH — that severity is on the MoRTH case (`MORTH/2026/000042`),
visible the same way as step 6, not as a second banner.

### Step 9 — kill the insurance wrapper *(rubric 2, 7 — the demo)*

Everything before this step is setup.

```
bin/setu stop insurance
```

Re-search `ZZ0AAA0001` (or `ZZ0AAA0004`). The verdict becomes
`INSUFFICIENT_EVIDENCE`. The insurance chip is red and labelled **no response**,
not empty. Completeness drops (1.00 → 0.80 on `ZZ0AAA0001`). The reason names
insurance. The resolve text says silence is not 'no policy'. **No new MoRTH
case is filed** — `INSUFFICIENT_EVIDENCE` is review-queue only (`§17.1`).

```
bin/setu start insurance
```

`ZZ0AAA0001` returns `INSURED` / completeness 1.00. `ZZ0AAA0004` returns
`UNINSURED`.

### Step 10 — dashboard *(rubric 6, 8)*

Open `/dashboard`. Staleness chip and high-water mark visible without scrolling.
Counts by day, camera and verdict — no plate column. Queue rows that were
refused auto-file show *why*. File and dismiss go through MoRTH and survive a
reload. The 360 for any plate still federates live; it never reads
`var/matview.json`.

## Rehearsal — 2026-09-05

Cold start followed only [`../README.md`](../README.md): `bin/setu down` (12s),
`uv sync`, `bin/setu provision` (stores already present; volumes survive
`down`), `bin/setu seed` (morth 41 → 40; the previous session's extra
`MORTH/2026/000041` is gone), `bin/setu up`. Seven services `HEALTHY` in 22s.
`bin/setu start` and `bin/setu inspect` are now in that README; the rehearsal
found `stop` documented without `start`.

§21 names `psql` / `mysql` / `sqlite3` side by side. The command written down
for that table is `bin/setu inspect` — five attribute names and five spellings,
unnormalized. The three shells still work; they are not required.

| Step | Result | Command time |
|---|---|---|
| 1 | Seven `HEALTHY`. `inspect ZZ0AAA0009`: five engines, five key names, five spellings | 0.8s |
| 2 | `/review`: precision **1.000**, recall **0.667**, five-way shared key, `H13` rejected | 1.5s |
| 3 | `compile --show Adverse`: `UNION ALL` of `theft_report` and `scrappage`; labelled not-executed | 0.2s |
| 4 | Search `zz 0a aa 0001` → canonical `ZZ0AAA0001` before results. Trace literals match the table above. No `SELECT` | 0.3s |
| 5 | `ZZ0AAA0001` **Insured**, completeness 1.00. Make `Dualfuel` / `MR-004`. theft and morth: answered, nothing found | 0.1s |
| 6 | `ZZ0AAA0004` **Uninsured**. Auto-filed `MORTH/2026/000041`. morth 40 → 41 | 0.1s |
| 7 | `ZZ0AAA0010` **Insured**, `contested: 2 candidates`, both policy numbers shown | 0.1s |
| 8 | `ZZ0AAA0009` **Stolen or scrapped**. Auto-filed `MORTH/2026/000042` HIGH. morth 41 → 42 | 0.1s |
| 9 | **Pass, including through the public hostname.** See below | 3.9s |
| 10 | `/dashboard`: staleness chip + high-water 4000 above the fold. Counts have Day/Camera/Verdict/Vehicles, no plate. Queue names why-not-filed | 0.1s |

**Step 9 (the demo), twice — loopback then <https://setu.yashkumarvaibhav.me>.**
`bin/setu stop insurance`. `ZZ0AAA0001` and `ZZ0AAA0004` both become
**Insufficient evidence**, completeness 0.80. Insurance chip: **no response**,
not empty. Insurance panel: "did not answer. This is not an empty policy list."
Resolve: "silence is not 'no policy'". STP action `REVIEW`, `case_ref` null.
morth stayed at 42 — no new case. `bin/setu start insurance`. `ZZ0AAA0001`
returns **Insured** / 1.00; `ZZ0AAA0004` returns **Uninsured** (idempotent,
`created: false`). Public GET is 200 with no Cloudflare Access login. HEAD is
405 (`Allow: GET`) from FastAPI behind Cloudflare, not an Access gate. Access
is still undecided on the owner queue; the hostname is currently ungated, so
anyone with the URL can drive the MoRTH write path.

Wall clock from `down` through the ten steps and the public pass of step 9 was
under eight minutes. Budget twelve. Command time for the ten steps plus cold
start is about 29 seconds; talking through the screens is what fills the
minutes.

Findings that were not silent fixes: the 360 has no enforcement panel (show the
case with `inspect`); `bin/setu seed` does not clear `var/review/` (a clone
starts empty; this VM kept a leftover `ZZ0AAA0003` queue row from an earlier
session).

## What an examiner can check in five minutes

1. Open [`README.md`](README.md). All eight rubric items map to files.
2. Open [`05-matching-mapping.md`](05-matching-mapping.md). Precision **1.000**
   and recall **0.667** match `uv run python -m src.match.report`.
3. Confirm every screenshot above has a light and a dark counterpart.
4. Open [`../README.md`](../README.md). The four names and roll numbers match
   the table at the top of this file.
5. Search `zz 0a aa 0001`. **Standard plate** `ZZ0AAA0001` appears before results.
   Verdict **Insured**.
6. Open the trace. Five literals, five spellings.
7. `bin/setu stop insurance`, reload. Verdict **Insufficient evidence**. No new
   case. `bin/setu start insurance` recovers.
