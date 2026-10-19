# Live native editing: all five registries

Open http://127.0.0.1:7200/data after signing in. In **Sources**, attach each
registry by its private host IP and paste that source's key in the optional
**Write key** password field. It clears on submission. Main stores the capability
privately; neither the browser nor main receives SQL credentials. Blank attaches
read-only and retains an existing key only for the same endpoint.

Run the applicable command **on the laptop hosting that registry**, from its app checkout:

```sh
docker compose -f compose.demo.yaml exec anpr python -m manage.container write-token anpr
docker compose -f compose.demo.yaml exec rto python -m manage.container write-token rto
docker compose -f compose.demo.yaml exec insurance python -m manage.container write-token insurance
docker compose -f compose.demo.yaml exec theft python -m manage.container write-token theft
docker compose -f compose.demo.yaml exec morth python -m manage.container write-token morth
```

These commands intentionally display a private write key. Paste it only into that
source's attach field. A key for one registry cannot write another. No separate
write-enrolment command, host database install or password typing is needed.

Select the registry and its native relation, then **Load records**. **Open native
key** opens any exact key, including spaces and slashes. The list shows 30 records
per page from a fresh, bounded source snapshot; paging this editor reads again.
The matching screen separately pages its already returned search result.

The supported relations are:

- ANPR: `cameras`, `plate_reads`, `observed_vehicle`.
- RTO: `owner`, `registration`, `fitness`, `hypothecation`.
- Insurance: `insurer`, `policy`, `claim`.
- Theft: `theft_report`, `scrappage`.
- MoRTH: `enforcement_case`, `challan` (JSON documents, edited as nested forms).

**Insert record** exposes the native columns, required fields and references. Supply
native keys explicitly (including an integer owner ID). Date defaults follow that
source's representation: RTO DATE uses `YYYY-MM-DD`, insurance text uses
`DD-MM-YYYY`, ANPR capture text uses UTC ISO timestamps, theft text uses `YYYY/MM/DD`
and MoRTH text uses `DD/MM/YYYY`. Insurance dates/status remain
text, including noise within their native column lengths. Money preserves decimal
precision. The cover-type ENUM, required fields, numeric types, unique keys and
foreign keys are checked. Optional **Store NULL (unknown)** is explicit: typing or changing a value clears the initial NULL choice; explicitly check it again
to store unknown. Empty text and whitespace are distinct from NULL.

Plates, model and colour are stored as entered; Save never cleans or normalizes them.
No reserved-block validator runs on recorded plate fields. Insurance's old 16-character
plate limit is widened to TEXT by an idempotent migration, preserving every existing
value, so spaced/noisy plate strings fit. Other native key/column constraints remain.
Keep all persisted demo data synthetic.

For a new ANPR read, optionally supply **Synthetic plate for generated image** using
the reserved ZZ block (the form defaults to `ZZ0AAA0001`; change it explicitly). That separate creation input generates
an immutable source-owned image using the existing helper. Recorded `plate_text` can
be entirely different/noisy. Leaving the image input blank accepts the record and
honestly shows no reconstructible image; arbitrary recorded strings are never treated
as image truth. Changing recorded OCR text or observed model/colour leaves image bytes
unchanged. Images are never regenerated from edited OCR. Deletion removes the live image
association; the file and its audit metadata remain for later conditional Undo. Reusing a deleted
read ID with different synthetic truth allocates a new opaque image reference and
preserves the historical blob.

**Edit record** exposes current values. Use **Review changes** or **Review deletion**,
read the before/after and child records, supply a reason, then confirm and **Save record**
or **Delete record**. Only `rto.registration.registration_mark` supports a key rename.
It updates `fitness.registration_mark` and `hypothecation.registration_mark` explicitly
in the same RTO transaction. The reviewer sees those children. Both foreign keys are
deferrable but initially immediate; only the reviewed rename defers their checks until
commit. No insurance, theft, MoRTH or ANPR row cascades with it. Other primary keys stay
immutable; delete/reinsert explicitly, after resolving dependent rows.

Deleting an ANPR read also deletes its observation; deleting an RTO registration deletes
its fitness/hypothecation; deleting an insurance policy deletes its claims. The review
names these rows. Camera/owner/insurer deletion with dependent records is refused and
names the dependent relation. Edit or remove those records first.

Every write checks expected absence, or the row and relevant child content hashes,
**inside** the source transaction. PostgreSQL locks this small registry's native tables;
InnoDB uses repeatable-read full primary-key range locks (including insertion gaps);
SQLite uses `BEGIN IMMEDIATE`. Concurrent direct writes cannot slip between the check
and mutation. Data and `source_edit_audit` commit together. Audits contain old/new locators,
before/after/children, actor, reason, evidence and rule/dictionary/config versions. The
legacy ANPR plate-text API/history remains compatible. No runtime dependency was added.

