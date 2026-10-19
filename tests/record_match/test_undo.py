"""Conditional inverse writes pin exact rows, children, image metadata and audit atomicity."""

from test_edit import client_for
from test_sql_edit import change, insert, sql_source  # noqa: F401

from common.source_access import KEY_HEADER, source_key


def undo(c, h, ref, expected=200):
    r = c.post(
        f"/audit/{ref}/undo", headers=h, json={"reason": "Synthetic undo rehearsal", "actor": "qa"}
    )
    assert r.status_code == expected, r.text
    return r.json()


def test_anpr_undo_exact_restoration_conflicts_and_inverse_link(anpr):
    c = client_for(anpr)
    h = {KEY_HEADER: source_key(anpr._app_root, "anpr")}
    original = c.get("/record-state/plate_reads/1").json()
    r = change(c, h, "plate_reads", 1, {"plate_text": "ZZOAAAOOO1"})
    assert r.status_code == 200
    ref = r.json()["audit_ref"]
    assert c.post(f"/audit/{ref}/undo", json={"reason": "no key"}).status_code == 401
    inverse = undo(c, h, ref)
    assert c.get("/record-state/plate_reads/1").json() == original
    entry = c.get(f"/audit/{inverse['audit_ref']}").json()
    assert entry["inverse_of"] == ref and entry["after"] == original["record"]["values"]
    undo(c, h, ref, 409)
    r = change(c, h, "plate_reads", 1, {"plate_text": "ZZOAAAOOO1"})
    ref = r.json()["audit_ref"]
    change(c, h, "observed_vehicle", 1, {"colour_seen": "RED"})
    undo(c, h, ref, 409)
    assert (
        c.get("/record-state/observed_vehicle/1").json()["record"]["values"]["colour_seen"] == "RED"
    )


def test_anpr_delete_undo_restores_children_and_insert_inverse_checks_dependencies(anpr):
    c = client_for(anpr)
    h = {KEY_HEADER: source_key(anpr._app_root, "anpr")}
    original = c.get("/record-state/plate_reads/1").json()
    ref = change(c, h, "plate_reads", 1, {}, method="DELETE").json()["audit_ref"]
    undo(c, h, ref)
    assert c.get("/record-state/plate_reads/1").json() == original
    r = insert(c, h, "cameras", {"camera_id": "SYNTHETIC_UNDO_CAMERA"})
    undo(c, h, r["audit_ref"])
    assert c.get("/record-state/cameras/SYNTHETIC_UNDO_CAMERA").status_code == 404


def test_anpr_undo_audit_failure_rolls_back(anpr):
    from sources.anpr.store import connect

    c = client_for(anpr)
    h = {KEY_HEADER: source_key(anpr._app_root, "anpr")}
    ref = change(c, h, "plate_reads", 1, {"plate_text": "ZZOAAAOOO1"}).json()["audit_ref"]
    before = c.get("/record-state/plate_reads/1").json()
    with connect(anpr.database) as conn:
        conn.execute(
            "CREATE TRIGGER reject_undo BEFORE INSERT ON source_edit_audit "
            "BEGIN SELECT RAISE(ABORT,'audit failure'); END"
        )
    undo(c, h, ref, 503)
    assert c.get("/record-state/plate_reads/1").json() == before


def test_real_sql_undo_primary_key_children_and_direct_edit(sql_source):  # noqa: F811
    s, c, h = sql_source
    if s.source_id == "rto":
        insert(c, h, "owner", {"owner_id": 900070, "owner_full_name": "Synthetic undo"})
        rel, key, field = "registration", "ZZ-0U-ND-0070", "model"
        insert(
            c,
            h,
            rel,
            {
                "registration_mark": key,
                "owner_id": 900070,
                "chassis_no": "UNDO0070",
                "engine_no": "UNDO0070",
                "registered_on": "2026-10-19",
                "model": "Swfit",
                "colour": "BLU",
            },
        )
        insert(c, h, "fitness", {"registration_mark": key, "fitness_valid_upto": "2027-01-01"})
        newkey = "ZZ-0U-ND-0071"
        values = {"registration_mark": newkey, "model": "SWIFT", "colour": "BLUE"}
    else:
        insert(c, h, "insurer", {"insurer_code": "PB0070", "insurer_name": "Synthetic undo"})
        rel, key, field = "policy", "PARTB-POL-0070", "vehicle_regn"
        insert(
            c,
            h,
            rel,
            {
                "policy_no": key,
                "insurer_code": "PB0070",
                "vehicle_regn": "ZZOABAOO7O",
                "start_dt": "19-10-2026",
                "end_dt": "19-10-2027",
                "premium_inr": "12.50",
                "pol_status": "A",
                "cover_type": "THIRD_PARTY",
            },
        )
        insert(
            c,
            h,
            "claim",
            {"claim_id": "PARTB-CLAIM-0070", "policy_no": key, "claim_amount_inr": "4.25"},
        )
        newkey = key
        values = {"vehicle_regn": "ZZ0ABA0070"}
    try:
        original = c.get(f"/record-state/{rel}/{key}").json()
        ref = change(c, h, rel, key, values).json()["audit_ref"]
        undo(c, h, ref)
        assert c.get(f"/record-state/{rel}/{key}").json() == original
        ref = change(c, h, rel, key, values).json()["audit_ref"]
        with s._open() as conn, conn.cursor() as cur:
            cur.execute(
                f"UPDATE {rel} SET {field}=%s WHERE "
                + ("registration_mark" if rel == "registration" else "policy_no")
                + "=%s",
                ("later direct edit", newkey),
            )
            conn.commit()
        undo(c, h, ref, 409)
        ref = change(c, h, rel, newkey, {}, method="DELETE").json()["audit_ref"]
        undo(c, h, ref)
        assert c.get(f"/record-state/{rel}/{newkey}").status_code == 200
    finally:
        change(c, h, rel, newkey, {}, method="DELETE")
        change(
            c,
            h,
            "owner" if rel == "registration" else "insurer",
            900070 if rel == "registration" else "PB0070",
            {},
            method="DELETE",
        )


def test_undo_delete_refuses_reused_key_without_erasing_replacement(anpr):
    c = client_for(anpr)
    h = {KEY_HEADER: source_key(anpr._app_root, "anpr")}
    original = c.get("/record-state/plate_reads/1").json()["record"]["values"]
    ref = change(c, h, "plate_reads", 1, {}, method="DELETE").json()["audit_ref"]
    replacement = dict(original, plate_text="ZZ9NEW0070")
    replacement.pop("image_ref", None)
    insert(c, h, "plate_reads", replacement)
    undo(c, h, ref, 409)
    assert (
        c.get("/record-state/plate_reads/1").json()["record"]["values"]["plate_text"]
        == "ZZ9NEW0070"
    )
