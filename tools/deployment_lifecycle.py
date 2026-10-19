#!/usr/bin/env python3
"""Real HTTP/storage conflict, outage, persistence, cap and observed audit-gap checks."""

from __future__ import annotations

from typing import Any

import httpx
from deployment_gate import (
    FAR,
    PLATES,
    PORTS,
    RELATIONS,
    SOURCES,
    TARGET,
    client,
    compose,
    csrf,
    execute,
    locator,
    search,
    snap,
    store_results,
)


def rpc(method: str, path: str, body: dict | None = None) -> dict:
    return execute(
        "main",
        f"""import json,httpx
from pathlib import Path
from common.apitoken import HEADER,api_token
root=Path('/opt/setu')
r=httpx.request({method!r},'http://127.0.0.1:7100'+{path!r},json={body!r},
 headers={{HEADER:api_token(root)}},timeout=120)
print(json.dumps(dict(status=r.status_code,body=r.json())))""",
    )


def state(source: str, modified: bool = False) -> dict:
    result = rpc("GET", f"/registry/{source}/state/{RELATIONS[source]}/{locator(source, modified)}")
    assert result["status"] == 200, result
    return result["body"]


def scan_source(source: str, expected: str) -> dict:
    result = rpc("POST", "/cleanse/scan", {"scope": "all", "image_start": 10000})
    assert result["status"] == 200, result
    body = result["body"]
    source_state = next(s for s in body["sources"] if s["source_id"] == source)
    assert source_state["digest"] == expected, source_state
    return {"source": source, "digest_current": True, "complete": body["complete"]}


def tfidf() -> dict:
    return execute(
        "main",
        """import json
from pathlib import Path
from mediator.record_search import match_vehicles
from record_match.rank import load_config
root=Path('/opt/setu'); cfg=load_config(root)
cfg.update(plate_measures='tfidf_cosine',plate_weights='1',
 context_measures='tfidf_cosine',context_weights='1')
r=match_vehicles(root,'ZZ0PBA0071',config=cfg)
print(json.dumps(r.scoring))""",
    )


def lifecycle() -> None:
    checks: dict[str, Any] = {}
    for source in SOURCES:
        baseline = snap(source)
        result = execute(
            source,
            f"""import json,httpx
from manage.part_b_verify import api,ROOT,RELATIONS,locator
api(ROOT,{source!r},'insert')
s=httpx.get('http://127.0.0.1:{PORTS[source]}/record-state/{RELATIONS[source]}/{locator(source)}').json()
print(json.dumps(s))""",
        )
        old_hash = result["record"]["content_hash"]
        old_children = result["children_hash"]
        audit = rpc("GET", f"/registry/{source}/history/{RELATIONS[source]}/{locator(source)}")
        assert audit["status"] == 200, audit
        ref = audit["body"]["entries"][0]["audit_ref"]
        scan_insert = scan_source(source, snap(source)["digest"])
        tfidf_before = tfidf()
        execute(
            source,
            f"""import json
from manage.part_b_verify import direct,ROOT
print(json.dumps(direct(ROOT,{source!r},'modify')))""",
        )
        current = state(source, True)
        assert current["record"]["content_hash"] != old_hash
        scan_modify = scan_source(source, snap(source)["digest"])
        assert tfidf()["plate_corpus_digest"] != tfidf_before["plate_corpus_digest"]
        stale = rpc(
            "PATCH",
            f"/registry/{source}/native/{RELATIONS[source]}/{locator(source, True)}",
            {
                "expected_hash": old_hash,
                "expected_children_hash": old_children,
                "values": {PLATES[source]: TARGET},
                "reason": "Stale synthetic gate",
            },
        )
        assert stale["status"] == 409, stale
        undo = rpc(
            "POST", f"/registry/{source}/audit/{ref}/undo", {"reason": "Synthetic gate undo"}
        )
        assert undo["status"] == 409, undo
        execute(
            source,
            f"""import json
from manage.part_b_verify import direct,ROOT
print(json.dumps(direct(ROOT,{source!r},'delete')))""",
        )
        scan_delete = scan_source(source, snap(source)["digest"])
        assert snap(source)["digest"] == baseline["digest"]
        checks[source] = {
            "tfidf_refit_after_equal_count_edit": True,
            "stale_save": 409,
            "undo_after_direct_edit": 409,
            "cleansing_fresh_insert_modify_delete": [scan_insert, scan_modify, scan_delete],
            "baseline_restored": True,
        }
        store_results("conflicts_and_cleansing", checks)
        print(source, "conflicts/cleansing: PASS", flush=True)
    with client() as held:
        compose("stop", "insurance")
        down = search(held, TARGET)
        item = next(s for s in down["sources"] if s["source_id"] == "insurance")
        assert item["state"] == "no-response" and down["kind"] == "incomplete"
        compose("up", "-d", "--wait", "insurance")
        assert search(held, TARGET)["complete"]
    store_results("outage", {"no_response_distinct": True, "recovery_without_attach": True})
    normal_undo()
    ocr_and_apply()
    boundaries()
    persistence()
    cap_and_empty()
    audit_gap()
    uncertain()