A stale editor says **Record changed; reload before saving**. A lost/failed response says
**Write outcome unknown: reload the record before acting**. The draft remains visible,
Save is disabled, and a duplicate submission is blocked until a GET reads current row
(or confirmed absence) **and audit**. Nothing automatically resends a write. Success
redirects to the current key and reloads row/history; deletion reloads absence/history.
There is no operation lookup, replay token or exactly-once guarantee. Every application
write, on all five registries, can be inspected and conditionally undone at `/audit`
([cleansing.md](cleansing.md)).

[Literal source-host SQL/SQLite commands](direct-edits.md) cover insert, modify, restore,
delete and rollback, including child rows. These bypass application audit deliberately.
The next `/data`, forward `/match` or reverse `/match/records` search reads committed
current data, even if row counts are unchanged. No restart/reseed/TTL/index rebuild is
needed. Keep an editor open before a direct edit to demonstrate its conflict rejection.

## Theft (SQLite) — SETU-0064

Theft uses the same SQLite editor as ANPR: `BEGIN IMMEDIATE`, expected-hash check inside
the transaction, data and `source_edit_audit` committed together, and conditional Undo.
Its read API stays **CSV**; the editor's JSON write routes do not change that wire.
Dates (`reported_on`, `scrapped_on`) and `recovery_status` stay native text
(`YYYY/MM/DD`, `NOT_RECOVERED | RECOVERED | PARTIAL`, or any noise you type); plates are
stored exactly as entered, including lowercase, spaces and punctuation. `hulk_weight_kg`
must be a finite number. Primary keys (`fir_no`, `cert_no`) are immutable; theft has no
source-local foreign keys, so no child rows exist. A missing theft file is reported as
unavailable and is never recreated by the editor.

## MoRTH (filesystem JSON) — SETU-0064

MoRTH records are documents under `var/db/morth/<collection>/<id>.json`. The editor shows
the flat projection used by search plus the nested parts of the document: a
`reported_by` fieldset (`first_name`, `last_name`) and `evidence_bundle` as a JSON
object textarea. Validation is the source's own `§4.5` shape (enums, `DD/MM/YYYY`,
nested object, boolean `paid`, numeric `amount_inr`); `case_ref` / `challan_no` are
immutable. An enforcement case may not take the business key
(`vehicle_id`, `category`, `evidence_bundle.sighting_window`) of another case, the same
key `POST /case` is idempotent on.

Every write holds the source-local `registry_lock` (`.registry.lock`), the lock
`POST /case` holds. Inside it the editor:

1. re-reads the document and compares the expected projection hash **and** the SHA-256
   of the whole stored document (`expected_children_hash`; MoRTH has no child documents),
   so a direct change to unprojected nested content such as `evidence_bundle` is also
   **Record changed; reload before saving**;
2. validates the new document;
3. writes and fsyncs a temporary file in the same collection directory, then atomically
   renames it into place (insert links, so it can never overwrite), and fsyncs the
   directory; a delete unlinks the document;
4. appends one JSON line to `var/db/morth/source_edit_audit.jsonl` and fsyncs it. The
   entry carries the full document before-image and after-image and the after-hash.

The audit file lives beside, never inside, the collections, so case enumeration, counts
and search never see it. `POST /case` now requires the same MoRTH write key
(`X-Setu-Write-Key`) and shares the lock; main sends the key it holds for an attached
MoRTH. Without an attached key STP filing answers "nothing filed" and queues for review;
it never reports a filed case. `/case` also skips any `case_ref` the editor already used.

**Data plus audit is not one atomic transaction.** If step 4 fails after the rename, the
document has changed and has no audit line. The API answers
**Record changed; audit failed — reload and inspect**, the console keeps the draft,
blocks resubmission until the record and audit are re-read, and nothing retries. There is
no write-ahead journal and no startup recovery: inspect the document and audit on the
MoRTH host and decide by hand. Such a change has no audit entry, so it cannot be undone
from `/audit`. A crash between steps 3 and 4 has the same outcome. A stale temporary
file (`.edit-*.tmp`) left by a crash during step 3 is ignored by every reader and can be
deleted.

Undo reads the audited entry under the same lock, compares the current document's hash
with the entry's after-hash (absence for a delete), restores the saved before-image with
the same temporary-file rename (or unlinks for an insert), then appends a linked inverse
audit line, with the same non-atomic gap.

## Acceptance rehearsal (all five)

Attach each registry in **Sources** with its key, then for each one insert, modify and
delete a synthetic record at `/data`, read its history, and Undo one change at `/audit`.
A wrong or blank key leaves the registry read-only (no Insert/Save, writes return
**Write key rejected: read-only** or **Read-only: no write key**). Stop one wrapper and
retry a save: the console shows **<source> no response** or **Write outcome unknown**,
never success. Main still holds no database credential; it holds only the five
source-scoped write keys you pasted.
