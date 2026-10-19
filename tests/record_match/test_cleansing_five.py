"""SETU-0064: supported plate corrections on theft and MoRTH records Apply and Undo.

ANPR, theft and MoRTH are real owning wrappers. RTO and insurance are fixed synthetic
snapshots (no database containers needed) and OCR is a fixed hypothesis: this test is
about the write path, not plate reading, which `tests/ocr` covers separately.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from test_edit import client_for
from test_morth_crud import morth  # noqa: F401
from test_theft_crud import change, insert, theft  # noqa: F401

from common.apitoken import HEADER, derive_token
from common.records import content_hash, make_snapshot
from common.source_access import KEY_HEADER, set_access, source_key
from common.vocabulary import WireFormat
from mediator.app import create_app
from mediator.catalog import SourceCatalog, load_registrations
from ocr.models import Hypothesis, OcrResult
from sources.theft.store import connect
from wrappers.framework import create_app as wrapper_app
from wrappers.morth import build_app

ROOT = Path(__file__).resolve().parents[2]
SECRET = "synthetic0064operatorsecret1234567890"
PLATE = "ZZ9UND0070"
NOISY = "ZZ9UNDOO7O"
PORTS = {7101: "anpr", 7102: "insurance", 7103: "rto", 7104: "theft", 7105: "morth"}
REGISTRATION = make_snapshot(
    "rto",
    [
        (
            "registration",
            {"registration_mark": PLATE},
            {
                "registration_mark": PLATE,
                "make": "TESTMAKE",
                "model": "SWIFT",
                "colour": "BLUE",
            },
        )
    ],
)


def fake_ocr(_data: bytes, crop: Any = None) -> OcrResult:
    return OcrResult(
        state="ok",
        width=10,
        height=10,
        elapsed_ms=1.0,
        hypotheses=(
            Hypothesis(
                id="h1",
                region_id="r1",
                variant_id="v1",
                text=PLATE,
                raw_text=PLATE,
                confidence=90.0,
                words=(),
                variant_size=(10, 10),
                transform_chain=("synthetic test hypothesis",),
            ),
        ),
    )


@pytest.fixture
def five(anpr, theft, morth, tmp_path, monkeypatch):  # noqa: F811
    from sources.anpr.images import attach_image
    from sources.anpr.store import connect as anpr_connect

    root = tmp_path / "main"
    (root / "config/cleanse").mkdir(parents=True)
    for f in ("services.toml", "record-matcher.toml", "cleanse/dictionaries.json"):
        shutil.copy(ROOT / "config" / f, root / "config" / f)
    (root / ".env").write_text("GUI_OPERATOR_SECRET=" + SECRET + "\n")
    (root / ".env").chmod(0o600)
    clients = {
        "anpr": client_for(anpr),
        "theft": TestClient(wrapper_app(theft, WireFormat.CSV)),
        "morth": TestClient(build_app(morth._app_root, morth._settings)),
    }
    roots = {"anpr": anpr._app_root, "theft": theft._app_root, "morth": morth._app_root}
    keys = {s: {KEY_HEADER: source_key(roots[s], s)} for s in clients}
    with anpr_connect(anpr.database) as conn:
        conn.execute(
            "INSERT INTO plate_reads(read_id,plate_text,ocr_confidence,camera_id,captured_at) "
            "VALUES (900070,?,0.7,'SYNTHETIC_CAMERA','2026-10-19T00:00:00Z')",
            (NOISY,),
        )
        conn.execute(
            "INSERT INTO observed_vehicle(read_id,make_seen,model_seen,colour_seen,body_type) "
            "VALUES (900070,'TESTMAKE','SWIFT','BLUE','SEDAN')"
        )
        attach_image(conn, anpr.database, 900070, PLATE, level="clean")
    insert(
        clients["theft"],
        keys["theft"],
        "theft_report",
        {
            "fir_no": "FIR/0064/70",
            "veh_reg_num": NOISY.lower(),
            "reported_on": "2026/10/19",
            "recovery_status": "NOT_RECOVERED",
        },
    )
    case = {
        "case_ref": "MORTH/2026/000770",
        "vehicle_id": NOISY,
        "opened_on": "19/10/2026",
        "category": "STOLEN",
        "severity": "HIGH",
        "status": "OPEN",
        "reported_by_first_name": "Synthetic",
        "reported_by_last_name": "Officer",
        "evidence_bundle": json.dumps({"sighting_window": "2026-10-12/2026-10-18"}),
    }
    r = clients["morth"].post(
        "/records",
        headers=keys["morth"],
        json={
            "relation": "enforcement_case",
            "values": case,
            "expected_hash": None,
            "reason": "seed",
        },
    )
    assert r.status_code == 200, r.text

    def dispatch(req: httpx.Request) -> httpx.Response:
        source = PORTS[req.url.port or 0]
        if source == "insurance":
            return httpx.Response(200, json=make_snapshot("insurance", []).model_dump(mode="json"))
        if source == "rto":
            if req.url.path == "/records":
                return httpx.Response(200, json=REGISTRATION.model_dump(mode="json"))
            record = REGISTRATION.records[0].model_dump(mode="json")
            return httpx.Response(
                200, json={"record": record, "children": [], "children_hash": content_hash([])}
            )
        response = clients[source].request(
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
    monkeypatch.setattr("mediator.cleanse_apply.run_image", fake_ocr)
    for s, port in [("anpr", 7101), ("theft", 7104), ("morth", 7105)]:
        set_access(root, s, f"http://127.0.0.1:{port}", source_key(roots[s], s))
    api = TestClient(create_app(root, autorun=False))
    api.headers[HEADER] = derive_token(SECRET)
    return api, clients, keys, theft, morth


def proposal(scan: dict[str, Any], source: str) -> dict[str, Any]:
    return next(
        p
        for p in scan["proposals"]
        if p["source"] == source and p["field"] == "plate" and str(p["raw"]).upper() == NOISY
    )


def apply_one(api: TestClient, scan: dict[str, Any], p: dict[str, Any]) -> dict[str, Any]:
    review = api.post(
        "/cleanse/review",
        json={"scan": scan, "source": p["source"], "relation": p["relation"], "key": p["key"]},
    ).json()
    assert len(review["items"]) == 1, review
    result = api.post(
        "/cleanse/apply", json={"items": review["items"], "reason": "SETU-0064 rehearsal"}
    ).json()
    outcome = result["outcomes"][0]
    assert outcome["status"] == "applied", outcome
    return outcome


def test_scan_covers_five_sources_and_proposes_native_spellings(five):
    api, *_ = five
    scan = api.post("/cleanse/scan", json={"scope": "all"}).json()
    assert {s["source_id"] for s in scan["sources"]} == {
        "anpr",
        "rto",
        "insurance",
        "theft",
        "morth",
    }
    theft_p, morth_p = proposal(scan, "theft"), proposal(scan, "morth")
    assert theft_p["status"] == morth_p["status"] == "proposed"
    # Corrections keep each registry's own spelling: theft is compact lowercase.
    assert theft_p["suggested"] == PLATE.lower() and theft_p["raw"] == NOISY.lower()
    assert morth_p["suggested"] == PLATE and morth_p["attribute"] == "vehicle_id"
    # One ANPR read scope stays on its own three sources.
    read = api.post("/cleanse/scan", json={"scope": "read", "read_id": 900070}).json()
    assert {s["source_id"] for s in read["sources"]} == {"anpr", "rto", "insurance"}


def test_theft_and_morth_apply_undo_and_later_direct_edit_conflicts(five):
    api, clients, _keys, theft_source, morth_source = five
    scan = api.post("/cleanse/scan", json={"scope": "all"}).json()
    case_path = morth_source.database / "enforcement_case" / "MORTH-2026-000770.json"
    original_case = json.loads(case_path.read_text())
    original_theft = clients["theft"].get("/record-state/theft_report/FIR%2F0064%2F70").json()
    for source in ("theft", "morth"):
        outcome = apply_one(api, scan, proposal(scan, source))
        entry = api.get(f"/registry/{source}/audit-entry/{outcome['audit_ref']}").json()
        assert "proposals" in entry["evidence"] and entry["rule_version"] == "plate-R2"
        undone = api.post(
            f"/registry/{source}/audit/{outcome['audit_ref']}/undo", json={"reason": "inverse"}
        )
        assert undone.status_code == 200, undone.text
    assert json.loads(case_path.read_text()) == original_case
    assert clients["theft"].get("/record-state/theft_report/FIR%2F0064%2F70").json() == (
        original_theft
    )
    # Apply again, then a direct same-size value edit on the owning host blocks Undo.
    scan = api.post("/cleanse/scan", json={"scope": "all"}).json()
    morth_out = apply_one(api, scan, proposal(scan, "morth"))
    theft_out = apply_one(api, scan, proposal(scan, "theft"))
    assert json.loads(case_path.read_text())["vehicle_id"] == PLATE
    edited = dict(json.loads(case_path.read_text()), vehicle_id="ZZ9UND0071")
    case_path.write_text(json.dumps(edited))
    with connect(theft_source.database) as conn:
        conn.execute("UPDATE theft_report SET veh_reg_num='zz9und0071' WHERE fir_no='FIR/0064/70'")
    for source, outcome in (("morth", morth_out), ("theft", theft_out)):
        r = api.post(
            f"/registry/{source}/audit/{outcome['audit_ref']}/undo", json={"reason": "refuse"}
        )
        assert r.status_code == 409 and "Undo conflict" in r.text
    assert json.loads(case_path.read_text())["vehicle_id"] == "ZZ9UND0071"
    # Fresh matching reads the direct edits at once: no restart, reseed or reindex.
    result = api.post("/match/records", json={"plate": "ZZ9UND0071"}).json()
    rows = [
        row
        for evidence in result["record_pool"]
        for row in [evidence["plate"]["record"], *evidence["support"]]
    ]
    assert any(
        r["source_id"] == "morth" and r["values"]["vehicle_id"] == "ZZ9UND0071" for r in rows
    )
    assert any(
        r["source_id"] == "theft" and r["values"]["veh_reg_num"] == "zz9und0071" for r in rows
    )


def test_stopped_wrapper_apply_is_unknown_never_success(five):
    api, clients, *_ = five
    scan = api.post("/cleanse/scan", json={"scope": "all"}).json()
    p = proposal(scan, "theft")
    review = api.post(
        "/cleanse/review",
        json={"scan": scan, "source": "theft", "relation": p["relation"], "key": p["key"]},
    ).json()
    original = api.app.state.registry_proxy

    def stopped(method, path, body=None, source="anpr"):
        if source == "theft" and method == "PATCH":
            from fastapi import HTTPException

            raise HTTPException(502, "Write outcome unknown: reload the record before acting")
        return original(method, path, body, source)

    api.app.state.registry_proxy = stopped
    result = api.post("/cleanse/apply", json={"items": review["items"], "reason": "outage"})
    assert result.json()["outcomes"][0]["status"] == "unknown"
    assert (
        clients["theft"]
        .get("/record-state/theft_report/FIR%2F0064%2F70")
        .json()["record"]["values"]["veh_reg_num"]
        == NOISY.lower()
    )
