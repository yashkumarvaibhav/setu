"""SETU-0064: theft CRUD, source-local audit and conditional Undo over its own SQLite file."""

from __future__ import annotations

import csv
import io
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_undo import undo

from common.source_access import KEY_HEADER, ensure_source_key, source_key
from common.vocabulary import WireFormat
from sources.settings import load_settings
from sources.theft.schema import apply_schema
from sources.theft.store import connect
from wrappers.framework import create_app
from wrappers.theft import TheftSource

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def theft(tmp_path: Path) -> TheftSource:
    path = tmp_path / "theft.sqlite"
    with connect(path) as conn:
        apply_schema(conn)
        conn.execute(
            "INSERT INTO theft_report VALUES "
            "('FIR/0064/1','zz0aba0064','2026/10/19','Synthetic PS','Synthetic','NOT_RECOVERED')"
        )
        conn.execute(
            "INSERT INTO scrappage VALUES "
            "('SCR-0064','zz0aba0065','2026/10/18','ASF-1','Synthetic ASF',812.5)"
        )
    return TheftSource(tmp_path, replace(load_settings(ROOT), theft_relpath=str(path)))


def client_for(source: TheftSource) -> TestClient:
    return TestClient(create_app(source, WireFormat.CSV))


def keyed(source: TheftSource) -> dict[str, str]:
    return {KEY_HEADER: source_key(source._app_root, "theft")}


def insert(c: TestClient, h: dict[str, str], relation: str, values: dict) -> dict:
    r = c.post(
        "/records",
        headers=h,
        json={"relation": relation, "values": values, "expected_hash": None, "reason": "QA"},
    )
    assert r.status_code == 200, r.text
    return r.json()


def change(c, h, relation, key, values, *, method="PATCH", state=None):
    from urllib.parse import quote

    path = f"/{relation}/{quote(str(key), safe='')}"
    state = state or c.get("/record-state" + path).json()
    return c.request(
        method,
        "/records" + path,
        headers=h,
        json={
            "expected_hash": state["record"]["content_hash"],
            "expected_children_hash": state["children_hash"],
            "values": values,
            "reason": "SETU-0064 synthetic QA",
        },
    )


def test_theft_insert_update_delete_keep_native_text_and_csv_wire(theft):
    c, h = client_for(theft), keyed(theft)
    values = {
        "fir_no": "FIR/0064/2",
        "veh_reg_num": " zz 0a ba 0066 ? ",
        "reported_on": "2026/10/19",
        "police_station": None,
        "district": "Synthetic",
        "recovery_status": "NOT_RECOVERED",
    }
    insert(c, h, "theft_report", values)
    state = c.get("/record-state/theft_report/FIR%2F0064%2F2").json()
    assert state["record"]["values"] == values and state["children"] == []
    # The read wire stays CSV and carries the raw, lowercase, noisy spelling.
    r = c.get("/query", params={"relation": "theft_report", "fir_no": "FIR/0064/2"})
    assert r.headers["content-type"].startswith("text/csv")
    assert next(csv.DictReader(io.StringIO(r.text)))["veh_reg_num"] == " zz 0a ba 0066 ? "
    r = change(c, h, "theft_report", "FIR/0064/2", {"recovery_status": "RECOVERED"})
    assert r.status_code == 200, r.text
    assert r.json()["record"]["values"]["recovery_status"] == "RECOVERED"
    r = change(c, h, "scrappage", "SCR-0064", {"hulk_weight_kg": 900.25})
    assert r.status_code == 200, r.text
    assert change(c, h, "theft_report", "FIR/0064/2", {"fir_no": "X"}).status_code == 422
    assert change(c, h, "theft_report", "FIR/0064/2", {}, method="DELETE").status_code == 200
    assert c.get("/record-state/theft_report/FIR%2F0064%2F2").status_code == 404
    history = c.get("/audit", params={"relation": "theft_report", "key": "FIR/0064/2"}).json()
    actions = [e["action"] for e in history["entries"]]
    assert actions == ["delete", "update", "insert"]
    assert history["entries"][0]["before"]["recovery_status"] == "RECOVERED"


