**Part C — context discovery across databases, and unstructured documents.**

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

Part A answers a question about one vehicle by asking five registries for the rows that
carry its plate. Part C asks a wider question: *given what the user asked, what else do the
databases know that bears on it — and which free-text documents are about that?* It has
three parts, and each is a requirement of the phase.

1. **Each registry holds four or five related tables** (entity information is distributed,
   joined by primary-key/foreign-key edges).
2. **Context is discovered by the databases themselves**, from the query results *and beyond*
   them, by walking those PK/FK edges — each database on its own machine, the query
   federated to all of them, the accumulated context kept highly related to the query.
3. **The accumulated context drives a search of unstructured documents**, and what it finds
   is integrated with the structured rows it cites.

```
user query ──► parse ──► federate GET /context ─┬─► anpr      (SQLite)      own PK/FK walk
 "ZZ0AAA0005            (own plate spelling,    ├─► insurance (MariaDB)     own PK/FK walk
  stolen"                concurrent, budgeted)  ├─► rto       (PostgreSQL)  own PK/FK walk
                                                ├─► theft     (SQLite)      own PK/FK walk
                                                └─► morth     (JSON docs)   own key-reference walk
                                                         │
              accumulate: merge · re-score · floor · cap │  bridge vehicles (owner's other
                                                         ▼  registration …) → round 2 across
                                                  query context              every database
                                                         │
                       context atoms (plates, ids, names, places, words), weighted
                                                         ▼
                                      document repository  ──►  linked / related documents
                                                         │
                                  integrate: each structured row beside the documents that cite it
```

## 1. Four or five related tables per registry

Every registry gained extension tables that hang off a Part A primary key, so a store that
already holds Part A data gains them in place (`CREATE TABLE IF NOT EXISTS`; nothing existing
changes). The relation graph is declared in each wrapper's `/descriptor` (`references`), which is
also what context discovery walks.

| Source | Engine | Part A tables | **Part C tables** | PK/FK edges |
|---|---|---|---|---|
| `anpr` | SQLite | `cameras`, `plate_reads`, `observed_vehicle` | `speed_violation`, `violation_notice` | `plate_reads.camera_id→cameras`, `observed_vehicle.read_id→plate_reads`, `speed_violation.read_id→plate_reads`, `violation_notice.violation_id→speed_violation` |
| `insurance` | MariaDB | `insurer`, `policy`, `claim` | `surveyor`, `claim_assessment` | `policy.insurer_code→insurer`, `claim.policy_no→policy`, `surveyor.insurer_code→insurer`, `claim_assessment.claim_id→claim`, `claim_assessment.surveyor_id→surveyor` |
| `rto` | PostgreSQL | `owner`, `registration`, `fitness`, `hypothecation` | `ownership_transfer` | `registration.owner_id→owner`, `fitness`/`hypothecation.registration_mark→registration`, `ownership_transfer.registration_mark→registration`, `ownership_transfer.from_owner_id→owner`, `ownership_transfer.to_owner_id→owner` |
| `theft` | SQLite | `theft_report`, `scrappage` | `theft_investigation`, `recovery_event`, `scrap_inspection` | `theft_investigation.fir_no→theft_report`, `recovery_event.fir_no→theft_report`, `scrap_inspection.cert_no→scrappage` |
| `morth` | JSON documents | `enforcement_case`, `challan` | `officer`, `case_action`, `challan_payment` | `case_action.case_ref→enforcement_case`, `case_action.officer_id→officer`, `challan_payment.challan_no→challan` |

Each registry has five linked tables or collections. SQL foreign keys apply within each source
(`§4`). MoRTH declares logical key references in its descriptor. Context discovery follows them
and the wrapper checks them during writes and Undo. The [per-source ER diagrams](diagrams/)
include the [MoRTH references](diagrams/morth.md).

