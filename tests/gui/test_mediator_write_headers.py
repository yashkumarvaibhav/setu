"""Authenticated count maintenance must carry the same token as other GUI writes."""
from typing import Any

import httpx
import pytest

from common.apitoken import HEADER
from gui import app as gui_app


def test_count_refresh_sends_operator_token(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": "fresh"})
    real_client = httpx.Client
    def client(**kwargs: Any) -> httpx.Client:
        return real_client(transport=httpx.MockTransport(handle), **kwargs)
    monkeypatch.setattr(gui_app.httpx, "Client", client)
    monkeypatch.setattr(gui_app, "_write_headers", lambda: {HEADER: "test-token"})
    gui_app.http_matview_refresh("demo-rebuild", base_url="http://mediator")
    assert seen[0].headers[HEADER] == "test-token"
