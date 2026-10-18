"""SETU-0059: authenticated stale-safe plate editing and atomic SQLite audit."""

from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from common.source_access import KEY_HEADER, ensure_source_key, source_key, stored_key
from common.vocabulary import WireFormat
from manage.attach import attach, detach
from sources.anpr.store import connect
from wrappers.anpr import AnprSource
from wrappers.framework import create_app


def client_for(source: AnprSource) -> TestClient:
    return TestClient(create_app(source, WireFormat.JSON))


def read(client: TestClient) -> dict:
    response = client.get("/records/plate_reads/1")
    assert response.status_code == 200, response.text
    return response.json()


def edit_body(row: dict, plate: str = "ZZ0AAA0002") -> dict:
    return {
        "expected_hash": row["content_hash"],
        "plate_text": plate,
        "reason": "synthetic demonstration",
        "actor": "operator",
    }


def test_key_private_stable_and_source_scoped(anpr: AnprSource) -> None:
    root = anpr._app_root
    key = source_key(root, "anpr")
    assert key == ensure_source_key(root, "anpr")
    assert key != ensure_source_key(root, "morth")
    assert (root / "var/private/anpr.write-key").stat().st_mode & 0o777 == 0o600
    client = client_for(anpr)
    for token in (None, "wrong", source_key(root, "morth")):
        headers = {} if token is None else {KEY_HEADER: token}
        assert client.get("/write-access", headers=headers).status_code == 401
        assert (
            client.patch(
                "/records/plate_reads/1", json=edit_body(read(client)), headers=headers
            ).status_code
            == 401
        )
    assert client.get("/write-access", headers={KEY_HEADER: key}).json() == {
        "source_id": "anpr",
        "write_access": True,
    }
    assert key not in client.get("/records").text


def test_patch_audit_and_data_commit_together_and_noise_preserved(anpr: AnprSource) -> None:
    client = client_for(anpr)
    before = read(client)
    headers = {KEY_HEADER: source_key(anpr._app_root, "anpr")}
    new_raw = " zZ ?? 0A-AA 0002 "
    response = client.patch(
        "/records/plate_reads/1", json=edit_body(before, new_raw), headers=headers
    )
    assert response.status_code == 200, response.text
    assert read(client)["values"]["plate_text"] == new_raw
    audits = client.get("/audit", params={"read_id": 1}).json()["entries"]
    assert audits[0]["before"]["plate_text"] == before["values"]["plate_text"]
    assert audits[0]["after"]["plate_text"] == new_raw
    assert audits[0]["actor"] == "operator" and audits[0]["reason"]
    assert (
        audits[0]["old_locator"]
        == audits[0]["new_locator"]
        == {"source_id": "anpr", "relation": "plate_reads", "key": {"read_id": 1}}
    )
    assert audits[0]["config_version"]
    assert (
        client.patch("/records/plate_reads/1", json=edit_body(before), headers=headers).status_code
        == 409
    )


def test_direct_sqlite_change_invalidates_editor(anpr: AnprSource) -> None:
    client = client_for(anpr)
    before = read(client)
    with connect(anpr.database) as external:
        external.execute("UPDATE plate_reads SET speed_kmph=12 WHERE read_id=1")
    response = client.patch(
        "/records/plate_reads/1",
        json=edit_body(before),
        headers={KEY_HEADER: source_key(anpr._app_root, "anpr")},
    )
    assert response.status_code == 409
    assert client.get("/audit", params={"read_id": 1}).json()["entries"] == []


def test_audit_insert_failure_rolls_back_the_plate(anpr: AnprSource) -> None:
    client = client_for(anpr)
    before = read(client)
    with connect(anpr.database) as external:
        external.execute(
            "CREATE TRIGGER reject_audit BEFORE INSERT ON plate_edit_audit "
            "BEGIN SELECT RAISE(ABORT,'injected failure'); END"
        )
    response = client.patch(
        "/records/plate_reads/1",
        json=edit_body(before),
        headers={KEY_HEADER: source_key(anpr._app_root, "anpr")},
    )
    assert response.status_code == 503
    assert read(client)["values"] == before["values"]
    assert client.get("/audit", params={"read_id": 1}).json()["entries"] == []


def test_only_existing_plate_text_can_be_changed(anpr: AnprSource) -> None:
    client = client_for(anpr)
    headers = {KEY_HEADER: source_key(anpr._app_root, "anpr")}
    body = edit_body(read(client))
    assert client.patch("/records/plate_reads/999", json=body, headers=headers).status_code == 404
    body["speed_kmph"] = 42
    assert client.patch("/records/plate_reads/1", json=body, headers=headers).status_code == 422
    assert client.post("/records", json=body, headers=headers).status_code == 405
    assert client.delete("/records/plate_reads/1", headers=headers).status_code == 405


def test_attach_key_never_echoed_and_endpoint_changes_clear_it(
    tmp_path: Path, anpr: AnprSource
) -> None:
    wrapper = client_for(anpr)
    key = source_key(anpr._app_root, "anpr")

    def handler(req: httpx.Request) -> httpx.Response:
        response = wrapper.get(req.url.path, headers=dict(req.headers))
        return httpx.Response(response.status_code, json=response.json())

    transport = httpx.Client(transport=httpx.MockTransport(handler))
    attach(tmp_path, "anpr", "10.20.30.1", write_key=key, client=transport)
    endpoint = "http://10.20.30.1:7101"
    assert stored_key(tmp_path, "anpr", endpoint) == key
    attach(tmp_path, "anpr", "10.20.30.1", client=transport)
    assert stored_key(tmp_path, "anpr", endpoint) == key
    attach(tmp_path, "anpr", "10.20.30.2", client=transport)
    assert stored_key(tmp_path, "anpr", endpoint) is None
    attach(tmp_path, "anpr", "10.20.30.2", write_key="bad", client=transport)
    assert stored_key(tmp_path, "anpr", "http://10.20.30.2:7101") is None
    assert key not in (tmp_path / "config/services.local.toml").read_text()
    path = tmp_path / "var/private/write-access.json"
    assert path.stat().st_mode & 0o777 == 0o600
    detach(tmp_path, "anpr")
    assert stored_key(tmp_path, "anpr", "http://10.20.30.2:7101") is None