def normal_undo() -> None:
    checks = {}
    for source in SOURCES:
        baseline = snap(source)["digest"]
        values = execute(
            source,
            f"""import json
from manage.part_b_verify import recipe,ROOT
print(json.dumps(recipe(ROOT,{source!r})))""",
        )
        inserted = rpc(
            "POST",
            f"/registry/{source}/records",
            {
                "relation": RELATIONS[source],
                "values": values,
                "expected_hash": None,
                "reason": "Synthetic Undo gate",
            },
        )
        assert inserted["status"] == 200, inserted
        refs = [inserted["body"]["audit_ref"]]
        for action in ("modify", "delete"):
            held = state(source, action == "delete")
            body = {
                "expected_hash": held["record"]["content_hash"],
                "expected_children_hash": held["children_hash"],
                "values": {PLATES[source]: FAR} if action == "modify" else {},
                "reason": "Synthetic Undo gate",
            }
            verb = "PATCH" if action == "modify" else "DELETE"
            key = locator(source, action == "delete")
            path = f"/registry/{source}/native/{RELATIONS[source]}/{key}"
            result = rpc(verb, path, body)
            assert result["status"] == 200, result
            refs.append(result["body"]["audit_ref"])
        for ref in reversed(refs):
            result = rpc(
                "POST",
                f"/registry/{source}/audit/{ref}/undo",
                {"reason": "Restore synthetic Undo gate"},
            )
            assert result["status"] == 200, result
        assert snap(source)["digest"] == baseline
        checks[source] = {"insert_modify_delete_inverses": True, "baseline_restored": True}
        store_results("normal_undo", checks)
        print(source, "normal Undo: PASS", flush=True)


def ocr_and_apply() -> None:
    baseline = snap("anpr")["digest"]
    with client() as held:
        r = held.post("/ocr?read_id=900060", headers={"X-CSRF-Token": csrf(held)})
        r.raise_for_status()
        payload = r.json()
        assert payload["hypotheses"], payload
        found = held.post(
            "/match/hypotheses",
            json={
                "csrf": csrf(held),
                "queries": [],
                "correction": "ZZ0ABA0060",
                "reason": "Synthetic corrected OCR",
            },
        )
        found.raise_for_status()
        assert found.json()["complete"]
    scan = rpc("POST", "/cleanse/scan", {"scope": "read", "read_id": 900060})
    assert scan["status"] == 200, scan
    review = rpc(
        "POST",
        "/cleanse/review",
        {
            "scan": scan["body"],
            "source": "anpr",
            "relation": "observed_vehicle",
            "key": {"read_id": 900060},
        },
    )
    assert review["status"] == 200 and review["body"]["items"], review
    applied = rpc(
        "POST",
        "/cleanse/apply",
        {"items": review["body"]["items"], "reason": "Synthetic deployment gate"},
    )
    assert applied["status"] == 200 and all(
        x["status"] == "applied" for x in applied["body"]["outcomes"]
    ), applied
    for outcome in reversed(applied["body"]["outcomes"]):
        undo = rpc(
            "POST",
            f"/registry/anpr/audit/{outcome['audit_ref']}/undo",
            {"reason": "Restore synthetic deployment gate"},
        )
        assert undo["status"] == 200, undo
    assert snap("anpr")["digest"] == baseline
    store_results(
        "ocr_apply",
        {
            "stored_image_over_http": True,
            "ocr_hypotheses": len(payload["hypotheses"]),
            "manual_correction_search": True,
            "reviewed_apply": True,
            "audited_undo": True,
            "baseline_restored": True,
        },
    )


