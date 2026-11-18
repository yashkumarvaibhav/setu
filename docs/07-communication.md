**Rubric item 7 — establishing the communication between the data sources.**

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

Five sources, five separate stores, and **no component holds a connection to a store it does
not own**. The mediator has zero database credentials; every source is reached through its own
wrapper, over HTTP, through a contract that is the same four operations whatever engine is
behind it. This document is the evidence for that claim, and every capture in it was taken from
the running system.

## The contract — four operations, one shape

`§4.7`. Every wrapper serves the same operations, and the mediator's planner works against what
they return rather than against anything written down about them.

| Operation | Purpose |
|---|---|
| `GET /descriptor` | Self-description: relations, attributes, types, keys, nullability, and the source's own name for the shared key. The matcher never reads a `CREATE TABLE`. |
| `GET /profile` | Instance profile per attribute: cardinality, null rate, min/max, length histogram, alphabet, bounded sample. Summaries, never bulk data. |
| `GET /query` | The bounded query surface — predicates, never SQL. |
| `GET /candidates` | Bounded identity retrieval for OCR-damaged plates. Served by `rto` alone. |
| `GET /health` | Liveness, engine, store, schema version, row counts, clock. |
| `POST /case` | The one write in the federation. Served by `morth` alone (`§17.3`). Since SETU-0064 it takes MoRTH's source write key (`X-Setu-Write-Key`), like the native editors. |

Two consequences, both deliberate:

- **Adding a source is a registration, not a code change.** The mediator's catalog reads its
  source list from `config/services.toml` and everything else from `/descriptor`. A test
  registers a sixth source and requires the catalog to pick it up with no code touched.
- **A source that silently changes its schema is detectable.** Because `/descriptor` is served
  by the source rather than read from a config file, the catalog can diff it. That is GAV's
  known weakness answered rather than ignored.

## Three wire formats, one question

`D-003`. `anpr`, `rto` and `morth` speak JSON; `insurance` speaks XML; `theft` speaks CSV over
HTTP. Five identical JSON calls would demonstrate nothing about communication between sources,
so the formats differ and the wrapper layer has to do real work.

Below is **the same vehicle**, `ZZ0AAA0009`, asked of three sources in three formats. Captured
live with `curl`.

**JSON — `anpr` on 7101.** `GET /query?relation=plate_reads&plate_text=ZZ%200A%20AA%200009`

```json
{
  "source_id": "anpr",
  "schema_version": "anpr-1",
  "server_time": "2026-09-04T11:34:00.628622+00:00",
  "payload": {
    "relation": "plate_reads",
    "rows": [
      {
        "read_id": 66,
        "plate_text": "ZZ 0A AA 0009",
        "ocr_confidence": 0.9025,
        "camera_id": "CAM-ZZ-01",
        "captured_at": "2026-07-13T21:58:58Z",
        "lane_no": 4,
        "speed_kmph": 30.7,
        "image_ref": "blob:zz:000066"
      }
    ],
    "matched_row_count": 9,
    "truncated": false
  }
}
```

**XML — `insurance` on 7102.** `GET /query?relation=policy&vehicle_regn=ZZ0AAA0009`

```xml
<?xml version="1.0" encoding="UTF-8"?>
<response source_id="insurance" schema_version="insurance-1"
          server_time="2026-09-04T11:34:00.654061+00:00">
  <payload>
    <relation>policy</relation>
    <rows>
      <item>
        <policy_no>QORIN20260000331</policy_no>
        <vehicle_regn>ZZ0AAA0009</vehicle_regn>
        <insurer_code>QORIN</insurer_code>
        <cover_type>THIRD_PARTY</cover_type>
        <start_dt>30-07-2025</start_dt>
        <end_dt>08-10-2027</end_dt>
        <premium_inr>44838.03</premium_inr>
        <pol_status>A</pol_status>
      </item>
    </rows>
    <matched_row_count>1</matched_row_count>
    <truncated>false</truncated>
  </payload>
</response>
```

**CSV — `theft` on 7104.** `GET /query?relation=scrappage&veh_reg_num=zz0aaa0009`

```
cert_no,veh_reg_num,scrapped_on,facility_code,facility_name,hulk_weight_kg
SCR/ZZ/2026/000001,zz0aaa0009,2026/07/26,ZZSCR1,Fixture Authorised Scrap Yard,902.2
```

