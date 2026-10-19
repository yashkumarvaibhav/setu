"""Synthetic GUI → mediator union search and transient upload boundary."""

import base64
import io
from pathlib import Path

from PIL import Image
from test_live import rto_snapshot
from test_routes import chain, csrf  # noqa: F401

from common.records import QueryInput, make_snapshot
from ocr.variants import synthetic_scene
from record_match.rank import load_config, rank_vehicles

ROOT = Path(__file__).resolve().parents[2]


def test_union_keeps_each_input_and_fetches_current_snapshot_once():
    queries = (
        QueryInput(text="ZZ0AAA0001", origin="ocr", hypothesis_id="h1", region_id="r1"),
        QueryInput(text="ZZ0XXX9999", origin="ocr", hypothesis_id="h2", region_id="r2"),
    )
    candidates = rank_vehicles(
        "",
        rto_snapshot("ZZ0AAA0001", "ZZ0XXX9999"),
        make_snapshot("anpr", []),
        load_config(ROOT),
        inputs=queries,
    )
    assert {c.plate.comparison for c in candidates} == {"ZZ0AAA0001", "ZZ0XXX9999"}
    assert {m.input.hypothesis_id for c in candidates for m in c.query_matches} == {"h1", "h2"}


def test_authenticated_ocr_upload_and_separate_correction(chain):  # noqa: F811
    data = synthetic_scene("ZZ0AAA0001")
    token = csrf(chain.gui, "/match")
    assert chain.gui.post("/ocr", content=data).status_code == 403
    response = chain.gui.post("/ocr", content=data, headers={"X-CSRF-Token": token})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["hypotheses"] and result["regions"] and result["preview_base64"]
    preview = Image.open(io.BytesIO(base64.b64decode(result["preview_base64"])))
    assert not preview.getexif() and not preview.info.get("icc_profile")
    raw = result["hypotheses"][0]
    response = chain.gui.post(
        "/match/hypotheses",
        json={
            "csrf": token,
            "queries": [
                {
                    "text": raw["text"],
                    "origin": "ocr",
                    "hypothesis_id": raw["id"],
                    "region_id": raw["region_id"],
                    "hypothesis": raw,
                }
            ],
            "correction": "ZZ0AAA0001",
            "reason": "synthetic visual correction",
        },
    )
    assert response.status_code == 200, response.text
    doc = response.json()
    assert doc["inputs"][0]["origin"] == "correction"
    assert doc["inputs"][0]["actor"] == "test-operator"
    assert doc["raw_inputs"][0]["hypothesis"]["text"] == raw["text"]
    assert doc["candidates"][0]["plate"]["comparison"] == "ZZ0AAA0001"
    assert chain.state["writes"] == 0
    chain.gui.cookies.clear()
    assert chain.gui.post("/ocr", content=data, follow_redirects=False).status_code == 303


def test_upload_decode_size_crop_and_missing_source_states(chain):  # noqa: F811
    token = csrf(chain.gui, "/match")
    headers = {"X-CSRF-Token": token}
    assert chain.gui.post("/ocr", content=b"bad", headers=headers).status_code == 400
    assert (
        chain.gui.post("/ocr", content=b"x" * (10 * 1024 * 1024 + 1), headers=headers).status_code
        == 413
    )
    assert chain.gui.post("/ocr?crop=0,0,2,1", content=b"bad", headers=headers).status_code == 400
    assert chain.gui.post("/ocr?read_id=9999", headers=headers).status_code in (404, 502)
    page = chain.gui.get("/match").text
    for label in ("Upload photo", "Correct read", "Crop and re-run OCR", "Start new search"):
        assert label in page


def test_hypothesis_upload_no_identifiers_in_logs_and_outage_visible(chain, caplog):  # noqa: F811
    caplog.set_level("DEBUG")
    token = csrf(chain.gui, "/match")
    result = chain.gui.post(
        "/ocr", content=synthetic_scene("ZZ0AAA0001"), headers={"X-CSRF-Token": token}
    ).json()
    assert result["hypotheses"]
    assert "ZZ0AAA0001" not in caplog.text
    chain.state["rto_down"] = True
    doc = chain.gui.post(
        "/match/hypotheses",
        json={"csrf": token, "queries": [{"text": "ZZ0AAA0001", "origin": "ocr"}]},
    ).json()
    assert not doc["complete"] and doc["kind"] == "incomplete"
    assert doc["sources"][0]["state"] == "no-response"
    assert chain.state["writes"] == 0
    assert "ZZ0AAA0001" not in caplog.text


def test_stored_image_ocr_and_next_search_reads_direct_commit(chain):  # noqa: F811
    from sources.anpr.images import attach_image
    from sources.anpr.store import connect

    with connect(chain.source.database) as conn:
        attach_image(conn, chain.source.database, 1, "ZZ0AAA0001", level="clean")
    token = csrf(chain.gui, "/match")
    result = chain.gui.post("/ocr?read_id=1", headers={"X-CSRF-Token": token}).json()
    assert result["hypotheses"] and result["origin"]["read_id"] == 1
    assert result["origin"]["sha256"]
    body = {"csrf": token, "queries": [{"text": "ZZ0AAA0001", "origin": "ocr"}]}
    first = chain.gui.post("/match/hypotheses", json=body).json()
    assert first["candidates"][0]["anpr"]
    with connect(chain.source.database) as conn:
        conn.execute("UPDATE plate_reads SET plate_text='DISTANTVALUE' WHERE read_id=1")
    second = chain.gui.post("/match/hypotheses", json=body).json()
    assert not second["candidates"][0]["anpr"]
    assert (
        chain.gui.post("/ocr?read_id=1", headers={"X-CSRF-Token": token}).json()["origin"]
        == result["origin"]
    )
