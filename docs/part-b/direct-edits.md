# Source-host direct SQL / SQLite / locked-JSON rehearsal

Run each source's commands **on its owning laptop**, from the cloned app directory,
after its updated Compose service is healthy. Never run these against another registry.
All identifiers here are synthetic, disposable examples. Insert fails on a collision;
it never overwrites an existing example. Choose unused IDs if yours already exist.
No service restart or reseed belongs between edits and searches.

Each shell function below executes SQL inside that source container using its private
runtime settings and application role. It never prints credentials or puts them in a
command argument. No host Python, SQLite, psql or MariaDB client is required. Each
invocation commits all supplied statements together, or rolls back on any error.
The simple ANPR/insurance runners split statements on semicolons: these examples contain
no semicolons in literal values; do not use those runners for stored programs or SQL
strings containing semicolons. They are host-only examples, never an HTTP SQL endpoint.
Direct edits deliberately create no application actor/rule audit.

Run Insert, Modify, Restore values, Rollback, Delete in that order. After deletion,
the **same Insert block** restores the deleted synthetic row and its related rows;
run Delete again when finished. This is a manual restore, not application Undo.

## anpr

Define once in this host terminal:

```sh
anpr_sql() {
  docker compose -f compose.demo.yaml exec -T anpr python -c 'from pathlib import Path
import sys
from sources.settings import load_settings
from sources.anpr.store import connect
c=connect(load_settings(Path("/opt/setu")).anpr_file(Path("/opt/setu")))
try:
 c.execute("BEGIN IMMEDIATE")
 for statement in sys.stdin.read().split(";"):
  if statement.strip():
   q=c.execute(statement)
   if q.description: print([dict(r) for r in q.fetchall()])
 c.commit()
except BaseException:
 c.rollback(); raise
finally: c.close()'
}
```

### Insert

```sh
anpr_sql <<'SQL'
INSERT INTO cameras(camera_id,location_name) VALUES ('PARTB-CAM-0063','Synthetic test camera');
INSERT INTO plate_reads(read_id,plate_text,ocr_confidence,camera_id,captured_at)
VALUES (900063,'zz 0a ba 0063',0.5,'PARTB-CAM-0063','2026-10-19T00:00:00Z');
INSERT INTO observed_vehicle(read_id,make_seen,model_seen,colour_seen)
VALUES (900063,'TESTMAKE','TST MODEL','BLU');
SELECT * FROM plate_reads WHERE read_id=900063;
SELECT * FROM observed_vehicle WHERE read_id=900063;
SQL
```

### Modify (same row count)

```sh
anpr_sql <<'SQL'
UPDATE plate_reads SET plate_text='zz / 0a ba 0063 ?' WHERE read_id=900063;
UPDATE observed_vehicle SET model_seen='TESTMODEL2',colour_seen='BLUE' WHERE read_id=900063;
SELECT * FROM plate_reads WHERE read_id=900063;
SELECT * FROM observed_vehicle WHERE read_id=900063;
SQL
```

### Restore values and keys

```sh
anpr_sql <<'SQL'
UPDATE plate_reads SET plate_text='zz 0a ba 0063' WHERE read_id=900063;
UPDATE observed_vehicle SET model_seen='TST MODEL',colour_seen='BLU' WHERE read_id=900063;
SELECT * FROM plate_reads WHERE read_id=900063;
SELECT * FROM observed_vehicle WHERE read_id=900063;
SQL
```

### Roll back an uncommitted edit

```sh
anpr_sql <<'SQL'
UPDATE plate_reads SET plate_text='rollback probe' WHERE read_id=900063;
ROLLBACK;
SELECT plate_text FROM plate_reads WHERE read_id=900063;
SQL
```

### Delete the example and its related rows

```sh
anpr_sql <<'SQL'
DELETE FROM observed_vehicle WHERE read_id=900063;
DELETE FROM plate_reads WHERE read_id=900063;
DELETE FROM cameras WHERE camera_id='PARTB-CAM-0063';
SELECT * FROM plate_reads WHERE read_id=900063;
SQL
```

After Insert/Modify/Restore, reload `/data` for this source and open its native
key. Search `ZZ0ABA0063` on `/match`, then open **Show noisy records**, or directly open
http://127.0.0.1:7200/match/records?plate=ZZ0ABA0063 and **Refresh results**.
The returned source envelope shows the current raw values and snapshot digest.
After Delete the named native row is absent (other sources' independent matches may
remain). For stale-save rehearsal, keep its editor open before Modify; an attempted
Save from that old review is refused as **Record changed; reload before saving**.