def test_theft_keys_rejected_validation_and_stale_direct_edit(theft):
    c, h = client_for(theft), keyed(theft)
    body = {"expected_hash": None, "relation": "scrappage", "reason": "QA", "values": {}}
    other = ensure_source_key(theft._app_root, "anpr")
    for headers in ({}, {KEY_HEADER: "wrong"}, {KEY_HEADER: other}):
        assert c.post("/records", json=body, headers=headers).status_code == 401
        assert c.get("/write-access", headers=headers).status_code == 401
    bad = {"cert_no": "SCR-BAD", "veh_reg_num": "x", "scrapped_on": "2026/10/19"}
    for extra in ({"hulk_weight_kg": "heavy"}, {"unknown": 1}, {"veh_reg_num": None}):
        r = c.post("/records", headers=h, json=dict(body, values={**bad, **extra}))
        assert r.status_code == 422, (extra, r.text)
    state = c.get("/record-state/theft_report/FIR%2F0064%2F1").json()
    with connect(theft.database) as conn:
        conn.execute("UPDATE theft_report SET district='direct' WHERE fir_no='FIR/0064/1'")
    r = change(c, h, "theft_report", "FIR/0064/1", {"district": "app"}, state=state)
    assert r.status_code == 409 and "Record changed" in r.text


def test_theft_undo_exact_and_conflict_after_direct_edit_and_audit_rollback(theft):
    c, h = client_for(theft), keyed(theft)
    original = c.get("/record-state/theft_report/FIR%2F0064%2F1").json()
    ref = change(c, h, "theft_report", "FIR/0064/1", {"veh_reg_num": "zz0aba0064x"}).json()
    assert c.post(f"/audit/{ref['audit_ref']}/undo", json={"reason": "x"}).status_code == 401
    inverse = undo(c, h, ref["audit_ref"])
    assert c.get("/record-state/theft_report/FIR%2F0064%2F1").json() == original
    assert c.get(f"/audit/{inverse['audit_ref']}").json()["inverse_of"] == ref["audit_ref"]
    undo(c, h, ref["audit_ref"], 409)
    ref = change(c, h, "theft_report", "FIR/0064/1", {"district": "app"}).json()["audit_ref"]
    with connect(theft.database) as conn:
        conn.execute("UPDATE theft_report SET district='later' WHERE fir_no='FIR/0064/1'")
    assert "Undo conflict" in c.post(
        f"/audit/{ref}/undo", headers=h, json={"reason": "conflict"}
    ).text
    ref = change(c, h, "scrappage", "SCR-0064", {}, method="DELETE").json()["audit_ref"]
    before = c.get("/audit-entries").json()["entries"]
    with connect(theft.database) as conn:
        conn.execute(
            "CREATE TRIGGER reject BEFORE INSERT ON source_edit_audit "
            "BEGIN SELECT RAISE(ABORT,'audit failure'); END"
        )
    undo(c, h, ref, 503)
    assert c.get("/record-state/scrappage/SCR-0064").status_code == 404
    with connect(theft.database) as conn:
        conn.execute("DROP TRIGGER reject")
    assert c.get("/audit-entries").json()["entries"] == before
    undo(c, h, ref)
    assert c.get("/record-state/scrappage/SCR-0064").status_code == 200


def test_missing_theft_store_is_unavailable_and_never_created(theft):
    theft.database.unlink()
    c, h = client_for(theft), keyed(theft)
    assert c.get("/record-state/theft_report/x").status_code == 503
    values = {"cert_no": "SCR-0064-2", "veh_reg_num": "zz", "scrapped_on": "2026/10/19"}
    body = {"relation": "scrappage", "values": values, "expected_hash": None, "reason": "QA"}
    assert c.post("/records", json=body, headers=h).status_code == 503
    assert not theft.database.exists()