Read those three together and the integration problem is visible without any prose. One
vehicle: `ZZ 0A AA 0009`, `ZZ0AAA0009`, `zz0aaa0009`. One date concept: an ISO timestamp, a
`DD-MM-YYYY` string, a `YYYY/MM/DD` string. And in the CSV, `902.2` is a number in the store and
text on the wire — there is no type information in a CSV document at all, which is what value
normalization has to coerce against the declared type.

CSV cannot nest, so `matched_row_count` and `truncated` travel in headers for every format
rather than only for the two that can carry them in the body:

```
x-setu-source-id: theft
x-setu-schema-version: theft-1
x-setu-server-time: 2026-09-04T11:34:00Z
x-setu-matched-rows: 1
x-setu-truncated: false
```

`GET /health` is the one operation that answers JSON on every wrapper. Its consumers are
operator tools — `bin/setu status`, `bin/check`, the liveness probe — and a fleet monitor that
has to parse three formats is a monitor that fails when things are already failing.

## The query surface is bounded

Wrappers accept **predicates, not SQL**. The mediator cannot ask a source for an arbitrary
join; it asks for one relation and a small set of restrictions — equality, membership, range —
and each wrapper translates that into its own dialect: SQL in three dialects for three engines,
a document scan for `morth`, a filtered read for `theft`.

There is no code path by which caller-supplied SQL reaches a database, and the guarantee is
structural rather than a blocklist: the request parser's output is a closed operator enum and a
frozen validated model, so a value has nowhere to become syntax. SQL-shaped **text** in a value
is answered with zero rows, not rejected — refusing it would be the weak defence and would also
refuse honest values.

What the surface refuses, it refuses loudly:

```
$ curl -s 'localhost:7101/query?relation=plate_reads&plate_texx=ZZ'
"plate_reads declares no attribute 'plate_texx'. A parameter that is silently ignored
 returns rows that look right and are not (§10.4). Declared: camera_id, captured_at,
 image_ref, lane_no, ocr_confidence, plate_text, read_id, speed_kmph"

$ curl -s 'localhost:7101/query?relation=plate_reads&plate_text=like:ZZ0A%'
"plate_text: operator 'like' is not in the query vocabulary. Supported: eq (bare value
 or 'eq:'), 'in:a,b,c', 'range:lo..hi' (also [lo..hi), (lo..hi]). There is no prefix or
 pattern operator on purpose — it would let any query scan any source (§10.4); an
 OCR-damaged plate uses /candidates instead (D-012)."
```

A parameter that is silently ignored returns every row in the relation, which is not obviously
wrong to anyone reading the response. That is why an unknown parameter is an error and the
message names what the relation does declare.

## The failure contract

`§16`. This is the part that matters most, and it is why the wrapper layer exists at all rather
than five connection strings in the mediator.

**"The source did not answer" and "the source answered nothing" are different facts, and the
system never merges them.** Every wrapper call returns a three-way outcome:

| Outcome | Meaning | Evidence value |
|---|---|---|
| `ANSWERED` | it answered, and holds these rows | the rows |
| `ANSWERED_EMPTY` | it answered, and holds nothing for this vehicle | real evidence — "no policy exists" is what an uninsured verdict is made of |
| `NO_RESPONSE` | it did not answer — timed out, errored, or was down | **no evidence at all** |

Collapsing the second and third is how a network timeout becomes a fine issued to a citizen who
did nothing wrong: the insurance source is unreachable, the mediator reads "no policy found",
and the vehicle is reported as uninsured. Every convenient representation collapses them —
`Optional[list[Row]]` makes `None` and `[]` both falsy — so the three outcomes are three
distinct types, and asking one for its truth value raises rather than answering.

The status codes are chosen so the mediator can tell them apart without reading prose. None of
them is ever a `200` with an empty body, because a `200` with an empty body is exactly what
"this source holds no record" looks like:

| Code | Meaning |
|---|---|
| `400` | the request was wrong — not evidence about the vehicle |
| `404` | no such relation |
| `501` | this source cannot serve this operation — not "no candidates found" |
| `503` | the wrapper is up and its store is not |

Each source is bounded by its own timeout budget, declared in `config/services.toml`. On expiry
the source is marked `NO_RESPONSE` and the query continues — never a retry loop that stalls the
response, never a cached value presented as live. A refresh that fails keeps the previous
descriptor **and marks it stale**, so a planner can still work while nothing reads it as
evidence that the source is answering.