## rto

Define once in this host terminal:

```sh
rto_sql() {
  docker compose -f compose.demo.yaml exec -T rto python -c 'from pathlib import Path
import sys
from sources.settings import load_settings
from sources.rto.store import connect
c=connect(load_settings(Path("/opt/setu")))
try:
 with c.cursor() as q:
  q.execute(sys.stdin.read(), prepare=False)
  while True:
   if q.description: print(q.fetchall())
   if not q.nextset(): break
 c.commit()
except BaseException:
 c.rollback(); raise
finally: c.close()'
}
```

### Insert

```sh
rto_sql <<'SQL'
INSERT INTO owner(owner_id,owner_full_name) VALUES (900063,'Synthetic Owner 0063');
INSERT INTO registration(registration_mark,chassis_no,engine_no,owner_id,make,model,colour,registered_on)
VALUES ('ZZ0ABA0063','PARTB-CHASSIS-0063','PARTB-ENGINE-0063',900063,'TESTMAKE','TST MODEL','BLU','2026-10-19');
INSERT INTO fitness(registration_mark,fitness_valid_upto) VALUES ('ZZ0ABA0063','2027-10-19');
INSERT INTO hypothecation(registration_mark,financier_name,hp_active) VALUES ('ZZ0ABA0063','Synthetic Bank',true);
SELECT * FROM registration WHERE owner_id=900063;
SELECT * FROM fitness WHERE registration_mark='ZZ0ABA0063';
SELECT * FROM hypothecation WHERE registration_mark='ZZ0ABA0063';
SQL
```

### Modify (same row count)

```sh
rto_sql <<'SQL'
SET CONSTRAINTS ALL DEFERRED;
UPDATE registration SET registration_mark='zz / 0a ba 0064',model='TESTMODEL2',colour='BLUE'
WHERE registration_mark='ZZ0ABA0063';
UPDATE fitness SET registration_mark='zz / 0a ba 0064' WHERE registration_mark='ZZ0ABA0063';
UPDATE hypothecation SET registration_mark='zz / 0a ba 0064' WHERE registration_mark='ZZ0ABA0063';
SELECT * FROM registration WHERE owner_id=900063;
SELECT * FROM fitness WHERE registration_mark='zz / 0a ba 0064';
SELECT * FROM hypothecation WHERE registration_mark='zz / 0a ba 0064';
SQL
```

### Restore values and keys

```sh
rto_sql <<'SQL'
SET CONSTRAINTS ALL DEFERRED;
UPDATE registration SET registration_mark='ZZ0ABA0063',model='TST MODEL',colour='BLU'
WHERE registration_mark='zz / 0a ba 0064';
UPDATE fitness SET registration_mark='ZZ0ABA0063' WHERE registration_mark='zz / 0a ba 0064';
UPDATE hypothecation SET registration_mark='ZZ0ABA0063' WHERE registration_mark='zz / 0a ba 0064';
SELECT * FROM registration WHERE owner_id=900063;
SELECT * FROM fitness WHERE registration_mark='ZZ0ABA0063';
SELECT * FROM hypothecation WHERE registration_mark='ZZ0ABA0063';
SQL
```

### Roll back an uncommitted edit

```sh
rto_sql <<'SQL'
UPDATE registration SET model='rollback probe' WHERE registration_mark='ZZ0ABA0063';
ROLLBACK;
SELECT model FROM registration WHERE owner_id=900063;
SQL
```

### Delete the example and its related rows

```sh
rto_sql <<'SQL'
DELETE FROM fitness WHERE registration_mark='ZZ0ABA0063';
DELETE FROM hypothecation WHERE registration_mark='ZZ0ABA0063';
DELETE FROM registration WHERE registration_mark='ZZ0ABA0063';
DELETE FROM owner WHERE owner_id=900063;
SELECT * FROM registration WHERE owner_id=900063;
SQL
```

After Insert/Modify/Restore, reload `/data` for this source and open its native
key. Search `ZZ0ABA0063` on `/match`, then open **Show noisy records**, or directly open
http://127.0.0.1:7200/match/records?plate=ZZ0ABA0063 and **Refresh results**.
After Modify, search `ZZ0ABA0064` for the changed plate; restore returns it to `ZZ0ABA0063`.
The returned source envelope shows the current raw values and snapshot digest.
After Delete the named native row is absent (other sources' independent matches may
remain). For stale-save rehearsal, keep its editor open before Modify; an attempted
Save from that old review is refused as **Record changed; reload before saving**.

