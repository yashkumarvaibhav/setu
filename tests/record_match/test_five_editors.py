"""SETU-0064: theft and MoRTH through the signed GUI → mediator → owning wrapper chain."""

from __future__ import annotations

import html
import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from test_morth_crud import CASE, morth  # noqa: F401
from test_theft_crud import theft  # noqa: F401

from common.apitoken import HEADER, derive_token
from common.editing import AUDIT_GAP
from common.records import make_snapshot
from common.source_access import source_key
from common.vocabulary import WireFormat
from gui.app import create_app as gui_app
from gui.auth import COOKIE_NAME, OperatorAuth, hash_password
from gui.part_b import RegistryError
from mediator.app import create_app as mediator_app
from mediator.catalog import SourceCatalog, load_registrations
from sources.theft.store import connect
from wrappers.framework import create_app
from wrappers.morth import build_app

ROOT = Path(__file__).resolve().parents[2]
PORTS = {7104: "theft", 7105: "morth"}


def hidden(page: str) -> dict[str, str]:
    return {
        name: html.unescape(value)
        for name, value in re.findall(r'type="hidden" name="([^"]+)" value="([^"]*)"', page)
    }


@pytest.fixture
def chain(tmp_path: Path, theft, morth, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    root = tmp_path / "main"
    (root / "config").mkdir(parents=True)
    for name in ("services.toml", "record-matcher.toml"):
        shutil.copy(ROOT / "config" / name, root / "config" / name)
    secret = "synthetic-operator-test-secret-only-123456789"
    (root / ".env").write_text("GUI_OPERATOR_SECRET=" + secret + "\n")
    (root / ".env").chmod(0o600)
    gate = OperatorAuth("test-operator", hash_password("synthetic-test-password"), secret, True)
    wrappers = {
        "theft": TestClient(create_app(theft, WireFormat.CSV)),
        "morth": TestClient(build_app(morth._app_root, morth._settings)),
    }
    state: dict[str, Any] = {"down": set(), "writes": 0}

    def dispatch(req: httpx.Request) -> httpx.Response:
        source = PORTS.get(req.url.port or 0)
        if source is None:
            other = {7101: "anpr", 7102: "insurance", 7103: "rto"}[req.url.port or 0]
            return httpx.Response(200, json=make_snapshot(other, []).model_dump(mode="json"))
        if source in state["down"]:
            raise httpx.ConnectError(f"{source} wrapper stopped")
        if req.method in {"POST", "PATCH", "DELETE"}:
            state["writes"] += 1
        response = wrappers[source].request(
            req.method,
            req.url.path + ("?" + req.url.query.decode() if req.url.query else ""),
            content=req.content,
            headers=dict(req.headers),
        )
        if req.method in {"POST", "PATCH", "DELETE"} and state.get("drop_write_reply"):
            raise httpx.ReadTimeout("response lost after commit")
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
            lambda cls, app_root, client=None: SourceCatalog(
                load_registrations(app_root), client=transport, app_root=app_root
            )
        ),
    )
    mediator = TestClient(mediator_app(root, autorun=False))

    def rpc(method: str, path: str, body: dict | None) -> dict:
        response = mediator.request(method, path, json=body, headers={HEADER: derive_token(secret)})
        if response.status_code != 200:
            detail = response.json().get("detail", "Request failed")
            raise RegistryError(
                detail if isinstance(detail, str) else "Invalid request", response.status_code
            )
        return response.json()

    gui = TestClient(
        gui_app(
            operator_auth=gate, mediator_url="http://mediator", app_root=root, part_b_exchange=rpc
        )
    )
    gui.cookies.set(COOKIE_NAME, gate.issue(gate.username))
    keys = {
        "theft": source_key(theft._app_root, "theft"),
        "morth": source_key(morth._app_root, "morth"),
    }
    return SimpleNamespace(gui=gui, rpc=rpc, state=state, keys=keys, theft=theft, morth=morth)


def enroll(chain: Any, source: str, key: str | None = None) -> str:
    page = chain.gui.get("/sources")
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text)[1]
    r = chain.gui.post(
        "/sources",
        data={
            "csrf": csrf,
            "source": source,
            "address": "10.20.30.4",
            "write_key": chain.keys[source] if key is None else key,
        },
    )
    assert r.status_code == 200, r.text
    return r.text


def review_and_save(chain: Any, form: dict[str, str]) -> Any:
    review = chain.gui.post("/data/review", data=form)
    assert review.status_code == 200, review.text
    save = hidden(review.text)
    save["confirmed"] = "yes"
    return chain.gui.post("/data/save", data=save)


