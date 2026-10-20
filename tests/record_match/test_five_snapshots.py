"""Combined source snapshots preserve native locators and cap honesty."""

import json
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from common.vocabulary import WireFormat
from sources.settings import load_settings
from sources.theft.schema import apply_schema
from sources.theft.store import connect
from wrappers.framework import create_app
from wrappers.morth import MorthSource
from wrappers.theft import TheftSource

ROOT = Path(__file__).resolve().parents[2]


def test_theft_combines_both_relations_and_refreshes_after_commit(tmp_path):
    path = tmp_path / "theft.sqlite"
    settings = replace(load_settings(ROOT), theft_relpath=str(path))
    with connect(path) as conn:
        apply_schema(conn)
        conn.execute(
            "INSERT INTO theft_report(fir_no,veh_reg_num,reported_on) "
            "VALUES ('FIR-NOISY','zz oaba oo6o','2026-10-19')"
        )
        conn.execute(
            "INSERT INTO scrappage(cert_no,veh_reg_num,scrapped_on) "
            "VALUES ('CERT-NOISY','zz 0aba 0060','2026-10-19')"
        )
    source = TheftSource(tmp_path, settings)
    client = TestClient(create_app(source, WireFormat.CSV))
    snapshot = client.get("/records").json()
    assert snapshot["complete"]
    assert {r["relation"] for r in snapshot["records"]} == {"scrappage", "theft_report"}
    assert snapshot["records"][1]["values"]["veh_reg_num"] == "zz oaba oo6o"
    assert not source.records(cap=1).complete
    assert source.records(cap=2).complete
    with connect(path) as conn:
        conn.execute("UPDATE theft_report SET veh_reg_num='CHANGED' WHERE fir_no='FIR-NOISY'")
    assert client.get("/records").json()["digest"] != snapshot["digest"]


def test_morth_combines_documents_under_its_writer_lock_and_caps(tmp_path):
    root = tmp_path / "morth"
    for relation in ("challan", "enforcement_case"):
        (root / relation).mkdir(parents=True)
    (root / "challan" / "C1.json").write_text(
        json.dumps({"challan_no": "C1", "vehicle_id": "zz-0aba-0060"})
    )
    (root / "enforcement_case" / "E1.json").write_text(
        json.dumps({"case_ref": "E1", "vehicle_id": "zz-oaba-oo6o"})
    )
    source = MorthSource(tmp_path, replace(load_settings(ROOT), morth_relpath=str(root)))
    snap = source.records()
    assert snap.complete and {r.relation for r in snap.records} == {"challan", "enforcement_case"}
    assert snap.records[1].key == {"case_ref": "E1"}
    assert not source.records(cap=1).complete and source.records(cap=2).complete
    assert TestClient(create_app(source, WireFormat.JSON)).get("/records").status_code == 200
    (root / "challan" / "C1.json").unlink()
    assert source.records().digest != snap.digest


def test_snapshot_transport_is_gzip_and_value_only_edits_remain_fresh(tmp_path):
    """The Wi-Fi hop carries compressed complete evidence, never cached snapshots."""
    from manage.setup import write_configuration
    from wrappers.serve import build

    write_configuration(tmp_path, "operator", "gate-test-password-123")
    db = tmp_path / "var/db/theft.sqlite"
    db.parent.mkdir(parents=True, exist_ok=True)
    with connect(db) as conn:
        apply_schema(conn)
        conn.executemany(
            "INSERT INTO theft_report(fir_no,veh_reg_num,reported_on) VALUES (?,?,?)",
            [(f"GZIP-{i}", "ZZ0AAA0001", "2026/10/19") for i in range(12)],
        )
    client = TestClient(build("theft", tmp_path))
    a = client.get("/records", headers={"Accept-Encoding": "gzip"})
    assert a.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in a.headers["vary"].lower()
    assert int(a.headers["content-length"]) < len(a.content)
    with connect(db) as conn:
        conn.execute("UPDATE theft_report SET veh_reg_num='ZZ0AAA0002' WHERE fir_no='GZIP-0'")
    b = client.get("/records", headers={"Accept-Encoding": "gzip"})
    assert a.json()["rows_returned"] == b.json()["rows_returned"]
    assert a.json()["digest"] != b.json()["digest"]
    plain = client.get("/records", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers
    assert plain.json()["digest"] == b.json()["digest"]
