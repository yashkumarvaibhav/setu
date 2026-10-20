"""First-slice GUI → signed mediator → authenticated owning SQLite wrapper."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from test_live import matched_anpr

from common.apitoken import HEADER, derive_token
from common.records import make_snapshot
from common.source_access import source_key
from common.vocabulary import WireFormat
from gui.app import create_app as gui_app
from gui.auth import COOKIE_NAME, OperatorAuth, hash_password
from gui.part_b import RegistryError
from mediator.app import create_app as mediator_app
from mediator.catalog import SourceCatalog, load_registrations
from sources.anpr.store import connect
from wrappers.anpr import AnprSource
from wrappers.framework import create_app

ROOT = Path(__file__).resolve().parents[2]
TARGET = "ZZ0AAA0001"


def csrf(client: TestClient, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200, response.text
    return re.search(r'name="csrf" value="([^"]+)"', response.text)[1]


@pytest.fixture
def chain(tmp_path: Path, anpr: AnprSource, monkeypatch: pytest.MonkeyPatch) -> Any:
    root = tmp_path / "main"
    (root / "config").mkdir(parents=True)
    for name in ("services.toml", "record-matcher.toml"):
        shutil.copy(ROOT / "config" / name, root / "config" / name)
    secret = "synthetic-operator-test-secret-only-123456789"
    (root / ".env").write_text("GUI_OPERATOR_SECRET=" + secret + "\n")
    (root / ".env").chmod(0o600)
    gate = OperatorAuth("test-operator", hash_password("synthetic-test-password"), secret, True)
    wrapper = TestClient(create_app(anpr, WireFormat.JSON))
    state = {"rto_down": False, "drop_write_reply": False, "writes": 0, "audit_down": False}

    def dispatch(req: httpx.Request) -> httpx.Response:
        is_anpr = req.url.port == 7101
        if req.url.port not in (7101, 7103):
            source = {7102: "insurance", 7104: "theft", 7105: "morth"}[req.url.port]
            return httpx.Response(200, json=make_snapshot(source, []).model_dump(mode="json"))
        if not is_anpr:
            if state["rto_down"]:
                raise httpx.ConnectError("RTO unavailable")
            return httpx.Response(
                200,
                json=make_snapshot(
                    "rto",
                    [
                        (
                            "registration",
                            {"registration_mark": TARGET},
                            {"registration_mark": TARGET},
                        )
                    ],
                ).model_dump(mode="json"),
            )
        if req.url.path == "/audit" and state["audit_down"]:
            raise httpx.ConnectError("audit unavailable")
        response = wrapper.request(
            req.method,
            req.url.path + ("?" + req.url.query.decode() if req.url.query else ""),
            content=req.content,
            headers=dict(req.headers),
        )
        if req.method == "PATCH":
            state["writes"] += 1
            if state["drop_write_reply"]:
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
                load_registrations(app_root), client=transport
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
    return SimpleNamespace(
        gui=gui,
        mediator=mediator,
        source=anpr,
        root=root,
        key=source_key(anpr._app_root, "anpr"),
        rpc=rpc,
        state=state,
        token=derive_token(secret),
    )


def enroll(chain: Any, key: str | None = None) -> Any:
    return chain.gui.post(
        "/sources",
        data={
            "csrf": csrf(chain.gui, "/sources"),
            "source": "anpr",
            "address": "10.20.30.1",
            "write_key": chain.key if key is None else key,
        },
    )


def save_form(chain: Any) -> dict:
    page = chain.gui.get("/data/1")
    assert page.status_code == 200, page.text
    return {
        "csrf": re.search(r'name="csrf" value="([^"]+)"', page.text)[1],
        "expected_hash": re.search(r'name="expected_hash" value="([^"]+)"', page.text)[1],
        "plate_text": "DISTANTVALUE",
        "reason": "synthetic freshness test",
        "confirmed": "yes",
    }


def test_session_signature_and_csrf_are_required(chain: Any) -> None:
    for path in ("/registry/attach", "/registry/anpr/records/plate_reads/1"):
        response = chain.mediator.request(
            "POST" if path.endswith("attach") else "PATCH",
            path,
            json={}
            if path.endswith("attach")
            else {"expected_hash": "0" * 64, "plate_text": "x", "reason": "synthetic"},
        )
        assert response.status_code == 401
    assert chain.gui.post("/sources", data={"write_key": chain.key}).status_code == 403
    assert chain.gui.post("/data/1", data={}).status_code == 403
    chain.gui.cookies.clear()
    assert chain.gui.post("/sources", data={}, follow_redirects=False).status_code == 303


def test_attach_clears_password_and_never_returns_or_logs_key(
    chain: Any, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    page = enroll(chain)
    assert page.status_code == 200 and "Write access configured" in page.text
    assert chain.key not in page.text + caplog.text
    assert 'type="password"' in page.text and 'name="write_key"' in page.text
    assert 'value="' + chain.key + '"' not in page.text
    assert chain.key not in chain.rpc("GET", "/registry/sources", None).__repr__()
    assert enroll(chain, "bad").status_code == 200
    assert "Write key rejected: read-only" in chain.gui.get("/sources?notice=rejected").text
    assert "Save plate_text" not in chain.gui.get("/data/1").text
    # Invalid body must not echo the whole submitted JSON and its key.
    response = chain.mediator.post(
        "/registry/attach",
        json={"source": [], "write_key": chain.key},
        headers={HEADER: chain.token},
    )
    assert response.status_code == 400 and chain.key not in response.text


def test_readonly_attach_and_wrong_source_key_cannot_edit(chain: Any) -> None:
    enroll(chain, "")
    assert "Read-only: no write key" in chain.gui.get("/data/1").text
    response = chain.mediator.patch(
        "/registry/anpr/records/plate_reads/1",
        headers={HEADER: chain.token},
        json={"expected_hash": "0" * 64, "plate_text": "x", "reason": "test"},
    )
    assert response.status_code == 403
    response = chain.mediator.post(
        "/registry/attach",
        headers={HEADER: chain.token},
        json={"source": "rto", "address": "10.20.30.1", "write_key": chain.key},
    )
    assert response.status_code == 400
    assert chain.key not in response.text


def test_edit_and_direct_sqlite_update_change_the_next_search(chain: Any) -> None:
    enroll(chain)
    # One OCR confusion. (Four, as in ZZOAAAOOO1, fall below the SETU-0068 combination's
    # 0.8; that known gap is measured by the benchmark's OCR arm, not hidden here.)
    first = chain.rpc("POST", "/match/vehicles", {"plate": "ZZ0AAA000I"})
    assert matched_anpr(first)[0]["plate"]["raw"] == TARGET
    response = chain.gui.post("/data/1", data=save_form(chain))
    assert response.status_code == 200 and "current record and audit reloaded" in response.text
    second = chain.rpc("POST", "/match/vehicles", {"plate": "ZZ0AAA000I"})
    assert not matched_anpr(second)
    with connect(chain.source.database) as external:
        external.execute("UPDATE plate_reads SET plate_text=? WHERE read_id=1", (TARGET,))
    third = chain.rpc("POST", "/match/vehicles", {"plate": TARGET})
    assert matched_anpr(third)[0]["plate"]["raw"] == TARGET
    assert third["complete"]


def test_stale_gui_form_and_rto_failure_are_honest(chain: Any) -> None:
    enroll(chain)
    form = save_form(chain)
    with connect(chain.source.database) as external:
        external.execute("UPDATE plate_reads SET plate_text='EXTERNAL' WHERE read_id=1")
    response = chain.gui.post("/data/1", data=form)
    assert response.status_code == 409 and "Record changed; reload before saving" in response.text
    assert "Save plate_text" not in response.text
    chain.state["rto_down"] = True
    response = chain.gui.post("/match", data={"csrf": csrf(chain.gui, "/match"), "plate": TARGET})
    assert "Results incomplete" in response.text and "no response" in response.text
    assert "No matching vehicles" not in response.text


def test_lost_reply_commits_once_and_blocks_resubmit_until_record_and_audit_read(
    chain: Any,
) -> None:
    enroll(chain)
    form = save_form(chain)
    chain.state["drop_write_reply"] = True
    response = chain.gui.post("/data/1", data=form)
    assert response.status_code == 502 and "Write outcome unknown" in response.text
    assert "DISTANTVALUE" in response.text and "Save plate_text" not in response.text
    assert chain.gui.post("/data/1", data=form).status_code == 409
    assert chain.state["writes"] == 1
    chain.state["audit_down"] = True
    assert chain.gui.get("/data/1").status_code == 502
    assert chain.gui.post("/data/1", data=form).status_code == 409
    chain.state["audit_down"] = False
    page = chain.gui.get("/data/1")
    assert (
        page.status_code == 200 and "DISTANTVALUE" in page.text and "Save plate_text" in page.text
    )
    assert chain.state["writes"] == 1
    # No retry occurred; ordinary audit reflects the actual committed edit.
    assert (
        chain.rpc("GET", "/registry/anpr/audit/1", None)["entries"][0]["after"]["plate_text"]
        == "DISTANTVALUE"
    )


def test_image_preview_is_readonly_but_operator_proxy_is_authenticated(chain: Any) -> None:
    import base64
    import hashlib

    from sources.anpr.images import attach_image

    with connect(chain.source.database) as conn:
        attach_image(conn, chain.source.database, 1, TARGET, level="clean")
    # No write-key enrollment is needed to view existing source evidence.
    page = chain.gui.get("/match?read_id=1")
    assert page.status_code == 200
    assert "Use ANPR image" in page.text and "Recorded text" in page.text
    assert TARGET in page.text and "/anpr-images/1/ap1_" in page.text
    info = chain.rpc("GET", "/registry/anpr/images/1", None)
    path = "/registry/anpr/images/1/" + info["image_ref"]
    assert chain.mediator.get(path).status_code == 401
    blob = chain.rpc("GET", path, None)
    data = base64.b64decode(blob["content_base64"])
    assert hashlib.sha256(data).hexdigest() == info["sha256"]
    # The browser receives the PNG only via its operator session.
    response = chain.gui.get(info["proxy_url"])
    assert response.status_code == 200 and response.content == data
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "no-store"
    chain.gui.cookies.clear()
    assert chain.gui.get(info["proxy_url"], follow_redirects=False).status_code == 303


def test_image_preview_missing_and_deleted_reads_fail_explicitly(chain: Any) -> None:
    assert "Image unavailable" in chain.gui.get("/match?read_id=1").text
    assert chain.mediator.get("/registry/anpr/images/1").status_code == 401
    missing = chain.gui.get("/match?read_id=987654")
    assert missing.status_code == 404 and "not found" in missing.text
    assert chain.gui.get("/match?read_id=-1").status_code == 422


def test_wrapper_image_routes_reject_foreign_refs_traversal_and_invalid_ids(chain: Any) -> None:
    from sources.anpr.images import attach_image, image_info

    with connect(chain.source.database) as conn:
        attach_image(conn, chain.source.database, 1, TARGET, level="clean")
    info = image_info(chain.source.database, 1)
    wrapper = TestClient(create_app(chain.source, WireFormat.JSON))
    assert wrapper.get(info.wrapper_reference).status_code == 200
    assert wrapper.get("/images/" + info.image_ref + "?read_id=987").status_code == 404
    assert wrapper.get("/images/ap1_" + "f" * 40 + "?read_id=1").status_code == 404
    assert wrapper.get("/images/%2e%2e%2f.env?read_id=1").status_code == 404
    assert wrapper.get("/images/" + info.image_ref + "?read_id=-1").status_code == 422
    assert wrapper.get("/images/" + info.image_ref + "?read_id=" + "9" * 50).status_code == 422
    with connect(chain.source.database) as conn:
        conn.execute("UPDATE plate_reads SET image_ref='foreign' WHERE read_id=1")
    assert wrapper.get(info.wrapper_reference).status_code == 404
    assert "Image unavailable" in chain.gui.get("/match?read_id=1").text