def test_wrong_or_missing_key_is_read_only_for_both_sources(chain):
    for source in ("theft", "morth"):
        enroll(chain, source, "x" * 43)
        assert "Write key rejected: read-only" in chain.gui.get("/sources?notice=rejected").text
        page = chain.gui.get(f"/data?source={source}")
        assert "Read-only: no write key" in page.text and "Insert record" not in page.text
        r = chain.rpc
        with pytest.raises(RegistryError) as refused:
            r(
                "POST",
                f"/registry/{source}/records",
                {"relation": "x", "values": {}, "expected_hash": None, "reason": "r"},
            )
        assert refused.value.status == 403
        assert "Write access configured" in enroll(chain, source)
        assert chain.keys[source] not in chain.gui.get("/sources").text


def test_theft_insert_edit_delete_through_the_console_keeps_noisy_lowercase(chain):
    enroll(chain, "theft")
    page = chain.gui.get("/data?source=theft&relation=theft_report")
    assert "FIR/0064/1" in page.text and "Insert record" in page.text
    form = hidden(chain.gui.get("/data?source=theft&relation=theft_report&new=true").text)
    assert 'value="' in page.text
    form.update(
        action="insert",
        reason="synthetic theft insert",
        v__fir_no="FIR/0064/9",
        v__veh_reg_num="zz 0a ba 0069",
        v__reported_on="2026/10/19",
        v__police_station="Synthetic PS",
        v__district="Synthetic",
        v__recovery_status="NOT_RECOVERED",
    )
    result = review_and_save(chain, form)
    assert result.status_code == 200 and "Saved; current record" in result.text
    edit = hidden(result.text)
    edit.update(
        action="update",
        reason="synthetic recovery",
        v__fir_no="FIR/0064/9",
        v__veh_reg_num="zz 0a ba 0069",
        v__reported_on="2026/10/19",
        v__police_station="Synthetic PS",
        v__district="Synthetic",
        v__recovery_status="RECOVERED",
    )
    result = review_and_save(chain, edit)
    assert result.status_code == 200, result.text
    state = chain.rpc("GET", "/registry/theft/state/theft_report/FIR%2F0064%2F9", None)
    assert state["record"]["values"]["veh_reg_num"] == "zz 0a ba 0069"
    assert state["record"]["values"]["recovery_status"] == "RECOVERED"
    deletion = hidden(result.text)
    deletion.update(action="delete", reason="synthetic removal")
    result = review_and_save(chain, deletion)
    assert result.status_code == 200 and "Record absent" in result.text


def test_morth_nested_form_saves_nested_document(chain):
    enroll(chain, "morth")
    key = "MORTH%2F2026%2F000640"
    page = chain.gui.get(f"/data?source=morth&relation=enforcement_case&key={key}")
    assert page.status_code == 200, page.text
    assert "<legend>reported_by</legend>" in page.text
    assert 'name="v__evidence_bundle"' in page.text and "<textarea" in page.text
    form = hidden(page.text)
    form.update(
        action="update",
        reason="synthetic nested edit",
        v__case_ref=CASE["case_ref"],
        v__vehicle_id="zz0aba0064 ",
        v__opened_on="19/10/2026",
        v__category="UNINSURED",
        v__severity="HIGH",
        v__status="UNDER_REVIEW",
        v__reported_by_first_name="Edited",
        v__reported_by_last_name="Officer",
        v__evidence_bundle=json.dumps(CASE["evidence_bundle"]),
    )
    result = review_and_save(chain, form)
    assert result.status_code == 200, result.text
    path = chain.morth.database / "enforcement_case" / "MORTH-2026-000640.json"
    stored = json.loads(path.read_text())
    assert stored["reported_by"] == {"first_name": "Edited", "last_name": "Officer"}
    assert stored["vehicle_id"] == "zz0aba0064 " and stored["severity"] == "HIGH"
    assert stored["evidence_bundle"] == CASE["evidence_bundle"]


def test_stopped_wrapper_is_unavailable_never_success(chain):
    enroll(chain, "theft")
    page = chain.gui.get("/data?source=theft&relation=theft_report&key=FIR%2F0064%2F1")
    form = hidden(page.text)
    form.update(
        action="update",
        reason="synthetic outage",
        v__fir_no="FIR/0064/1",
        v__veh_reg_num="zz0aba0064",
        v__reported_on="2026/10/19",
        v__police_station="Synthetic PS",
        v__district="Synthetic",
        v__recovery_status="RECOVERED",
    )
    review = chain.gui.post("/data/review", data=form)
    save = hidden(review.text)
    save["confirmed"] = "yes"
    chain.state["down"].add("theft")
    result = chain.gui.post("/data/save", data=save)
    assert result.status_code == 502 and "theft no response" in result.text
    assert "Saved" not in result.text and chain.state["writes"] == 0
    chain.state["down"].discard("theft")
    chain.state["drop_write_reply"] = True
    result = chain.gui.post("/data/save", data=save)
    assert result.status_code == 502 and "Write outcome unknown" in result.text
    assert "Saved" not in result.text and chain.state["writes"] == 1
    # No automatic or duplicate resend until the current row and audit are read.
    assert chain.gui.post("/data/save", data=save).status_code == 409
    chain.state["drop_write_reply"] = False
    chain.state["down"].add("theft")
    listing = chain.gui.get("/data?source=theft&relation=theft_report")
    assert "theft no response" in listing.text
    audit = chain.gui.get("/audit?source=theft")
    assert audit.status_code == 502 and "History not loaded" in audit.text


