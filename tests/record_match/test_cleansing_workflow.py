"""Evaluator enters noise, source Apply updates both search directions, Undo is conditional."""

import shutil
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_edit import client_for
from test_sql_edit import change, insert

from common.apitoken import HEADER, derive_token
from common.records import make_snapshot
from common.source_access import KEY_HEADER, set_access, source_key
from common.vocabulary import WireFormat
from mediator.app import create_app
from mediator.catalog import SourceCatalog, load_registrations
from sources.settings import load_settings
from wrappers.framework import create_app as wrapper_app
from wrappers.insurance import InsuranceSource
from wrappers.rto import RtoSource

ROOT = Path(__file__).resolve().parents[2]
SECRET = "synthetic0070operatorsecret1234567890"
PLATE = "ZZ9UND0070"


@pytest.fixture
def workflow(anpr, tmp_path, monkeypatch):
    root = tmp_path / "main"
    (root / "config/cleanse").mkdir(parents=True)
    for f in ("services.toml", "record-matcher.toml", "cleanse/dictionaries.json"):
        shutil.copy(ROOT / "config" / f, root / "config" / f)
    (root / ".env").write_text("GUI_OPERATOR_SECRET=" + SECRET + "\n")
    (root / ".env").chmod(0o600)
    rto = RtoSource(tmp_path / "rto", load_settings(ROOT))
    ins = InsuranceSource(tmp_path / "insurance", load_settings(ROOT))
    clients = {
        "anpr": client_for(anpr),
        "rto": TestClient(wrapper_app(rto, WireFormat.JSON)),
        "insurance": TestClient(wrapper_app(ins, WireFormat.JSON)),
    }
    roots = {"anpr": anpr._app_root, "rto": rto._app_root, "insurance": ins._app_root}
    headers = {s: {KEY_HEADER: source_key(roots[s], s)} for s in clients}
    insert(
        clients["rto"],
        headers["rto"],
        "owner",
        {"owner_id": 900071, "owner_full_name": "Synthetic evaluator"},
    )
    insert(
        clients["rto"],
        headers["rto"],
        "registration",
        {
            "registration_mark": PLATE,
            "owner_id": 900071,
            "chassis_no": "WORKFLOW0070",
            "engine_no": "WORKFLOW0070",
            "registered_on": "2026-10-19",
            "make": "TESTMAKE",
            "model": "SWIFT",
            "colour": "BLUE",
        },
    )
    insert(
        clients["insurance"],
        headers["insurance"],
        "insurer",
        {"insurer_code": "PB0071", "insurer_name": "Synthetic evaluator"},
    )
    insert(
        clients["insurance"],
        headers["insurance"],
        "policy",
        {
            "policy_no": "PB-POL-0071",
            "insurer_code": "PB0071",
            "vehicle_regn": "ZZ9UNDOO7O",
            "start_dt": "19-10-2026",
            "end_dt": "19-10-2027",
            "premium_inr": "15.00",
            "pol_status": "A",
            "cover_type": "THIRD_PARTY",
        },
    )
    insert(
        clients["anpr"],
        headers["anpr"],
        "plate_reads",
        {
            "read_id": 900070,
            "plate_text": "ZZ9UNDOO7O",
            "ocr_confidence": 0.7,
            "camera_id": "SYNTHETIC_CAMERA",
            "captured_at": "2026-10-19T00:00:00Z",
        },
    )
    from sources.anpr.images import attach_image
    from sources.anpr.store import connect

    with connect(anpr.database) as conn:
        attach_image(conn, anpr.database, 900070, PLATE, level="clean")
    insert(
        clients["anpr"],
        headers["anpr"],
        "observed_vehicle",
        {
            "read_id": 900070,
            "make_seen": "TESTMAKE",
            "model_seen": "Swfit",
            "colour_seen": "BLU",
            "body_type": "SEDAN",
        },
    )

    def dispatch(req):
        s = {7101: "anpr", 7102: "insurance", 7103: "rto"}.get(req.url.port)
        if s is None:
            other = {7104: "theft", 7105: "morth"}[req.url.port]
            return httpx.Response(200, json=make_snapshot(other, []).model_dump(mode="json"))
        response = clients[s].request(
            req.method,
            req.url.path + ("?" + req.url.query.decode() if req.url.query else ""),
            content=req.content,
            headers=dict(req.headers),
        )

        # TestClient already decoded gzip; do not label the decoded body as wire bytes.
        return httpx.Response(
            response.status_code,
            content=response.content,
            headers={
                k: v
                for k, v in response.headers.items()
                if k not in {"content-encoding", "content-length"}
            },
        )

    transport = httpx.Client(transport=httpx.MockTransport(dispatch))
    monkeypatch.setattr(
        SourceCatalog,
        "from_app",
        classmethod(
            lambda cls, p, client=None: SourceCatalog(load_registrations(p), client=transport)
        ),
    )
    for s, port in [("anpr", 7101), ("rto", 7103), ("insurance", 7102)]:
        set_access(root, s, f"http://127.0.0.1:{port}", source_key(roots[s], s))
    api = TestClient(create_app(root, autorun=False))
    api.headers[HEADER] = derive_token(SECRET)
    try:
        yield api, clients, headers, transport
    finally:
        change(clients["rto"], headers["rto"], "registration", PLATE, {}, method="DELETE")
        change(clients["rto"], headers["rto"], "owner", 900071, {}, method="DELETE")
        change(
            clients["insurance"], headers["insurance"], "policy", "PB-POL-0071", {}, method="DELETE"
        )
        change(clients["insurance"], headers["insurance"], "insurer", "PB0071", {}, method="DELETE")