def boundaries() -> None:
    result = execute(
        "main",
        """import json
from pathlib import Path
from runtime_config import parse_env_file
root=Path('/opt/setu')
values=parse_env_file((root/'.env').read_text())
assert not any(k.startswith('SETU_') for k in values)
assert not (root/'var/secrets').exists()
print(json.dumps(dict(database_credentials_absent=True)))""",
    )
    from deployment_gate import PORTS

    assert httpx.post(f"http://127.0.0.1:{PORTS['morth']}/case", json={}).status_code == 401
    keys = [
        compose(
            "exec", "-T", source, "python", "-m", "manage.container", "write-token", source
        ).strip()
        for source in SOURCES
    ]
    assert len(set(keys)) == len(SOURCES)
    assert (
        httpx.post(
            f"http://127.0.0.1:{PORTS['morth']}/case",
            json={},
            headers={"X-Setu-Write-Key": keys[0]},
        ).status_code
        == 401
    )
    result["legacy_case_rejects_no_key"] = True
    result["source_keys_independent_and_wrong_source_rejected"] = True
    store_results("boundaries", result)


def persistence() -> None:
    # Initialise valid main-owned knowledge, then retain it and all private capabilities.
    assert rpc("GET", "/cleanse/knowledge")["status"] == 200
    code = """import hashlib,json
from pathlib import Path
root=Path('/opt/setu/var')
paths=[p for p in root.rglob('*') if p.is_file() and
 (p.suffix in ('.png','.jpg') or '/private/' in str(p) or '/cleanse/' in str(p))]
digests={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
print(json.dumps(digests))"""
    before = {}
    from deployment_gate import PORTS

    for source in SOURCES:
        before[source] = {
            "digest": snap(source)["digest"],
            "state": execute(source, code),
            "audit": httpx.get(f"http://127.0.0.1:{PORTS[source]}/audit-entries").json(),
        }
    main_before = execute("main", code)
    compose("restart", *SOURCES, "main")
    compose("up", "-d", "--wait", "--force-recreate", *SOURCES, "main")
    for source in SOURCES:
        assert snap(source)["digest"] == before[source]["digest"]
        assert execute(source, code) == before[source]["state"]
        assert (
            httpx.get(f"http://127.0.0.1:{PORTS[source]}/audit-entries").json()
            == before[source]["audit"]
        )
    assert execute("main", code) == main_before
    with client() as held:
        assert search(held, TARGET)["complete"]
    store_results(
        "persistence",
        {
            "rows_cases_audit_images_source_keys_main_keys_rules": True,
            "migrations_idempotent": True,
            "retained_asset_and_private_files_checked": sum(
                len(v["state"]) for v in before.values()
            ),
        },
    )


def cap_and_empty() -> None:
    # Make theft answer empty, then exceed the published 10000 cap; restore from private copy.
    prepare = """import json,sqlite3,shutil
from pathlib import Path
from sources.settings import load_settings
root=Path('/opt/setu'); db=load_settings(root).theft_file(root)
with sqlite3.connect(db) as c:
 with sqlite3.connect('/opt/setu/var/gate-theft-backup.sqlite') as b: c.backup(b)
 c.execute('DELETE FROM theft_report');c.execute('DELETE FROM scrappage')
print('{}')"""
    baseline = snap("theft")["digest"]
    execute("theft", prepare)
    with client() as held:
        result = search(held, TARGET)
        report = next(s for s in result["sources"] if s["source_id"] == "theft")
        assert report["state"] == "empty" and result["complete"]
        execute(
            "theft",
            """import sqlite3,json
from pathlib import Path
from sources.settings import load_settings
with sqlite3.connect(load_settings(Path('/opt/setu')).theft_file(Path('/opt/setu'))) as c:
 c.executemany('INSERT INTO theft_report(fir_no,veh_reg_num,reported_on) VALUES (?,?,?)',
 [(f'CAP-{i:05d}','ZZ0PBA0071','2026/10/19') for i in range(10001)])
print('{}')""",
        )
        for reverse in (False, True):
            capped = search(held, "ZZ0PBA0071", reverse)
            report = next(s for s in capped["sources"] if s["source_id"] == "theft")
            assert report["state"] == "incomplete" and report["reason"] == "row_cap"
            assert report["snapshot"]["rows_returned"] == 10000
            assert capped["message"] == "Results incomplete: source row cap exceeded"
            assert capped["scoring"]["corpus_coverage"] == "partial"
    execute(
        "theft",
        """import sqlite3,json
from pathlib import Path
from sources.settings import load_settings
root=Path('/opt/setu'); db=load_settings(root).theft_file(root)
with sqlite3.connect('/opt/setu/var/gate-theft-backup.sqlite') as b:
 with sqlite3.connect(db) as c: b.backup(c)
Path('/opt/setu/var/gate-theft-backup.sqlite').unlink()
print('{}')""",
    )
    assert snap("theft")["digest"] == baseline
    store_results(
        "completeness",
        {
            "answered_empty": True,
            "cap": 10000,
            "overflow_rows": 10001,
            "both_directions_incomplete": True,
            "baseline_restored": True,
        },
    )