Live, with one source stopped:

```
$ bin/setu stop insurance
$ bin/setu sources
SOURCE     WIRE  OUTCOME       ENGINE             LATENCY  DETAIL
anpr       JSON  HEALTHY       SQLITE                26ms  .../var/db/anpr.sqlite
insurance  XML   NO_RESPONSE   -                      5ms  TRANSPORT: ConnectError: [Errno 111] Connection refused
morth      JSON  HEALTHY       FILESYSTEM_JSON        8ms  .../var/db/morth
rto        JSON  HEALTHY       POSTGRESQL            24ms  setu_rto
theft      CSV   HEALTHY       SQLITE                12ms  .../var/db/theft.sqlite

answered: 4/5
did NOT answer: insurance — this is not the same as holding no record (§14.2), and any
verdict needing one of these is INSUFFICIENT_EVIDENCE
```

Note that `bin/setu sources` is not `bin/setu status`. `status` reports on **processes** — pid,
port, up or down — and is the operator's view. `sources` reports what each source says it is and
whether it answers **the mediator**. A source can be a perfectly healthy process whose response
the mediator cannot parse, and only one of those two views can say so.

## Schema drift

Because `/descriptor` is served by the source, the catalog can diff this session's copy against
the last one. Renaming `theft.theft_report.recovery_status` produces:

```
SCHEMA DRIFT — 2 change(s) since the last descriptor fetch

  !! theft.theft_report.recovery_status: ATTRIBUTE_DROPPED (was recovery_status)
     theft.theft_report.status_of_recovery: ATTRIBUTE_ADDED (status_of_recovery)
```

A dropped attribute, a changed type and a changed **date format** are treated as breaking. The
last is the quietest of the three: a rule that keeps parsing `DD-MM-YYYY` after a source switched
to `YYYY-MM-DD` does not fail — it returns the wrong day, and an expiry verdict is computed
against that day.

Naming the specific *mapping rules* a change broke is the next step, and it needs the accepted
correspondence set that schema matching produces. The differ already takes that rule set as an
input; it is supplied once matching exists.

## What an examiner can check

Every command below was run on this box before being written down. Start the sources first:
`bin/setu seed`, then `bin/setu start anpr insurance rto theft morth`.

1. `curl -s localhost:7103/descriptor | head -30` — JSON describing `rto`'s four relations.
2. `curl -s 'localhost:7102/query?relation=policy&vehicle_regn=ZZ0AAA0009'` — XML.
3. `curl -s 'localhost:7104/query?relation=scrappage&veh_reg_num=zz0aaa0009'` — CSV with a
   header row.
4. `curl -s 'localhost:7101/query?relation=plate_reads&plate_texx=ZZ'` — a 400 naming what the
   relation actually declares.
5. `bin/setu stop insurance`, then `bin/setu sources` — `insurance` reads `NO_RESPONSE`, not
   empty, and the other four still answer. `bin/setu start insurance` recovers.

Plate values in every example are from the reserved `ZZ` test block. `ZZ` is not a
MoRTH-issued state code, so no example here can name a real vehicle.

## Part C: `GET /context`

A sixth wrapper operation, added for context discovery (`10-context.md`). It is **JSON on every
wrapper** — like `/health` and `/records` — because it nests rows, edges and entities, which a CSV
body cannot carry; the four federated data operations keep each source's own format (`D-003`).

```
GET /context?key=zz0aaa0005&term=stolen&hops=3&cap=60&floor=0.3      (theft; key in its own spelling)
→ 200 {"source_id":"theft","seed_count":1,"items":[…],"edges":[…],"entities":[…],"bridges":[],…}
→ 400 {"code":"BAD_REQUEST","message":"invalid context request: …"}     unknown parameter, hops>4, no seed
→ 503 {"code":"SOURCE_UNAVAILABLE",…}                                    the store is down — never an empty context
```

A key the source holds no record of is a `200` with `seed_count: 0` and a note: an answer, not a failure.
The mediator maps it to `AnsweredEmpty`, a `503`/timeout/refused connection to `NoResponse`, and a wrapper
that predates Part C (`404`) to `NOT_SUPPORTED` — which is explicitly *not* "no context".

