"""Authenticated demo refresh and deterministic synthetic reset (`SETU-0056`)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from gui.app import DemoResetError, MediatorUnreachable, create_app

RefreshFn = Callable[[str], dict[str, Any]]
ResetFn = Callable[[], str]


def _client(*, refresh: RefreshFn, reset: ResetFn) -> TestClient:
    return TestClient(
        create_app(
            matview_refresh=refresh,
            demo_reset=reset,
            require_login=False,
        )
    )


def _unused_refresh(_mode: str) -> dict[str, Any]:
    raise AssertionError("count maintenance must not run")


def _unused_reset() -> str:
    raise AssertionError("source reset must not run")


def test_demo_is_a_distinct_primary_navigation_destination() -> None:
    html = _client(refresh=_unused_refresh, reset=_unused_reset).get("/demo").text
    assert 'href="/demo"' in html
    assert 'aria-label="Demo controls"' in html
    assert 'aria-current="page"' in html
    assert "Refresh dashboard counts" in html
    assert "Reset synthetic demo data" in html
    assert "page reload" in html.lower()


def test_refresh_runs_incremental_maintenance_only() -> None:
    calls: list[str] = []

    def refresh(mode: str) -> dict[str, Any]:
        calls.append(mode)
        return {"status": {"cycle": 8}}

    response = _client(refresh=refresh, reset=_unused_reset).post(
        "/demo/refresh", follow_redirects=False
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/dashboard?notice=counts-refreshed"
    assert calls == ["incremental"]


def test_reset_requires_server_checked_acknowledgement() -> None:
    response = _client(refresh=_unused_refresh, reset=_unused_reset).post("/demo/reset")
    assert response.status_code == 400
    assert "confirm that you understand" in response.text.lower()
    assert "Demo data was reset" not in response.text


def test_reset_reseeds_then_forces_a_full_count_rebuild() -> None:
    calls: list[str] = []

    def reset() -> str:
        calls.append("reset")
        return "loaded five isolated stores"

    def refresh(mode: str) -> dict[str, Any]:
        calls.append(mode)
        return {"status": {"cycle": 9}}

    response = _client(refresh=refresh, reset=reset).post(
        "/demo/reset",
        data={"acknowledge": "yes"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/dashboard?notice=demo-reset"
    assert calls == ["incremental", "reset", "rebuild"]


def test_reset_preflight_blocks_data_loss_when_mapping_review_is_incomplete() -> None:
    calls: list[str] = []

    def refresh(mode: str) -> dict[str, Any]:
        calls.append(mode)
        raise ValueError("Mapping review incomplete")

    response = _client(refresh=refresh, reset=_unused_reset).post(
        "/demo/reset", data={"acknowledge": "yes"}
    )
    assert response.status_code == 409
    assert calls == ["incremental"]
    assert "reset did not start" in response.text.lower()
    assert 'href="/review"' in response.text


def test_reset_copy_names_destroyed_and_preserved_state() -> None:
    html = _client(refresh=_unused_refresh, reset=_unused_reset).get("/demo").text
    assert "all five synthetic source stores" in html
    assert "filed MoRTH cases" in html
    assert "correspondence decisions" in html
    assert "review queue" in html
    assert 'name="acknowledge"' in html
    assert "I understand" in html
    assert (
        'data-confirm="Reset all five synthetic source stores and remove filed MoRTH cases?"'
        in html
    )


@pytest.mark.parametrize("action", ("refresh", "reset"))
def test_action_failure_is_visible_and_never_redirects_to_success(action: str) -> None:
    def refresh(_mode: str) -> dict[str, Any]:
        raise MediatorUnreachable("The count service did not answer. Existing counts were kept.")

    def reset() -> str:
        raise DemoResetError("Reset did not complete. Check all five source services.")

    client = _client(refresh=refresh, reset=reset)
    response = (
        client.post("/demo/refresh")
        if action == "refresh"
        else client.post("/demo/reset", data={"acknowledge": "yes"})
    )
    assert response.status_code == 502
    assert "state-error" in response.text or "state-unavailable" in response.text
    assert "Dashboard counts refreshed" not in response.text
    assert "Synthetic demo data was reset" not in response.text


def test_rebuild_failure_says_the_sources_were_already_reset() -> None:
    calls: list[str] = []

    def reset() -> str:
        calls.append("reset")
        return "loaded five isolated stores"

    def refresh(mode: str) -> dict[str, Any]:
        calls.append(mode)
        if mode == "rebuild":
            raise MediatorUnreachable("The count rebuild did not answer.")
        return {"status": {"cycle": 8}}

    response = _client(refresh=refresh, reset=reset).post(
        "/demo/reset", data={"acknowledge": "yes"}
    )
    assert response.status_code == 502
    assert calls == ["incremental", "reset", "rebuild"]
    assert "source data was reset" in response.text.lower()
    assert "dashboard counts were not rebuilt" in response.text.lower()


def test_demo_reset_runner_uses_the_existing_manager_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from gui import app as gui_app

    command = tmp_path / "bin" / "setu"
    command.parent.mkdir(parents=True)
    command.write_text("", encoding="utf-8")
    seen: dict[str, object] = {}

    class Result:
        returncode = 0
        stdout = "loaded five isolated stores"
        stderr = ""

    def run(argv: list[str], **kwargs: object) -> Result:
        seen["argv"] = argv
        seen.update(kwargs)
        return Result()

    monkeypatch.setattr(gui_app.subprocess, "run", run)
    assert gui_app.reset_demo_data(app_root=tmp_path) == "loaded five isolated stores"
    assert seen["argv"] == [str(command), "seed"]
    assert seen["cwd"] == tmp_path
    assert seen["shell"] is False


def test_demo_reset_runner_reports_timeout_without_claiming_success(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from gui import app as gui_app

    def timeout(*_args: object, **_kwargs: object) -> object:
        raise gui_app.subprocess.TimeoutExpired("bin/setu seed", 120)

    monkeypatch.setattr(gui_app.subprocess, "run", timeout)
    with pytest.raises(DemoResetError, match="timed out"):
        gui_app.reset_demo_data(app_root=tmp_path)