**Part A is untouched.** The extension rows are generated from independent random streams
(`src/sources/generator/context.py`, `documents.py`), so no Part A plate, owner, policy or read
moves — a test regenerates the corpus with the extension disabled and compares every Part A list.
The extension relations are also kept out of the schema matcher's input
(`common.context.core_view`), the seven GAV views and the record-matching snapshots, so the
published matcher numbers and Part B behaviour do not change. A retained Part A or B store gains
the tables in place. To add the Part C demonstration rows, follow the
[retained-store upgrade](../README.md#part-c--context-discovery-and-unstructured-documents) for
each registry. `context-data` preserves existing rows and reports skipped fixtures when a parent
is missing or has changed.

Seed counts (`bin/setu seed`): `speed_violation` 626, `violation_notice` 430, `surveyor` 10,
`claim_assessment` 30, `ownership_transfer` 120, `theft_investigation` 20, `recovery_event` 8,
`scrap_inspection` 25, `officer` 6, `case_action` 86, `challan_payment` 8; **339 documents**.

## 2. Context discovery, inside each database and across them

### 2.1 One operation per wrapper: `GET /context`

The mediator never reads a table the source did not choose to describe. It sends the query to each
wrapper's new `GET /context` — the same bounded, predicate-free surface as `§10.4`, with its own caps:

```
GET /context?key=ZZ-0A-AA-0005&term=stolen&term=fir&hops=3&cap=60&floor=0.3
```

* `key` — the shared-key literal **in that source's own spelling** (`§10.2`: `ZZ 0A AA 0005` for
  `anpr`, `ZZ-0A-AA-0005` for `rto`, `zz0aaa0005` for `theft` …). Repeatable.
* `term` — lower-case query words. Repeatable, at most 16, with up to 64 characters per term.
* `hops` (1–4), `cap` (1–200 rows), `floor` (0–1) — bounds, never a scan.

The response is JSON on every wrapper (like `/health` and `/records`): it nests rows, edges and
entities, which a CSV body cannot carry, so `theft` still answers `/query` in CSV and `/context` in
JSON. A source whose store is down answers **503**. A complete search with no match returns **200**
with zero seeds. A capped search sets `truncated` and explains the limit, even with zero seeds.

### 2.2 The walk (`src/wrappers/context.py`)

The engine is written against `descriptor()` and `query()` only, so it serves a SQLite file, a
MariaDB database, a PostgreSQL database and a directory of JSON documents without dialect knowledge.

1. **Seed.** When a plate is supplied, rows carrying its key are hop 0, score 1. Query words rank
   the context reached from those rows. For word-only queries, small *dimension* relations can seed
   the rows matching the most words, up to a cap.
2. **Expand.** From every reached row follow each declared foreign key *up* to the parent and each
   declared reference *down* to the children. A child reached through a parent that was itself
   reached from a child is a **sibling** (the owner's other registration, the previous owner's
   vehicle). Each step multiplies the path score: up ×0.85, down ×0.8, sibling ×0.55.
3. **Guard hubs.** A keyed query stops fan-out from declared hubs and parents with more than 40
   children. For word-only queries, a hub child can contribute if a field other than the shared
   foreign key matches a query word. The response describes any bounds reached.
4. **Stop at siblings.** A sibling is a *bridge* to another vehicle. Digging into its neighbourhood
   here would re-do what asking every database about it does better.