def test_evaluator_mixed_noise_apply_both_directions_and_conditional_undo(workflow):
    api, clients, headers, _ = workflow
    r = api.post("/cleanse/scan", json={"scope": "read", "read_id": 900070})
    assert r.status_code == 200, r.text
    scan = r.json()
    proposals = [p for p in scan["proposals"] if p["status"] == "proposed"]
    assert {p["attribute"]: p["suggested"] for p in proposals if p["source"] == "anpr"} == {
        "plate_text": PLATE,
        "model_seen": "SWIFT",
        "colour_seen": "BLUE",
    }
    # Preview alone cannot mutate a row.
    assert (
        clients["anpr"]
        .get("/record-state/observed_vehicle/900070")
        .json()["record"]["values"]["model_seen"]
        == "Swfit"
    )
    review = api.post("/cleanse/review", json={"scan": scan}).json()
    r = api.post("/cleanse/apply", json={"items": review["items"], "reason": "Evaluator rehearsal"})
    assert r.status_code == 200, r.text
    assert all(x["status"] == "applied" for x in r.json()["outcomes"])
    for direction in ("vehicles", "records"):
        result = api.post("/match/" + direction, json={"plate": PLATE}).json()
        native = [
            row
            for evidence in result["record_pool"]
            for row in [evidence["plate"]["record"], *evidence["support"]]
        ]
        values = [
            row["values"]
            for row in native
            if row["source_id"] == "anpr" and row["key"].get("read_id") == 900070
        ]
        assert any(v.get("plate_text") == PLATE for v in values)
        assert any(
            v.get("model_seen") == "SWIFT" and v.get("colour_seen") == "BLUE" for v in values
        )
    for item in reversed(r.json()["outcomes"]):
        ref = item["audit_ref"]
        source = item["source"]
        entry = api.get(f"/registry/{source}/audit-entry/{ref}").json()
        assert "dictionary_version" in entry and "proposals" in entry["evidence"]
        inverse = api.post(
            f"/registry/{source}/audit/{ref}/undo", json={"reason": "Rehearsal inverse"}
        )
        assert inverse.status_code == 200, inverse.text
    assert (
        clients["anpr"]
        .get("/record-state/observed_vehicle/900070")
        .json()["record"]["values"]["model_seen"]
        == "Swfit"
    )
    # Repeat repair, then a direct edit invalidates Undo.
    scan = api.post("/cleanse/scan", json={"scope": "read", "read_id": 900070}).json()
    items = api.post("/cleanse/review", json={"scan": scan}).json()["items"]
    applied = api.post("/cleanse/apply", json={"items": items, "reason": "Repeat"}).json()[
        "outcomes"
    ]
    target = next(x for x in applied if x["relation"] == "observed_vehicle")
    change(clients["anpr"], headers["anpr"], "observed_vehicle", 900070, {"colour_seen": "RED"})
    result = api.post(
        f"/registry/anpr/audit/{target['audit_ref']}/undo", json={"reason": "Must refuse"}
    )
    assert result.status_code == 409 and "Undo conflict" in result.text


def test_signed_preview_stale_parent_children_and_forged_review(workflow):
    api, clients, headers, _ = workflow
    scan = api.post("/cleanse/scan", json={"scope": "read", "read_id": 900070}).json()
    forged = dict(scan, confident_count=1234)
    assert api.post("/cleanse/review", json={"scan": forged}).status_code == 409
    change(clients["anpr"], headers["anpr"], "observed_vehicle", 900070, {"colour_seen": "RED"})
    review = api.post("/cleanse/review", json={"scan": scan}).json()
    assert not review["items"]
    assert {x["relation"] for x in review["refused"]} == {"plate_reads", "observed_vehicle"}