## insurance

Define once in this host terminal:

```sh
insurance_sql() {
  docker compose -f compose.demo.yaml exec -T insurance python -c 'from pathlib import Path
import sys
from sources.settings import load_settings
from sources.insurance.store import connect
c=connect(load_settings(Path("/opt/setu")))
try:
 with c.cursor() as q:
  for statement in sys.stdin.read().split(";"):
   if statement.strip():
    q.execute(statement)
    if q.description: print(q.fetchall())
 c.commit()
except BaseException:
 c.rollback(); raise
finally: c.close()'
}
```

### Insert

```sh
insurance_sql <<'SQL'
INSERT INTO insurer(insurer_code,insurer_name) VALUES ('PB0063','Synthetic Insurer 0063');
INSERT INTO policy(policy_no,vehicle_regn,insurer_code,cover_type,start_dt,end_dt,premium_inr,pol_status)
VALUES ('PARTB-POL-0063','zz 0a ba 0063','PB0063','THIRD_PARTY','19-10-2026','18-10-2027',1234.50,'A');
INSERT INTO claim(claim_id,policy_no,claim_dt,claim_amount_inr,claim_status)
VALUES ('PARTB-CLAIM-0063','PARTB-POL-0063','19-10-2026',42.25,'OPEN');
SELECT * FROM policy WHERE policy_no='PARTB-POL-0063';
SELECT * FROM claim WHERE claim_id='PARTB-CLAIM-0063';
SQL
```

### Modify (same row count)

```sh
insurance_sql <<'SQL'
UPDATE policy SET vehicle_regn='zz / 0a ba 0064',pol_status='L',end_dt='18-10-2026'
WHERE policy_no='PARTB-POL-0063';
UPDATE claim SET claim_amount_inr=52.25,claim_status='CLOSED' WHERE claim_id='PARTB-CLAIM-0063';
SELECT * FROM policy WHERE policy_no='PARTB-POL-0063';
SELECT * FROM claim WHERE claim_id='PARTB-CLAIM-0063';
SQL
```

### Restore values and keys

```sh
insurance_sql <<'SQL'
UPDATE policy SET vehicle_regn='zz 0a ba 0063',pol_status='A',end_dt='18-10-2027'
WHERE policy_no='PARTB-POL-0063';
UPDATE claim SET claim_amount_inr=42.25,claim_status='OPEN' WHERE claim_id='PARTB-CLAIM-0063';
SELECT * FROM policy WHERE policy_no='PARTB-POL-0063';
SELECT * FROM claim WHERE claim_id='PARTB-CLAIM-0063';
SQL
```

### Roll back an uncommitted edit

```sh
insurance_sql <<'SQL'
UPDATE policy SET pol_status='X' WHERE policy_no='PARTB-POL-0063';
ROLLBACK;
SELECT pol_status FROM policy WHERE policy_no='PARTB-POL-0063';
SQL
```

### Delete the example and its related rows

```sh
insurance_sql <<'SQL'
DELETE FROM claim WHERE claim_id='PARTB-CLAIM-0063';
DELETE FROM policy WHERE policy_no='PARTB-POL-0063';
DELETE FROM insurer WHERE insurer_code='PB0063';
SELECT * FROM policy WHERE policy_no='PARTB-POL-0063';
SQL
```

After Insert/Modify/Restore, reload `/data` for this source and open its native
key. Search `ZZ0ABA0063` on `/match`, then open **Show noisy records**, or directly open
http://127.0.0.1:7200/match/records?plate=ZZ0ABA0063 and **Refresh results**.
After Modify, search `ZZ0ABA0064` for the changed plate; restore returns it to `ZZ0ABA0063`.
The returned source envelope shows the current raw values and snapshot digest.
After Delete the named native row is absent (other sources' independent matches may
remain). For stale-save rehearsal, keep its editor open before Modify; an attempted
Save from that old review is refused as **Record changed; reload before saving**.

## theft

Define once in this host terminal:

```sh
theft_sql() {
  docker compose -f compose.demo.yaml exec -T theft python -c 'from pathlib import Path
import sys
from sources.settings import load_settings
from sources.theft.store import connect
c=connect(load_settings(Path("/opt/setu")).theft_file(Path("/opt/setu")),must_exist=True)
try:
 c.execute("BEGIN IMMEDIATE")
 for statement in sys.stdin.read().split(";"):
  if statement.strip():
   q=c.execute(statement)
   if q.description: print([dict(r) for r in q.fetchall()])
 c.commit()
except BaseException:
 c.rollback(); raise
finally: c.close()'
}
```

### Insert

```sh
theft_sql <<'SQL'
INSERT INTO theft_report(fir_no,veh_reg_num,reported_on,police_station,district,recovery_status)
VALUES ('PARTB-FIR-0064','zz 0a ba 0064','2026/10/19','Synthetic PS','Synthetic','NOT_RECOVERED');
INSERT INTO scrappage(cert_no,veh_reg_num,scrapped_on,facility_code,facility_name,hulk_weight_kg)
VALUES ('PARTB-SCR-0064','zz0aba0064','2026/10/19','PB-ASF','Synthetic ASF',812.5);
SELECT * FROM theft_report WHERE fir_no='PARTB-FIR-0064';
SELECT * FROM scrappage WHERE cert_no='PARTB-SCR-0064';
SQL
```

### Modify (same row count)

```sh
theft_sql <<'SQL'
UPDATE theft_report SET veh_reg_num='zz / 0a ba 0064 ?',recovery_status='RECOVERED'
WHERE fir_no='PARTB-FIR-0064';
UPDATE scrappage SET hulk_weight_kg=900.25 WHERE cert_no='PARTB-SCR-0064';
SELECT * FROM theft_report WHERE fir_no='PARTB-FIR-0064';
SELECT * FROM scrappage WHERE cert_no='PARTB-SCR-0064';
SQL
```

### Restore values and keys

```sh
theft_sql <<'SQL'
UPDATE theft_report SET veh_reg_num='zz 0a ba 0064',recovery_status='NOT_RECOVERED'
WHERE fir_no='PARTB-FIR-0064';
UPDATE scrappage SET hulk_weight_kg=812.5 WHERE cert_no='PARTB-SCR-0064';
SELECT * FROM theft_report WHERE fir_no='PARTB-FIR-0064';
SELECT * FROM scrappage WHERE cert_no='PARTB-SCR-0064';
SQL
```

### Roll back an uncommitted edit

```sh
theft_sql <<'SQL'
UPDATE theft_report SET district='rollback probe' WHERE fir_no='PARTB-FIR-0064';
ROLLBACK;
SELECT district FROM theft_report WHERE fir_no='PARTB-FIR-0064';
SQL
```

### Delete the example rows

```sh
theft_sql <<'SQL'
DELETE FROM scrappage WHERE cert_no='PARTB-SCR-0064';
DELETE FROM theft_report WHERE fir_no='PARTB-FIR-0064';
SELECT * FROM theft_report WHERE fir_no='PARTB-FIR-0064';
SQL
```

After Insert/Modify/Restore, reload `/data` for theft and open `PARTB-FIR-0064`. Search
`ZZ0ABA0064` on `/match`, then open **Show noisy records**, or directly open
http://127.0.0.1:7200/match/records?plate=ZZ0ABA0064 and **Refresh results**. The theft
envelope shows the current raw lowercase value. Theft has no source-local foreign keys:
the two rows are independent. For stale-save rehearsal, keep the editor open before
Modify; Save is refused as **Record changed; reload before saving**, and Undo of an
earlier application edit of that row answers **Undo conflict: record changed**.

## morth

MoRTH is a directory of JSON documents, not a database, so there is no SQL. This helper
runs inside the MoRTH container, takes the same source-local `registry_lock` as the
wrapper and `POST /case`, validates the `§4.5` shape, then writes a temporary file in the
same directory, fsyncs it and atomically renames it into place. It does not write the
application audit. Define once in this host terminal:

```sh
morth_json() {
  docker compose -f compose.demo.yaml exec -T morth python -c 'import json, os, sys, tempfile
from pathlib import Path
from sources.settings import load_settings
from sources.morth.schema import validate
from sources.morth.store import registry_lock
action, collection, doc_id = sys.argv[1:4]
root = load_settings(Path("/opt/setu")).morth_dir(Path("/opt/setu"))
path = root / collection / (doc_id + ".json")
with registry_lock(root):
    if action == "show":
        print(path.read_text() if path.exists() else "absent: " + path.name)
    elif action == "delete":
        path.unlink(); print("deleted " + path.name)
    else:
        doc = json.load(sys.stdin); validate(collection, doc)
        if action == "insert" and path.exists(): sys.exit("exists; not overwritten")
        if action == "modify" and not path.exists(): sys.exit("absent; nothing modified")
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".direct-", suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(doc, f, indent=2, sort_keys=True); f.write("\n"); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path); print(action + " " + path.name)' "$@"
}
```