def test_morth_audit_gap_is_reported_through_the_console(chain, monkeypatch):
    from wrappers import morth_edit

    enroll(chain, "morth")
    page = chain.gui.get("/data?source=morth&relation=challan&key=CH-0064")
    form = hidden(page.text)
    form.update(
        action="update",
        reason="synthetic gap",
        v__challan_no="CH-0064",
        v__vehicle_id="ZZ0ABA0064",
        v__issued_on="18/10/2026",
        v__section="196",
        v__amount_inr="2000",
        v__paid="true",
    )
    review = chain.gui.post("/data/review", data=form)
    save = hidden(review.text)
    save["confirmed"] = "yes"

    def broken(*_args: Any, **_kwargs: Any) -> int:
        raise OSError("synthetic")

    monkeypatch.setattr(morth_edit.MorthEditor, "_append", broken)
    result = chain.gui.post("/data/save", data=save)
    assert result.status_code == 502 and AUDIT_GAP in result.text
    assert chain.gui.post("/data/save", data=save).status_code == 409


def test_audit_view_undo_and_later_direct_edit_conflict(chain):
    enroll(chain, "theft")
    state = chain.rpc("GET", "/registry/theft/state/theft_report/FIR%2F0064%2F1", None)
    result = chain.rpc(
        "PATCH",
        "/registry/theft/native/theft_report/FIR%2F0064%2F1",
        {
            "expected_hash": state["record"]["content_hash"],
            "expected_children_hash": state["children_hash"],
            "values": {"district": "Applied"},
            "reason": "synthetic",
        },
    )
    ref = result["audit_ref"]
    page = chain.gui.get(f"/audit?source=theft&ref={ref}")
    assert page.status_code == 200 and "Undo change" in page.text
    for source in ("anpr", "rto", "insurance", "theft", "morth"):
        assert f"/audit?source={source}" in page.text
    with connect(chain.theft.database) as conn:
        conn.execute("UPDATE theft_report SET district='direct' WHERE fir_no='FIR/0064/1'")
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text)[1]
    r = chain.gui.post(
        f"/audit/theft/{ref}/undo", data={"csrf": csrf, "reason": "undo", "confirmed": "yes"}
    )
    assert r.status_code == 409 and "Undo conflict: record changed" in r.text
    with connect(chain.theft.database) as conn:
        conn.execute("UPDATE theft_report SET district='Applied' WHERE fir_no='FIR/0064/1'")
    chain.gui.get(f"/audit?source=theft&ref={ref}")
    r = chain.gui.post(
        f"/audit/theft/{ref}/undo",
        data={"csrf": csrf, "reason": "undo", "confirmed": "yes"},
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    state = chain.rpc("GET", "/registry/theft/state/theft_report/FIR%2F0064%2F1", None)
    assert state["record"]["values"]["district"] == "Synthetic"


def test_write_token_command_covers_all_five(monkeypatch, capsys, tmp_path):
    from common.source_access import ensure_source_key
    from manage import container

    monkeypatch.setattr(container, "ROOT", tmp_path)
    for source in ("anpr", "rto", "insurance", "theft", "morth"):
        key = ensure_source_key(tmp_path, source)
        assert container.main(["write-token", source]) == 0
        assert capsys.readouterr().out.strip() == key
    assert container.main(["write-token", "mediator"]) == 1


def test_morth_console_insert_builds_a_nested_case_document(chain):
    enroll(chain, "morth")
    page = chain.gui.get("/data?source=morth&relation=enforcement_case&new=true")
    assert page.status_code == 200, page.text
    assert 'value="UNINSURED"' in page.text and "<legend>reported_by</legend>" in page.text
    form = hidden(page.text)
    form.update(
        action="insert",
        reason="synthetic console insert",
        v__case_ref="MORTH/2026/900065",
        v__vehicle_id="zz 0a ba 0065",
        v__opened_on="19/10/2026",
        v__category="STOLEN",
        v__severity="LOW",
        v__status="OPEN",
        v__reported_by_first_name="Console",
        v__reported_by_last_name="",
        v__evidence_bundle='{"sighting_window": "2026-10-01/2026-10-07"}',
    )
    result = review_and_save(chain, form)
    assert result.status_code == 200, result.text
    path = chain.morth.database / "enforcement_case" / "MORTH-2026-900065.json"
    stored = json.loads(path.read_text())
    assert stored["reported_by"] == {"first_name": "Console", "last_name": ""}
    assert stored["evidence_bundle"] == {"sighting_window": "2026-10-01/2026-10-07"}
    assert stored["vehicle_id"] == "zz 0a ba 0065"
