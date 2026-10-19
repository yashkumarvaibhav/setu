"""Real PostgreSQL/MariaDB native writes: no driver mocks for transaction claims."""

from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from common.source_access import KEY_HEADER, source_key
from common.vocabulary import WireFormat
from sources.settings import load_settings
from wrappers.framework import create_app
from wrappers.insurance import InsuranceSource
from wrappers.rto import RtoSource

APP = Path(__file__).resolve().parents[2]


@pytest.fixture(params=["rto", "insurance"])
def sql_source(request, tmp_path):
    cls = RtoSource if request.param == "rto" else InsuranceSource
    source = cls(tmp_path, load_settings(APP))
    client = TestClient(create_app(source, WireFormat.JSON))
    return source, client, {KEY_HEADER: source_key(tmp_path, source.source_id)}


def insert(c, h, relation, values):
    r = c.post(
        "/records",
        headers=h,
        json={
            "relation": relation,
            "values": values,
            "expected_hash": None,
            "reason": "SETU-0063 synthetic QA",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def change(c, h, relation, key, values, *, method="PATCH", state=None):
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
            "reason": "SETU-0063 synthetic QA",
        },
    )


def test_real_sql_crud_fk_noise_and_direct_conflict(sql_source):
    s, c, h = sql_source
    if s.source_id == "rto":
        parent, pk, key = "owner", "owner_id", 900063
        relation, rowkey = "registration", " synthetic / plate 0063 "
        row = {
            "registration_mark": rowkey,
            "chassis_no": "PARTB-CHASSIS-0063",
            "engine_no": "PARTB-ENGINE-0063",
            "owner_id": key,
            "registered_on": "2026-10-19",
            "model": " N0isy model? ",
            "colour": "BLU",
        }
        child = "fitness"
        childrow = {"registration_mark": rowkey, "fitness_valid_upto": "2027-01-01"}
        field = "model"
        insert(c, h, parent, {pk: key, "owner_full_name": "Synthetic Owner 0063"})
    else:
        parent, pk, key = "insurer", "insurer_code", "PB0063"
        relation, rowkey = "policy", "PARTB-POL-0063"
        row = {
            "policy_no": rowkey,
            "vehicle_regn": " any / plate in any format 0063 ",
            "insurer_code": key,
            "start_dt": "19-10-2026",
            "end_dt": "18-10-2027",
            "premium_inr": "1234.50",
            "pol_status": "A",
            "cover_type": "THIRD_PARTY",
        }
        child = "claim"
        childrow = {
            "claim_id": "PARTB-CLAIM-0063",
            "policy_no": rowkey,
            "claim_amount_inr": "42.25",
            "claim_dt": "19-10-2026",
            "claim_status": "OPEN",
        }
        field = "vehicle_regn"
        insert(c, h, parent, {pk: key, "insurer_name": "Synthetic Insurer 0063"})
    try:
        insert(c, h, relation, row)
        insert(c, h, child, childrow)
        # A child edit at unchanged row count invalidates a previously reviewed parent.
        frozen = c.get(f"/record-state/{relation}/{quote(rowkey, safe='')}").json()
        with s._open() as conn, conn.cursor() as cur:
            if s.source_id == "rto":
                cur.execute(
                    "UPDATE fitness SET puc_valid_upto=%s WHERE registration_mark=%s",
                    ("2027-02-01", rowkey),
                )
            else:
                cur.execute(
                    "UPDATE claim SET claim_status=%s WHERE claim_id=%s",
                    ("CLOSED", "PARTB-CLAIM-0063"),
                )
            conn.commit()
        assert change(c, h, relation, rowkey, {}, method="DELETE", state=frozen).status_code == 409
        state = c.get(f"/record-state/{relation}/{quote(rowkey, safe='')}").json()
        assert state["record"]["values"][field] == row[field]
        assert change(c, h, parent, key, {}, method="DELETE").status_code == 422
        assert change(c, h, relation, rowkey, {field: " another noisy value "}).status_code == 200
        assert change(c, h, relation, rowkey, {field: "stale"}, state=state).status_code == 409
        state = c.get(f"/record-state/{relation}/{quote(rowkey, safe='')}").json()
        with s._open() as conn, conn.cursor() as cur:
            cur.execute(
                f"UPDATE {relation} SET {field}=%s WHERE "
                + ("registration_mark" if s.source_id == "rto" else "policy_no")
                + "=%s",
                ("direct same-row-count edit", rowkey),
            )
            conn.commit()
        assert change(c, h, relation, rowkey, {field: "stale"}, state=state).status_code == 409
        rows = c.get("/records").json()["records"]
        assert any(r["values"].get(field) == "direct same-row-count edit" for r in rows)
        if s.source_id == "rto":
            insert(
                c,
                h,
                "hypothecation",
                {
                    "registration_mark": rowkey,
                    "financier_name": "Synthetic bank",
                    "hp_active": True,
                },
            )
            newkey = " renamed / raw plate 0063 "
            assert change(c, h, relation, rowkey, {"registration_mark": newkey}).status_code == 200
            assert c.get(f"/record-state/registration/{quote(rowkey, safe='')}").status_code == 404
            rowkey = newkey
            state = c.get(f"/record-state/registration/{quote(rowkey, safe='')}").json()
            assert {r["relation"] for r in state["children"]} == {"fitness", "hypothecation"}
            assert all(r["key"]["registration_mark"] == newkey for r in state["children"])
        assert change(c, h, relation, rowkey, {}, method="DELETE").status_code == 200
        assert c.get(f"/record-state/{relation}/{quote(rowkey, safe='')}").status_code == 404
    finally:
        with s._open() as conn, conn.cursor() as cur:
            if s.source_id == "rto":
                cur.execute(
                    "DELETE FROM fitness WHERE registration_mark IN (%s,%s)",
                    (" synthetic / plate 0063 ", " renamed / raw plate 0063 "),
                )
                cur.execute(
                    "DELETE FROM hypothecation WHERE registration_mark IN (%s,%s)",
                    (" synthetic / plate 0063 ", " renamed / raw plate 0063 "),
                )
                cur.execute("DELETE FROM registration WHERE owner_id=%s", (key,))
            else:
                cur.execute("DELETE FROM claim WHERE claim_id=%s", ("PARTB-CLAIM-0063",))
                cur.execute("DELETE FROM policy WHERE insurer_code=%s", (key,))
            cur.execute(f"DELETE FROM {parent} WHERE {pk}=%s", (key,))
            conn.commit()