5. **Rank and trim.** Rows below `floor` are dropped; the best `cap` are kept (seeds always).
   A row containing query words gets a boost. Entities (people, organisations, places, identifiers,
   status words) and *neighbouring vehicles* (bridges) are extracted from what was kept, with a
   declarative per-relation spec (`CONTEXT_SPEC` beside each wrapper's descriptor).

Every number is a product of declared weights and a word-overlap boost, printed beside the path
that produced it. Nothing is learned.

### 2.3 Accumulation across databases (`src/mediator/context.py`)

1. **Federate.** Fetch each registry's live descriptor and check which source answered. Send
   concurrent `GET /context` requests with exact literals in the declared plate formats.
2. **Report each lookup.** `answered` includes rows, `empty` means a complete search found no rows,
   `incomplete` identifies a capped search, and `no-response` includes the failure reason. The
   completeness fraction counts `answered` and `empty` across both rounds. One registry unavailable
   throughout a five-registry search yields `0.80` while the responding registries still contribute.
3. **Accumulate.** Items are merged by `source:relation[key]`, re-scored, floored at 0.2 and capped
   at 120. Entities confirmed by several databases gain a corroboration bonus (+15% per extra source).
4. **Cross databases through bridge vehicles.** No foreign key crosses databases, so the *plate* is
   the bridge: an owner's other registration, found by `rto`'s owner edge, is only a shared-key literal
   to `insurance`, `theft`, `anpr` and `morth`. The strongest bridges (score ≥ 0.4, at most 3) are
   federated again in a **second round to every database**; their items are discounted by
   `0.6 × the bridge's own score`, so the accumulation stays about the query. A bridge never points
   back at a vehicle already in the context.

A **name** alone works the same way: `Qanzuk Syvdor` seeds the `rto.owner` row, whose registrations
become bridges, whose plates are then asked of every database.

### 2.4 Running registries on different machines

`/context` uses the registry that `config/services.toml` and the per-host
`config/services.local.toml` already describe (`base_url`/`host`), so any combination of registries on
any combination of machines works exactly as it does for `/query`:

```sh
bin/setu deploy --host <this machine's IP> --run main anpr theft \
    --anpr <IP> --theft <IP> --insurance <IP> --rto <IP> --morth <IP>
```

The Docker runbook in the [README](../README.md) is unchanged: each registry host runs its own
store and wrapper, and the console host runs the mediator, the GUI and the document repository.
The mediator holds no database credential and reaches each registry only over HTTP.
`tests/context/test_registries_on_separate_hosts.py` runs five wrapper servers on five *different* loopback
addresses, points a catalog at them through `services.local.toml` overrides, and checks the pipeline
over real sockets — including a stopped host.

## 3. Unstructured documents (`src/documents/`)

The repository is a directory of JSON files (`var/db/documents/`), owned by the console host that
runs the mediator. A document is `{doc_id, doc_type, title, issued_by, published_on, body}` and
**nothing in it is a key**: it names a vehicle by its plate in whatever spelling the writer used,
names people and organisations in prose, and cites an FIR, a policy or a claim number in running
text. 339 synthetic documents in eleven kinds — FIR narratives, recovery memoranda, scrappage
certificates, surveyor reports, enforcement dossiers, challan and violation notices, transfer and
lien letters, owner grievances and news bulletins — about the same world as the rows, including
look-alikes (other owners in the same city, the same insurer's other claims).

**Indexing.** A positional inverted index. Plates are recognised, not tokenised — `ZZ 0A AA 0005`,
`ZZ-0A-AA-0005` and `zz0aaa0005` are one marker; `FIR/ZZ/2026/000001` is one identifier marker.
Names keep word positions so "Qorin Assurance" matches as a phrase, not as three loose words.
Nothing is repaired: an OCR-damaged plate is a different marker.

**Context atoms.** The accumulated context becomes weighted atoms: the plate (3.0, a key), bridge
plates (1.5 × the bridge score), identifiers found in rows (2.0 × score, keys), people (1.2),
organisations (1.0), places (0.8), status words (0.3), the user's own words (0.6) and thesaurus words
(0.3). The thesaurus (`mediator/intent.py`) is declared data: *stolen* → *theft, FIR, recovery …*,
and the response lists which words were the user's and which were added.

**Scoring.** BM25 per atom (term-frequency saturation, length normalisation, IDF) × the atom's weight,
summed. Every hit lists the atoms that matched, their counts, their document frequency and their
contribution, so the score is reproducible by hand.

**Linked and related.** An exact queried plate citation supplies a direct link. Other identifiers
supply direct links when they occur in a retained row and their document frequency is small, at most
5% of the repository with a minimum cutoff of 12. Related documents must name two distinct context
entities, including a person, organisation or identifier. They must also match a recognized query
topic when one is present. If a related document names plates, at least one must be queried or
followed during expansion. The two result groups are ranked and capped separately (10 and 6).

**Integration.** Linked documents are attached to structured rows carrying a plate or identifier
they cite (`theft:theft_report[fir_no=…] ⟵ DOC-ZZ-000001`). In a query with multiple plates, a plate
citation is attached only to rows carrying that plate. The page and API show rows and documents
together. If the repository is missing, the response reports `unavailable` with the reason and
still returns database context. An installed repository with no matches reports `empty`.

## 4. Using it

The result starts with **Top 3 vehicle candidates**. Exact plate citations rank first,
followed by query relevance and plate similarity, with duplicate plates merged. Each
candidate lists its database sources and/or document references. Topic-only queries such
as `stolen`, or unknown plates with a topic, can suggest vehicles cited in matching
documents. Plate-only alternatives require at least 0.8 character similarity. Document
citations are suggestions, not identity resolutions or confirmation of current theft status.
Clicking a candidate runs context discovery for that plate while retaining the query words.
The ranking makes no extra network requests and returns at most three candidates; fewer
are shown when evidence is insufficient. A completed search with none says so explicitly.

```sh
bin/setu seed                      # also installs the document repository (339 documents)
bin/setu up
bin/setu context --q "ZZ0AAA0005 stolen vehicle"
bin/setu context --q "Qanzuk Syvdor"          # a name: no plate, databases find the vehicles
bin/setu documents                 # (re)install only the repository, e.g. on the console host
curl 'http://127.0.0.1:7100/context?q=ZZ0AAA0012%20owner'
```

In the GUI, **Federation → Context & documents** (`/context`) shows, in order: how the query was read,
which databases were asked and what each answered (round, latency, seeds, tables reached, the reason for
a silence), the rows each database reached with the foreign-key path and score, the neighbouring
vehicles followed, the entities the context mentions, the linked and related documents with highlighted
snippets and a *Why this document* breakdown, and the structured rows beside the documents that cite
them. Docker: the `main` container installs the repository on first start, from the documents slice
only (it never receives another registry's rows).

Named fixtures worth trying: `ZZ0AAA0005 stolen` (stolen and hypothecated: FIR, policy, case, challan,
an ownership transfer), `ZZ0AAA0009 scrapped` (certificate and inspection, still sighted),
`ZZ0AAA0012 owner` (an owner with two vehicles — round 2 crosses to the other plate in every database).

## 5. What is verified

`tests/context/` (over 160 tests with `tests/gui/test_context.py`) runs five real wrapper applications — real
descriptors, real `GET /context`, real wire formats — behind the real mediator without an engine, plus
five wrapper servers on separate addresses. It asserts, among others:

* every source has 4–5 tables, foreign keys resolve, every generated child row has a real parent, and
  no Part A value changed;
* the engine starts from the key, walks up and down declared keys across ≥ 3 tables of one database,
  decays relevance with distance, refuses to expand a hub, stops at siblings, and honours `hops`, `cap`
  and `floor`;
* the query is federated to **every** database in **its own spelling**; a stopped registry is
  `no-response` with `TRANSPORT`, completeness is 0.80 and the others still contribute; restarting it
  restores its context; a registry with no record answers `empty`, which is not an outage;
* context crosses databases through a bridge vehicle and never points back at the queried one;
  accumulated rows are floored, capped, ordered, and a neighbour's rows are discounted by its bridge;
* documents citing the vehicle's keys are linked to the rows they cite, related documents are labelled
  and need two entities, every score is explained by its atoms, a missing repository does not erase the
  database context, and the GUI renders each state (idle, result, silent database, unavailable
  repository, bad query, unreachable mediator).

## 6. Limits, stated plainly

* The retriever is lexical (BM25 with recognised identifiers and phrases), deliberately: it is
  reproducible and explainable. It will not find a document that describes a vehicle without naming
  its plate, a key or a named entity of the context; embeddings would, at the cost of that
  explainability.
* A damaged plate is reported as *unresolved* and never repaired by this page; resolve it first with
  Vehicle search (`§12.1`).
* `rto` and `insurance` run on PostgreSQL and MariaDB; their DDL is exercised by the engine-backed
  tests, while the in-process suite substitutes in-memory rows behind the genuine wrappers.
* The synthetic corpus has one reserved state and syllable-generated names, so partial name matches
  are common; seeding therefore keeps only the rows matching the most query words.