def test_lost_response_is_unknown_and_never_resends(workflow):
    from fastapi import HTTPException

    api, clients, _, _ = workflow
    scan = api.post("/cleanse/scan", json={"scope": "read", "read_id": 900070}).json()
    items = api.post("/cleanse/review", json={"scan": scan}).json()["items"]
    original = api.app.state.registry_proxy
    writes = []

    def lost(method, path, body=None, source="anpr"):
        result = original(method, path, body, source)
        if method == "PATCH":
            writes.append(path)
            raise HTTPException(502, "Write outcome unknown: reload the record before acting")
        return result

    api.app.state.registry_proxy = lost
    result = api.post(
        "/cleanse/apply", json={"items": items, "reason": "Lost response test"}
    ).json()
    assert result["outcomes"][0]["status"] == "unknown"
    assert len(writes) == 1
    api.post("/cleanse/apply", json={"items": items, "reason": "Must not resend"})
    assert len(writes) == 1
    assert (
        clients["anpr"]
        .get("/record-state/plate_reads/900070")
        .json()["record"]["values"]["plate_text"]
        == PLATE
    )
    # Reload both ordinary record and audit, then take a new preview/review.
    assert (
        clients["anpr"]
        .get("/audit", params={"relation": "plate_reads", "key": "900070"})
        .json()["entries"]
    )
    fresh = api.post("/cleanse/scan", json={"scope": "read", "read_id": 900070}).json()
    assert all(p["attribute"] != "plate_text" for p in fresh["proposals"])


def test_insurance_image_evidence_and_rto_key_correction(workflow):
    api, clients, headers, _ = workflow
    scan = api.post("/cleanse/scan", json={"scope": "all"}).json()
    chosen = next(
        p
        for p in scan["proposals"]
        if p["source"] == "insurance" and p["key"].get("policy_no") == "PB-POL-0071"
    )
    assert chosen["status"] == "proposed" and chosen["suggested"] == PLATE
    review = api.post(
        "/cleanse/review",
        json={"scan": scan, "source": "insurance", "relation": "policy", "key": chosen["key"]},
    ).json()
    result = api.post(
        "/cleanse/apply", json={"items": review["items"], "reason": "Insurance evidence"}
    ).json()
    assert result["outcomes"][0]["status"] == "applied", result
    # The RTO key itself may be noisy. Require stored-image + ANPR context + insurance.
    noisy = "ZZ9UNDOO7O"
    change(clients["rto"], headers["rto"], "registration", PLATE, {"registration_mark": noisy})
    change(clients["anpr"], headers["anpr"], "plate_reads", 900070, {"plate_text": PLATE})
    scan = api.post(
        "/cleanse/scan", json={"scope": "registration", "registration_mark": noisy}
    ).json()
    chosen = next(p for p in scan["proposals"] if p["attribute"] == "registration_mark")
    assert chosen["status"] == "proposed" and chosen["suggested"] == PLATE, chosen
    review = api.post(
        "/cleanse/review",
        json={"scan": scan, "source": "rto", "relation": "registration", "key": chosen["key"]},
    ).json()
    result = api.post(
        "/cleanse/apply", json={"items": review["items"], "reason": "RTO identity witnesses"}
    ).json()
    assert result["outcomes"][0]["status"] == "applied", result
    ref = result["outcomes"][0]["audit_ref"]
    assert (
        api.post(
            f"/registry/rto/audit/{ref}/undo", json={"reason": "Restore RTO noise"}
        ).status_code
        == 200
    )
    change(clients["rto"], headers["rto"], "registration", noisy, {"registration_mark": PLATE})


def test_source_failure_keeps_counts_incomplete_and_clean_neighbour_untouched(workflow):
    from fastapi import HTTPException

    api, clients, _, _transport = workflow
    original = api.app.state.registry_image
    api.app.state.registry_image = lambda *args: (_ for _ in ()).throw(
        HTTPException(502, "ANPR unavailable")
    )
    scan = api.post("/cleanse/scan", json={"scope": "read", "read_id": 900070}).json()
    plate = next(p for p in scan["proposals"] if p["attribute"] == "plate_text")
    assert plate["status"] == "unresolved" and plate["suggested"] is None
    api.app.state.registry_image = original
    assert (
        clients["anpr"].get("/record-state/plate_reads/1").json()["record"]["values"]["plate_text"]
        == "ZZ0AAA0001"
    )
