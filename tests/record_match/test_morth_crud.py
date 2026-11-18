"""SETU-0064: MoRTH document CRUD under the registry lock, with file audit and Undo.

Data plus audit is deliberately NOT one atomic transaction here. These tests pin the
order (document rename, then audit append) and the honest message when the append fails.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from common.editing import AUDIT_GAP
from common.source_access import KEY_HEADER, ensure_source_key, source_key
from sources.morth.store import ensure, registry_lock
from sources.settings import load_settings
from wrappers.morth import MorthSource, build_app
from wrappers.morth_edit import AUDIT_FILE

ROOT = Path(__file__).resolve().parents[2]
WINDOW = "2026-10-12/2026-10-18"
CASE = {
    "case_ref": "MORTH/2026/000640",
    "vehicle_id": "ZZ0ABA0064",
    "opened_on": "19/10/2026",
    "category": "UNINSURED",
    "severity": "MEDIUM",
    "status": "OPEN",
    "reported_by": {"first_name": "Synthetic", "last_name": "Officer"},
    "evidence_bundle": {"sighting_window": WINDOW, "verdict": "UNINSURED"},
}
CHALLAN = {
    "challan_no": "CH-0064",
    "vehicle_id": "ZZ0ABA0064",
    "issued_on": "18/10/2026",
    "section": "196",
    "amount_inr": 2000,
    "paid": False,
}


@pytest.fixture
def morth(tmp_path: Path) -> MorthSource:
    settings = replace(load_settings(ROOT), morth_relpath="store")
    ensure(tmp_path, settings)
    store = settings.morth_dir(tmp_path)
    for collection, doc in (("enforcement_case", CASE), ("challan", CHALLAN)):
        (store / collection).mkdir()
        key = doc.get("case_ref", doc.get("challan_no"))
        assert isinstance(key, str)
        (store / collection / (key.replace("/", "-") + ".json")).write_text(json.dumps(doc))
    manifest = json.loads((store / "manifest.json").read_text())
    manifest["next_case_seq"] = 641
    (store / "manifest.json").write_text(json.dumps(manifest))
    return MorthSource(tmp_path, settings)


@pytest.fixture
def c(morth: MorthSource) -> TestClient:
    return TestClient(build_app(morth._app_root, morth._settings))


@pytest.fixture
def h(morth: MorthSource) -> dict[str, str]:
    return {KEY_HEADER: source_key(morth._app_root, "morth")}


def doc_path(morth: MorthSource, relation: str, key: str) -> Path:
    return morth.database / relation / (key.replace("/", "-") + ".json")


def state(c: TestClient, relation: str, key: str) -> dict[str, Any]:
    r = c.get(f"/record-state/{relation}/{quote(key, safe='')}")
    assert r.status_code == 200, r.text
    return r.json()


def write(c, h, relation, key, values, *, method="PATCH", held=None):
    held = held or state(c, relation, key)
    return c.request(
        method,
        f"/records/{relation}/{quote(key, safe='')}",
        headers=h,
        json={
            "expected_hash": held["record"]["content_hash"],
            "expected_children_hash": held["children_hash"],
            "values": values,
            "reason": "SETU-0064 synthetic QA",
        },
    )


def insert(c, h, relation, values, expected=200):
    r = c.post(
        "/records",
        headers=h,
        json={"relation": relation, "values": values, "expected_hash": None, "reason": "QA"},
    )
    assert r.status_code == expected, r.text
    return r.json()


def undo(c, h, ref, expected=200):
    r = c.post(f"/audit/{ref}/undo", headers=h, json={"reason": "Synthetic undo"})
    assert r.status_code == expected, r.text
    return r.json()


def new_case(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "case_ref": "MORTH/2026/000700",
        "vehicle_id": "zz 0a ba 0070 ?",
        "opened_on": "19/10/2026",
        "category": "STOLEN",
        "severity": "HIGH",
        "status": "OPEN",
        "reported_by_first_name": "Synthetic",
        "reported_by_last_name": "Reporter",
        "evidence_bundle": json.dumps({"sighting_window": WINDOW, "note": "synthetic"}),
    }
    values.update(overrides)
    return values


def test_nested_document_crud_keeps_raw_values_and_audit_outside_enumeration(c, h, morth):
    held = state(c, "enforcement_case", CASE["case_ref"])
    assert held["document"] == CASE and held["children"] == []
    snapshot = c.get("/records").json()
    projected = next(r for r in snapshot["records"] if r["key"] == {"case_ref": CASE["case_ref"]})
    assert projected == held["record"]
    insert(c, h, "enforcement_case", new_case())
    stored = json.loads(doc_path(morth, "enforcement_case", "MORTH/2026/000700").read_text())
    assert stored["vehicle_id"] == "zz 0a ba 0070 ?"
    assert stored["reported_by"] == {"first_name": "Synthetic", "last_name": "Reporter"}
    assert stored["evidence_bundle"]["note"] == "synthetic"
    r = write(c, h, "challan", "CH-0064", {"paid": True, "amount_inr": "2500.50"})
    assert r.status_code == 200, r.text
    assert json.loads(doc_path(morth, "challan", "CH-0064").read_text())["amount_inr"] == 2500.5
    r = write(c, h, "enforcement_case", "MORTH/2026/000700", {"reported_by_last_name": "R"})
    assert r.status_code == 200, r.text
    assert write(c, h, "challan", "CH-0064", {}, method="DELETE").status_code == 200
    assert not doc_path(morth, "challan", "CH-0064").exists()
    # The audit is a source-local file beside, never inside, the collections.
    assert (morth.database / AUDIT_FILE).is_file()
    assert sorted(p.name for p in (morth.database / "challan").iterdir()) == []
    health = c.get("/health").json()
    assert {r["relation"]: r["row_count"] for r in health["row_counts"]} == {
        "enforcement_case": 2,
        "challan": 0,
        # Part C collections: present in the descriptor, empty in this store.
        "officer": 0,
        "case_action": 0,
        "challan_payment": 0,
    }
    history = c.get("/audit", params={"relation": "challan", "key": "CH-0064"}).json()["entries"]
    assert [e["action"] for e in history] == ["delete", "update"]
    assert history[0]["document_before"]["paid"] is True and history[0]["after"] is None
    assert not list(morth.database.rglob("*.tmp"))


def test_keys_are_source_scoped_for_editor_and_case(c, h, morth):
    other = ensure_source_key(morth._app_root, "theft")
    body = {"relation": "challan", "values": {}, "expected_hash": None, "reason": "QA"}
    case = {
        "vehicle_id": "ZZ0ABA0071",
        "category": "UNINSURED",
        "severity": "LOW",
        "sighting_window": WINDOW,
        "reported_by": "Setu Mediator",
        "evidence_bundle": {"verdict": "UNINSURED"},
    }
    for headers in ({}, {KEY_HEADER: "wrong"}, {KEY_HEADER: other}):
        assert c.post("/records", json=body, headers=headers).status_code == 401
        assert c.post("/case", json=case, headers=headers).status_code == 401
        assert c.post("/audit/1/undo", json={"reason": "x"}, headers=headers).status_code == 401
    assert not list((morth.database / "enforcement_case").glob("*0641.json"))
    r = c.post("/case", json=case, headers=h)
    assert r.status_code == 201, r.text
    assert r.json()["case_ref"] == "MORTH/2026/000641"


def test_validation_key_immutability_and_business_key_uniqueness(c, h, morth):
    before = doc_path(morth, "enforcement_case", CASE["case_ref"]).read_bytes()
    for values in (
        {"opened_on": "2026-10-19"},
        {"category": "VIBES"},
        {"evidence_bundle": "not json"},
        {"evidence_bundle": "[1]"},
        {"reported_by_first_name": ""},
        {"unknown": "x"},
        {"case_ref": "MORTH/2026/000999"},
    ):
        r = write(c, h, "enforcement_case", CASE["case_ref"], values)
        assert r.status_code == 422, (values, r.text)
    assert doc_path(morth, "enforcement_case", CASE["case_ref"]).read_bytes() == before
    insert(c, h, "challan", dict(CHALLAN, challan_no="CH-0065", amount_inr=True), 422)
    insert(c, h, "challan", CHALLAN, 409)
    insert(c, h, "challan", dict(CHALLAN, challan_no="../escape"), 422)
    duplicate = new_case(
        vehicle_id=CASE["vehicle_id"],
        category=CASE["category"],
        evidence_bundle=json.dumps({"sighting_window": WINDOW}),
    )
    r = c.post(
        "/records",
        headers=h,
        json={"relation": "enforcement_case", "values": duplicate, "expected_hash": None,
              "reason": "QA"},
    )
    assert r.status_code == 409 and "MORTH/2026/000640" in r.text
    # A case the editor inserts at the allocator's next number is never overwritten.
    insert(c, h, "enforcement_case", new_case(case_ref="MORTH/2026/000641"))
    filed = c.post(
        "/case",
        headers=h,
        json={
            "vehicle_id": "ZZ0ABA0072",
            "category": "UNINSURED",
            "severity": "LOW",
            "sighting_window": WINDOW,
            "reported_by": "Setu Mediator",
            "evidence_bundle": {"verdict": "UNINSURED"},
        },
    )
    assert filed.status_code == 201 and filed.json()["case_ref"] == "MORTH/2026/000642"
    stored = json.loads(doc_path(morth, "enforcement_case", "MORTH/2026/000641").read_text())
    assert stored["category"] == "STOLEN"


def test_expected_hash_covers_unprojected_nested_content(c, h, morth):
    held = state(c, "enforcement_case", CASE["case_ref"])
    path = doc_path(morth, "enforcement_case", CASE["case_ref"])
    changed = dict(CASE, evidence_bundle={"sighting_window": WINDOW, "verdict": "EDITED"})
    path.write_text(json.dumps(changed))
    assert state(c, "enforcement_case", CASE["case_ref"])["record"] == held["record"]
    r = write(c, h, "enforcement_case", CASE["case_ref"], {"status": "CLOSED"}, held=held)
    assert r.status_code == 409 and "Record changed" in r.text
    assert json.loads(path.read_text()) == changed


def test_undo_uses_before_image_and_expected_after_hash(c, h, morth):
    path = doc_path(morth, "enforcement_case", CASE["case_ref"])
    ref = write(c, h, "enforcement_case", CASE["case_ref"], {"vehicle_id": "ZZOABAOO64"}).json()
    inverse = undo(c, h, ref["audit_ref"])
    assert json.loads(path.read_text()) == CASE
    entry = c.get(f"/audit/{inverse['audit_ref']}").json()
    assert entry["inverse_of"] == ref["audit_ref"] and entry["document_after"] == CASE
    undo(c, h, ref["audit_ref"], 409)
    ref = write(c, h, "enforcement_case", CASE["case_ref"], {"status": "CLOSED"}).json()
    path.write_text(json.dumps(dict(json.loads(path.read_text()), severity="LOW")))
    r = c.post(f"/audit/{ref['audit_ref']}/undo", headers=h, json={"reason": "conflict"})
    assert r.status_code == 409 and "Undo conflict" in r.text
    assert json.loads(path.read_text())["severity"] == "LOW"
    ref = write(c, h, "challan", "CH-0064", {}, method="DELETE").json()["audit_ref"]
    undo(c, h, ref)
    assert json.loads(doc_path(morth, "challan", "CH-0064").read_text()) == CHALLAN
    ref = insert(c, h, "enforcement_case", new_case())["audit_ref"]
    undo(c, h, ref)
    assert not doc_path(morth, "enforcement_case", "MORTH/2026/000700").exists()


def test_audit_failure_after_rename_reports_the_gap_and_never_claims_success(
    c, h, morth, monkeypatch
):
    from wrappers import morth_edit

    def broken(*_args: Any, **_kwargs: Any) -> int:
        raise OSError("synthetic audit disk failure")

    path = doc_path(morth, "enforcement_case", CASE["case_ref"])
    monkeypatch.setattr(morth_edit.MorthEditor, "_append", broken)
    r = write(c, h, "enforcement_case", CASE["case_ref"], {"status": "CLOSED"})
    assert r.status_code == 503 and r.json()["detail"] == AUDIT_GAP
    # The rename happened; the gap is reported, not hidden or retried.
    assert json.loads(path.read_text())["status"] == "CLOSED"
    monkeypatch.undo()
    assert c.get("/audit-entries").json()["entries"] == []
    assert not list(morth.database.rglob("*.tmp"))


def test_writes_wait_for_the_registry_lock_shared_with_case(c, h, morth):
    held = state(c, "challan", "CH-0064")
    release = threading.Event()
    locked = threading.Event()

    def holder() -> None:
        with registry_lock(morth.database):
            locked.set()
            release.wait(5)

    threading.Thread(target=holder).start()
    locked.wait(5)
    done: list[int] = []
    writer = threading.Thread(
        target=lambda: done.append(write(c, h, "challan", "CH-0064", {"paid": True},
                                         held=held).status_code)
    )
    writer.start()
    time.sleep(0.3)
    assert done == []
    release.set()
    writer.join(5)
    assert done == [200]


def test_missing_store_is_unavailable_and_never_created(tmp_path):
    settings = replace(load_settings(ROOT), morth_relpath="gone")
    c = TestClient(build_app(tmp_path, settings))
    h = {KEY_HEADER: source_key(tmp_path, "morth")}
    assert c.get("/record-state/challan/CH-0064").status_code == 503
    r = c.post(
        "/records",
        headers=h,
        json={"relation": "challan", "values": CHALLAN, "expected_hash": None, "reason": "QA"},
    )
    assert r.status_code == 503
    assert not (tmp_path / "gone").exists()