### Insert

```sh
morth_json insert enforcement_case MORTH-2026-900064 <<'JSON'
{"case_ref": "MORTH/2026/900064", "vehicle_id": "zz 0a ba 0064", "opened_on": "19/10/2026",
 "category": "STOLEN", "severity": "HIGH", "status": "OPEN",
 "reported_by": {"first_name": "Synthetic", "last_name": "Officer"},
 "evidence_bundle": {"sighting_window": "2026-10-12/2026-10-18", "note": "synthetic"}}
JSON
morth_json insert challan PARTB-CH-0064 <<'JSON'
{"challan_no": "PARTB-CH-0064", "vehicle_id": "ZZ0ABA0064", "issued_on": "19/10/2026",
 "section": "196", "amount_inr": 2000, "paid": false}
JSON
morth_json show enforcement_case MORTH-2026-900064
```

### Modify (same document count)

```sh
morth_json modify enforcement_case MORTH-2026-900064 <<'JSON'
{"case_ref": "MORTH/2026/900064", "vehicle_id": "zz / 0a ba 0064 ?", "opened_on": "19/10/2026",
 "category": "STOLEN", "severity": "LOW", "status": "UNDER_REVIEW",
 "reported_by": {"first_name": "Edited", "last_name": "Officer"},
 "evidence_bundle": {"sighting_window": "2026-10-12/2026-10-18", "note": "direct edit"}}
JSON
morth_json show enforcement_case MORTH-2026-900064
```

### Restore values

```sh
morth_json modify enforcement_case MORTH-2026-900064 <<'JSON'
{"case_ref": "MORTH/2026/900064", "vehicle_id": "zz 0a ba 0064", "opened_on": "19/10/2026",
 "category": "STOLEN", "severity": "HIGH", "status": "OPEN",
 "reported_by": {"first_name": "Synthetic", "last_name": "Officer"},
 "evidence_bundle": {"sighting_window": "2026-10-12/2026-10-18", "note": "synthetic"}}
JSON
morth_json show enforcement_case MORTH-2026-900064
```

### Refused edit (the file system has no transaction to roll back)

```sh
morth_json modify enforcement_case MORTH-2026-900064 <<'JSON'
{"case_ref": "MORTH/2026/900064", "vehicle_id": "ZZ0ABA0064", "opened_on": "2026-10-19",
 "category": "STOLEN", "severity": "HIGH", "status": "OPEN",
 "reported_by": {"first_name": "Synthetic", "last_name": "Officer"}, "evidence_bundle": {}}
JSON
morth_json show enforcement_case MORTH-2026-900064
```

The invalid date is refused before any temporary file is written; `show` prints the
unchanged document. There is no partial file: a document is replaced only by rename.

### Delete the example documents

```sh
morth_json delete challan PARTB-CH-0064
morth_json delete enforcement_case MORTH-2026-900064
morth_json show enforcement_case MORTH-2026-900064
```

After Insert/Modify/Restore, reload `/data` for MoRTH and open `MORTH/2026/900064`
(the nested `reported_by` and `evidence_bundle` appear in the form). Search `ZZ0ABA0064`
on `/match` or `/match/records` and **Refresh results**: the MoRTH envelope shows the
current raw value. An `evidence_bundle`-only direct edit does not change the searched
projection, yet a Save from an editor opened before it is still refused as
**Record changed; reload before saving**, because MoRTH also checks the whole document's
hash. Use document ids outside the `/case` allocator range (`900064` here) so a real
filing never meets your rehearsal document.

ANPR direct SQL does not invent image evidence. Its new row shows image unavailable;
use the GUI Insert's separate synthetic image field when an image is needed. RTO's
rename updates only its two owned child relations in the same deferred-FK transaction.
Do not turn off FK checks. Theft and MoRTH direct edits are equally unaudited; the
application audit records only writes made through the editor or cleansing Apply. Policy key and other native PK changes with dependencies
must be handled explicitly on the owning store; the app refuses unsupported key changes.