def test_sql_audit_failure_rollback_and_source_auth(sql_source):
    s, c, h = sql_source
    relation = "owner" if s.source_id == "rto" else "insurer"
    key = 900064 if s.source_id == "rto" else "PB0064"
    pk = "owner_id" if s.source_id == "rto" else "insurer_code"
    field = "owner_full_name" if s.source_id == "rto" else "insurer_name"
    insert(c, h, relation, {pk: key, field: "Synthetic audit test"})
    try:
        assert c.get("/write-access").status_code == 401
        assert c.get("/write-access", headers={KEY_HEADER: "other-source-key"}).status_code == 401
        assert c.get("/write-access", headers=h).json()["source_id"] == s.source_id
        before = c.get(f"/record-state/{relation}/{key}").json()
        with s._open() as conn, conn.cursor() as cur:
            if s.source_id == "rto":
                cur.execute(
                    "CREATE FUNCTION setu0063_reject() RETURNS trigger LANGUAGE plpgsql AS "
                    "$$ BEGIN RAISE EXCEPTION 'injected audit failure'; END $$"
                )
                cur.execute(
                    "CREATE TRIGGER setu0063_reject BEFORE INSERT ON source_edit_audit "
                    "FOR EACH ROW EXECUTE FUNCTION setu0063_reject()"
                )
            else:
                cur.execute(
                    "CREATE TRIGGER setu0063_reject BEFORE INSERT ON source_edit_audit "
                    "FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='audit failure'"
                )
            conn.commit()
        result = change(c, h, relation, key, {field: "must rollback"})
        assert result.status_code == 503, result.text
        assert c.get(f"/record-state/{relation}/{key}").json() == before
    finally:
        with s._open() as conn, conn.cursor() as cur:
            cur.execute(
                "DROP TRIGGER IF EXISTS setu0063_reject"
                + (" ON source_edit_audit" if s.source_id == "rto" else "")
            )
            if s.source_id == "rto":
                cur.execute("DROP FUNCTION IF EXISTS setu0063_reject()")
            cur.execute(f"DELETE FROM {relation} WHERE {pk}=%s", (key,))
            conn.commit()


@pytest.mark.parametrize("sql_source", ["insurance"], indirect=True)
def test_insurance_native_key_lookup_case_does_not_turn_unchanged_key_into_rename(sql_source):
    s, c, h = sql_source
    insert(c, h, "insurer", {"insurer_code": "PB0065", "insurer_name": "Synthetic native key test"})
    try:
        # MariaDB's native case-insensitive lookup returns the stored spelling.
        state = c.get("/record-state/insurer/pb0065").json()
        assert state["record"]["key"] == {"insurer_code": "PB0065"}
        r = change(
            c,
            h,
            "insurer",
            "pb0065",
            {"insurer_code": "PB0065", "insurer_name": "Updated"},
            state=state,
        )
        assert r.status_code == 200, r.text
    finally:
        with s._open() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM insurer WHERE insurer_code=%s", ("PB0065",))
            conn.commit()
