"""Shared SETU-0069 fixtures: real mediator (+ GUI) over a mock wrapper transport."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from cleanse_corpus import part_b, snapshot
from fastapi.testclient import TestClient

from common.apitoken import HEADER, derive_token
from common.records import make_snapshot
from gui.app import create_app as gui_app
from gui.auth import COOKIE_NAME, OperatorAuth, hash_password
from gui.part_b import RegistryError
from mediator.app import create_app as mediator_app
from mediator.catalog import SourceCatalog, load_registrations

ROOT = Path(__file__).resolve().parents[2]
SECRET = "synthetic-operator-test-secret-only-123456789"


def native_rows() -> dict[str, dict[str, list[dict[str, Any]]]]:
    data = part_b().datasets
    return copy.deepcopy(
        {
            "anpr": {r: data["anpr"][r] for r in ("plate_reads", "observed_vehicle", "cameras")},
            "rto": {"registration": data["rto"]["registration"]},
        }
    )


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    root = tmp_path / "main"
    (root / "config" / "cleanse").mkdir(parents=True)
    for name in ("services.toml", "record-matcher.toml", "cleanse/dictionaries.json"):
        shutil.copy(ROOT / "config" / name, root / "config" / name)
    (root / ".env").write_text("GUI_OPERATOR_SECRET=" + SECRET + "\n")
    (root / ".env").chmod(0o600)
    state: dict[str, Any] = {"rows": native_rows(), "down": set(), "methods": []}

    def dispatch(req: httpx.Request) -> httpx.Response:
        state["methods"].append((req.method, req.url.port, req.url.path))
        source = {7101: "anpr", 7103: "rto"}.get(req.url.port or 0)
        if source is None:
            return httpx.Response(200, json=make_snapshot("theft", []).model_dump(mode="json"))
        if source in state["down"]:
            raise httpx.ConnectError(f"{source} unavailable")
        return httpx.Response(
            200, json=snapshot(source, state["rows"][source]).model_dump(mode="json")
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

    def client() -> TestClient:
        return TestClient(mediator_app(root, autorun=False))

    held = SimpleNamespace(root=root, state=state, client=client(), restart=client)

    def call(method: str, path: str, body: dict | None = None, *, status: int = 200) -> Any:
        response = held.client.request(
            method, path, json=body, headers={HEADER: derive_token(SECRET)}
        )
        assert response.status_code == status, response.text
        return response.json()

    held.call = call
    return held


@pytest.fixture
def gui(api: Any) -> Any:
    gate = OperatorAuth("test-operator", hash_password("synthetic-test-password"), SECRET, True)

    def rpc(method: str, path: str, body: dict | None) -> dict:
        response = api.client.request(
            method, path, json=body, headers={HEADER: derive_token(SECRET)}
        )
        if response.status_code != 200:
            detail = response.json().get("detail", "Request failed")
            raise RegistryError(
                detail if isinstance(detail, str) else "Invalid request", response.status_code
            )
        return response.json()

    client = TestClient(
        gui_app(
            operator_auth=gate,
            mediator_url="http://mediator",
            app_root=api.root,
            part_b_exchange=rpc,
        )
    )
    client.cookies.set(COOKIE_NAME, gate.issue(gate.username))
    api.gui = client
    return api
