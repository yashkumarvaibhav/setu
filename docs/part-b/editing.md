# Live native editing: ANPR, RTO and insurance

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

**Insert record** exposes the native columns, required fields and references. Supply
native keys explicitly (including an integer owner ID). Date defaults follow that
source's representation: RTO DATE uses `YYYY-MM-DD`, insurance text uses
`DD-MM-YYYY`, ANPR capture text uses UTC ISO timestamps. Insurance dates/status remain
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
There is no operation lookup, replay token or exactly-once guarantee. Conditional Undo
and cleansing Apply are SETU-0070, deliberately outside this task.

[Literal source-host SQL/SQLite commands](direct-edits.md) cover insert, modify, restore,
delete and rollback, including child rows. These bypass application audit deliberately.
The next `/data`, forward `/match` or reverse `/match/records` search reads committed
current data, even if row counts are unchanged. No restart/reseed/TTL/index rebuild is
needed. Keep an editor open before a direct edit to demonstrate its conflict rejection.