def audit_gap() -> None:
    result = execute(
        "morth",
        """import json,httpx
from pathlib import Path
from manage.part_b_verify import ROOT,MARKER,RELATIONS,recipe
from common.source_access import KEY_HEADER,source_key
from sources.settings import load_settings
base=load_settings(ROOT).morth_dir(ROOT); audit=base/'source_edit_audit.jsonl'
backup=base/'.gate-audit-backup'; had=audit.exists()
prior=httpx.get('http://127.0.0.1:7105/audit',params=dict(relation='challan',key=MARKER)).json()
if had: audit.rename(backup)
audit.mkdir()
try:
 r=httpx.post('http://127.0.0.1:7105/records',json=dict(relation='challan',expected_hash=None,
  values=recipe(ROOT,'morth'),reason='Observed synthetic audit failure'),
  headers={KEY_HEADER:source_key(ROOT,'morth')})
 state=httpx.get('http://127.0.0.1:7105/record-state/challan/'+MARKER)
 assert r.status_code==503 and 'audit failed' in r.text
 assert state.status_code==200
finally:
 audit.rmdir()
 if had: backup.rename(audit)
history=httpx.get('http://127.0.0.1:7105/audit',params=dict(relation='challan',key=MARKER)).json()
assert history==prior
# There are older matrix audits for this key, but this failed insertion added none.
from sources.morth.store import registry_lock
with registry_lock(base): (base/'challan'/(MARKER+'.json')).unlink()
print(json.dumps(dict(status=r.status_code,message=r.json()['detail'],record_changed=True,
                     no_new_audit=True,automatic_undo=False)))""",
    )
    assert result["record_changed"] and not result["automatic_undo"]
    store_results("morth_audit_gap", result)


def uncertain() -> None:
    # Drop acknowledgement AFTER a real committed HTTP write. No source-side changes/hooks.
    result = execute(
        "main",
        """import json,httpx
from pathlib import Path
from fastapi.testclient import TestClient
from common.apitoken import HEADER,api_token
from common.records import content_hash
from mediator.app import create_app
from mediator.catalog import SourceCatalog,load_registrations
from common.source_access import stored_key,KEY_HEADER
root=Path('/opt/setu'); calls=[]
r=SourceCatalog.from_app(root).registration('theft')
s=httpx.get(r.url('/records')).json()
row=next(x for x in s['records'] if x['relation']=='theft_report')
key=row['key']['fir_no']; path='/registry/theft/native/theft_report/'+key
state=httpx.get(r.url('/record-state/theft_report/'+key)).json()
body=dict(values=dict(police_station='GATE-UNCERTAIN'),reason='Synthetic lost acknowledgement',
 expected_hash=state['record']['content_hash'],expected_children_hash=state['children_hash'])
class LostAck(httpx.BaseTransport):
 def __init__(self): self.real=httpx.HTTPTransport()
 def handle_request(self,request):
  response=self.real.handle_request(request)
  if request.method=='PATCH':
   calls.append(request.method);response.read();response.close()
   raise httpx.ReadTimeout('synthetic dropped acknowledgement')
  return response
with httpx.Client(transport=LostAck()) as wire:
 original=SourceCatalog.from_app
 SourceCatalog.from_app=classmethod(
  lambda cls,root,client=None: SourceCatalog(load_registrations(root),client=wire))
 try:
  with TestClient(create_app(root,autorun=False)) as c:
   response=c.patch(path,json=body,headers={HEADER:api_token(root)})
 finally: SourceCatalog.from_app=original
assert response.status_code==502 and 'Write outcome unknown' in response.text
assert calls==['PATCH']
current=httpx.get(r.url('/record-state/theft_report/'+key)).json()
history=httpx.get(r.url('/audit'),params=dict(relation='theft_report',key=key)).json()
assert current['record']['values']['police_station']=='GATE-UNCERTAIN'
assert history['entries'][0]['reason']=='Synthetic lost acknowledgement'
undo=httpx.post(r.url('/audit/'+str(history['entries'][0]['audit_ref'])+'/undo'),
 json=dict(reason='Restore synthetic gate'),
 headers={KEY_HEADER:stored_key(root,'theft',r.base_url)})
assert undo.status_code==200
print(json.dumps(dict(unknown_status=response.status_code,source_writes=len(calls),
 manual_record_and_audit_read=True,baseline_restored=True,
 scope='real committed source HTTP; injected lost response on main')))""",
    )
    store_results("uncertain_write", result)


if __name__ == "__main__":
    lifecycle()
