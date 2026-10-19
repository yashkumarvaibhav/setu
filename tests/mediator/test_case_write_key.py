"""SETU-0064: `POST /case` carries main's attached MoRTH write key, never a DB credential."""

from __future__ import annotations

import shutil
from pathlib import Path

import httpx

from common.result import Answered, NoResponse
from common.source_access import KEY_HEADER, set_access
from mediator.catalog import SourceCatalog

APP = Path(__file__).resolve().parents[2]
KEY = "k" * 43


def catalog(tmp_path: Path, seen: list[str | None]) -> SourceCatalog:
    (tmp_path / "config").mkdir()
    shutil.copy(APP / "config" / "services.toml", tmp_path / "config" / "services.toml")

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get(KEY_HEADER))
        if request.headers.get(KEY_HEADER) != KEY:
            return httpx.Response(401, json={"error": {"code": "UNAUTHORIZED"}})
        return httpx.Response(201, json={"case_ref": "MORTH/2026/000001"})

    client = httpx.Client(transport=httpx.MockTransport(answer))
    return SourceCatalog.from_app(tmp_path, client=client)


def test_unattached_key_files_nothing_and_attached_key_is_sent(tmp_path: Path) -> None:
    seen: list[str | None] = []
    held = catalog(tmp_path, seen)
    assert isinstance(held.post_json("morth", "/case", {}), NoResponse)
    set_access(tmp_path, "morth", held.registration("morth").base_url, KEY)
    assert isinstance(held.post_json("morth", "/case", {}), Answered)
    assert seen == [None, KEY]
    # A key attached for another endpoint is never sent.
    set_access(tmp_path, "morth", "http://10.0.0.9:7105", KEY)
    assert isinstance(held.post_json("morth", "/case", {}), NoResponse)
