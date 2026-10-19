"""SETU-0063: native noise, child conflicts, CRUD and immutable creation evidence."""

from test_edit import client_for

from common.source_access import KEY_HEADER, source_key


def test_anpr_insert_context_edit_delete_and_stale_child(anpr):
    c = client_for(anpr)
    h = {KEY_HEADER: source_key(anpr._app_root, "anpr")}
    raw = " any / noisy plate 63 "
    values = {
        "read_id": 900063,
        "plate_text": raw,
        "ocr_confidence": 0.4,
        "camera_id": "SYNTHETIC_CAMERA",
        "captured_at": "2026-10-19T12:00:00Z",
    }
    body = {
        "relation": "plate_reads",
        "values": values,
        "expected_hash": None,
        "reason": "synthetic evaluator demonstration",
        "synthetic_image_plate": "ZZ0AAA0063",
    }
    r = c.post("/records", json=body, headers=h)
    assert r.status_code == 200, r.text
    assert c.post("/records", json=body, headers=h).status_code == 409
    state = c.get("/record-state/plate_reads/900063").json()
    assert state["record"]["values"]["plate_text"] == raw
    image = c.get("/records/plate_reads/900063/image").json()
    assert image["state"] == "available"
    r = c.post(
        "/records",
        headers=h,
        json={
            "relation": "observed_vehicle",
            "values": {
                "read_id": 900063,
                "make_seen": "TST make",
                "model_seen": "TST MODEL",
                "colour_seen": "BLU",
            },
            "expected_hash": None,
            "reason": "context",
        },
    )
    assert r.status_code == 200, r.text
    stale = {
        "expected_hash": state["record"]["content_hash"],
        "expected_children_hash": state["children_hash"],
        "values": {},
        "reason": "delete",
    }
    assert (
        c.request("DELETE", "/records/plate_reads/900063", json=stale, headers=h).status_code == 409
    )
    state = c.get("/record-state/plate_reads/900063").json()
    body = {
        "expected_hash": state["record"]["content_hash"],
        "expected_children_hash": state["children_hash"],
        "values": {"plate_text": " new ? plate "},
        "reason": "retain original image",
    }
    r = c.patch("/records/plate_reads/900063", json=body, headers=h)
    assert r.status_code == 200, r.text
    assert c.get("/records/plate_reads/900063/image").json()["sha256"] == image["sha256"]
    state = c.get("/record-state/plate_reads/900063").json()
    body.update(
        expected_hash=state["record"]["content_hash"],
        expected_children_hash=state["children_hash"],
        values={},
    )
    assert (
        c.request("DELETE", "/records/plate_reads/900063", json=body, headers=h).status_code == 200
    )
    assert c.get("/records/plate_reads/900063").status_code == 404
    history = c.get("/audit", params={"relation": "plate_reads", "key": "900063"}).json()["entries"]
    assert history[0]["before"]["plate_text"] == " new ? plate "
    assert history[0]["children_before"][0]["values"]["model_seen"] == "TST MODEL"
    assert history[0]["after"] is None


def test_native_context_audit_failure_rolls_back_and_fk_noise_validation(anpr):
    from sources.anpr.store import connect

    c = client_for(anpr)
    h = {KEY_HEADER: source_key(anpr._app_root, "anpr")}
    state = c.get("/record-state/observed_vehicle/1").json()
    body = {
        "expected_hash": state["record"]["content_hash"],
        "expected_children_hash": state["children_hash"],
        "values": {"model_seen": " m0del? "},
        "reason": "synthetic rollback",
    }
    with connect(anpr.database) as conn:
        conn.execute(
            "CREATE TRIGGER reject_native_audit BEFORE INSERT ON source_edit_audit "
            "BEGIN SELECT RAISE(ABORT,'audit failure'); END"
        )
    assert c.patch("/records/observed_vehicle/1", headers=h, json=body).status_code == 503
    assert c.get("/record-state/observed_vehicle/1").json() == state
    with connect(anpr.database) as conn:
        conn.execute("DROP TRIGGER reject_native_audit")
        conn.execute("UPDATE observed_vehicle SET colour_seen='external' WHERE read_id=1")
    assert c.patch("/records/observed_vehicle/1", headers=h, json=body).status_code == 409
    body = {
        "relation": "observed_vehicle",
        "values": {"read_id": 9999, "colour_seen": "BLU"},
        "expected_hash": None,
        "reason": "bad parent",
    }
    assert c.post("/records", headers=h, json=body).status_code == 422
    assert c.post("/records", json=body).status_code == 401


def test_deleted_read_id_can_be_reinserted_with_different_creation_image(anpr):
    c = client_for(anpr)
    h = {KEY_HEADER: source_key(anpr._app_root, "anpr")}
    body = {
        "relation": "plate_reads",
        "values": {
            "read_id": 900063,
            "plate_text": "raw noise",
            "ocr_confidence": 0.5,
            "camera_id": "SYNTHETIC_CAMERA",
            "captured_at": "2026-10-19",
        },
        "expected_hash": None,
        "reason": "synthetic reinsertion",
        "synthetic_image_plate": "ZZ0AAA0063",
    }
    assert c.post("/records", json=body, headers=h).status_code == 200
    first = c.get("/records/plate_reads/900063/image").json()
    state = c.get("/record-state/plate_reads/900063").json()
    assert (
        c.request(
            "DELETE",
            "/records/plate_reads/900063",
            headers=h,
            json={
                "expected_hash": state["record"]["content_hash"],
                "expected_children_hash": state["children_hash"],
                "reason": "delete synthetic read",
            },
        ).status_code
        == 200
    )
    body["synthetic_image_plate"] = "ZZ0AAA0064"
    r = c.post("/records", json=body, headers=h)
    assert r.status_code == 200, r.text
    second = c.get("/records/plate_reads/900063/image").json()
    assert first["sha256"] != second["sha256"] and first["image_ref"] != second["image_ref"]
    assert c.get(first["wrapper_reference"]).status_code == 404
    assert c.get(second["wrapper_reference"]).status_code == 200


def test_missing_anpr_database_is_never_created_by_editor_or_image_routes(anpr):
    anpr.database.unlink()
    c = client_for(anpr)
    h = {KEY_HEADER: source_key(anpr._app_root, "anpr")}
    for path in ["/record-state/plate_reads/1", "/records/plate_reads/1/image", "/audit?read_id=1"]:
        response = c.get(path)
        assert response.status_code == 503, (path, response.text)
        assert not anpr.database.exists()
    body = {
        "relation": "cameras",
        "values": {"camera_id": "test"},
        "expected_hash": None,
        "reason": "must not create a missing store",
    }
    assert c.post("/records", json=body, headers=h).status_code == 503
    assert not anpr.database.exists()
