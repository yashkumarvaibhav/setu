# Source-host direct SQL / SQLite rehearsal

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

ANPR direct SQL does not invent image evidence. Its new row shows image unavailable;
use the GUI Insert's separate synthetic image field when an image is needed. RTO's
rename updates only its two owned child relations in the same deferred-FK transaction.
Do not turn off FK checks. Policy key and other native PK changes with dependencies
must be handled explicitly on the owning store; the app refuses unsupported key changes.
