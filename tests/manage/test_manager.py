"""Process manager against the P00 health stub (`SETU-0003`)."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from common.health import HealthResponse, RelationRowCount, ServiceStatus
from common.vocabulary import StorageEngine
from manage.config import ServiceRegistry, load_registry
from manage.errors import ForeignPortError
from manage.manager import Manager, ports_held_by_us
from manage.ports import holder_on
from manage.probe import fetch_health

APP_ROOT = Path(__file__).resolve().parents[2]
SETU = APP_ROOT / "bin" / "setu"


def _free_ports(count: int) -> tuple[int, ...]:
    sockets: list[socket.socket] = []
    try:
        for _ in range(count):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            sockets.append(sock)
        return tuple(int(sock.getsockname()[1]) for sock in sockets)
    finally:
        for sock in sockets:
            sock.close()


def _isolated_registry() -> ServiceRegistry:
    source = load_registry(APP_ROOT / "config" / "services.toml")
    ports = iter(_free_ports(len(source.services)))
    return ServiceRegistry(
        bind=source.bind,
        compose_project=source.compose_project,
        compose_file=source.compose_file,
        services=tuple(
            service.model_copy(update={"port": next(ports)}) for service in source.services
        ),
    )


@pytest.fixture
def fleet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Manager]:
    monkeypatch.setenv("PYTHONPATH", str(APP_ROOT / "src"))
    manager = Manager(
        tmp_path,
        stubs=True,
        engines=False,
        registry=_isolated_registry(),
    )
    manager.down()
    yield manager
    manager.down()


def test_holder_on_names_pid_and_process() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = int(sock.getsockname()[1])
    try:
        holder = holder_on(port)
        assert holder is not None
        assert holder.pid == os.getpid()
        assert holder.comm
    finally:
        sock.close()


def test_up_starts_seven_and_is_idempotent(fleet: Manager) -> None:
    fleet.up()
    first = {item.spec.name: item.pid for item in fleet.runtime()}
    assert set(first) == {
        "mediator",
        "anpr",
        "insurance",
        "rto",
        "theft",
        "morth",
        "gui",
    }
    assert all(pid is not None for pid in first.values())
    assert all(item.health == "HEALTHY" for item in fleet.runtime())

    fleet.up()
    second = {item.spec.name: item.pid for item in fleet.runtime()}
    assert second == first


def test_stop_one_leaves_the_others_running(fleet: Manager) -> None:
    fleet.up()
    before = {item.spec.name: item.pid for item in fleet.runtime()}
    fleet.stop("insurance")
    after = {item.spec.name: item for item in fleet.runtime()}
    assert after["insurance"].health == "down"
    assert after["insurance"].pid is None
    assert holder_on(after["insurance"].spec.port) is None
    for name in ("mediator", "anpr", "rto", "theft", "morth", "gui"):
        assert after[name].health == "HEALTHY"
        assert after[name].pid == before[name]

    fleet.start("insurance")
    restored = next(item for item in fleet.runtime() if item.spec.name == "insurance")
    assert restored.health == "HEALTHY"
    assert restored.pid is not None


def test_down_releases_every_service_port(fleet: Manager) -> None:
    fleet.up()
    fleet.down()
    for item in fleet.runtime():
        assert item.health == "down"
        assert item.pid is None
    assert ports_held_by_us(fleet) == ()


@pytest.mark.skipif(shutil.which("lsof") is None, reason="optional system lsof unavailable")
def test_macos_inspection_supports_real_lifecycle(
    fleet: Manager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Use real ps/lsof against isolated stubs, including repeat start and stop."""
    monkeypatch.setattr(sys, "platform", "darwin")
    fleet.up()
    before = {item.spec.name: item.pid for item in fleet.runtime()}
    assert all(item.health == "HEALTHY" for item in fleet.runtime())
    fleet.up()
    assert {item.spec.name: item.pid for item in fleet.runtime()} == before
    fleet.stop("insurance")
    assert next(item for item in fleet.runtime() if item.spec.name == "insurance").pid is None
    fleet.start("insurance")
    assert all(item.health == "HEALTHY" for item in fleet.runtime())
    fleet.down()
    assert ports_held_by_us(fleet) == ()


def test_down_is_not_answered_empty(fleet: Manager) -> None:
    """A source that did not answer must not look like one that answered nothing."""
    fleet.up()
    live = next(item for item in fleet.runtime() if item.spec.name == "anpr")
    assert live.health == "HEALTHY"
    assert live.row_counts == (("stub", 0),)

    fleet.stop("anpr")
    dead = next(item for item in fleet.runtime() if item.spec.name == "anpr")
    assert dead.health == "down"
    assert dead.row_counts == ()
    assert dead.health != live.health


def test_refuses_a_foreign_port_holder_and_names_it(fleet: Manager) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    insurance_port = fleet.registry.get("insurance").port
    sock.bind(("127.0.0.1", insurance_port))
    sock.listen(1)
    try:
        with pytest.raises(ForeignPortError) as caught:
            fleet.start("insurance")
        err = caught.value
        assert err.port == insurance_port
        assert err.pid == os.getpid()
        message = str(err)
        assert str(os.getpid()) in message
        assert str(insurance_port) in message
    finally:
        sock.close()


def test_every_service_has_a_command() -> None:
    """SETU-0038 filled the last hole. `bin/setu up` can start the seven processes."""
    from manage.config import load_registry

    registry = load_registry(APP_ROOT / "config" / "services.toml")
    missing = [service.name for service in registry.services if service.command is None]
    assert missing == []


def test_seed_emits_five_isolated_datasets() -> None:
    result = subprocess.run(
        [str(SETU), "seed"],
        cwd=APP_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    fixtures_path = APP_ROOT / "var" / "corpus" / "fixtures.json"
    assert fixtures_path.is_file()
    text = fixtures_path.read_text(encoding="utf-8")
    assert "scrapped_still_sighted" in text
    for name in ("anpr", "insurance", "rto", "theft", "morth"):
        assert (APP_ROOT / "var" / "corpus" / name).is_dir()
        # SETU-0011: seed no longer stops at writing files. Every source names itself
        # with a row count, because each one ran its OWN loader against its own store
        # (§6.3) — there is no shared staging step to report instead.
        assert f"{name}=" in result.stdout, result.stdout
    assert "five isolated stores" in result.stdout


def test_bin_setu_stubs_up_stop_start_down(tmp_path: Path) -> None:
    """The owner-check path uses isolated ports and never manages real engines."""
    registry = _isolated_registry()
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    source = (APP_ROOT / "config" / "services.toml").read_text(encoding="utf-8")
    for original, isolated in zip(
        load_registry(APP_ROOT / "config" / "services.toml").services,
        registry.services,
        strict=True,
    ):
        source = source.replace(f"port = {original.port}", f"port = {isolated.port}")
    (config_dir / "services.toml").write_text(source, encoding="utf-8")
    service_ports = tuple(service.port for service in registry.services)
    up = subprocess.run(
        [str(SETU), "--root", str(tmp_path), "--stubs", "up"],
        cwd=APP_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    try:
        assert up.returncode == 0, up.stderr + up.stdout
        status = subprocess.run(
            [str(SETU), "--root", str(tmp_path), "status"],
            cwd=APP_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        for name in (
            "mediator",
            "anpr",
            "insurance",
            "rto",
            "theft",
            "morth",
            "gui",
            "postgres",
            "mariadb",
        ):
            assert name in status
        named = {
            "mediator",
            "anpr",
            "insurance",
            "rto",
            "theft",
            "morth",
            "gui",
        }
        healthy_services = [
            line for line in status.splitlines() if line.split() and line.split()[0] in named
        ]
        assert len(healthy_services) == 7
        assert all("HEALTHY" in line for line in healthy_services)

        stopped = subprocess.run(
            [str(SETU), "--root", str(tmp_path), "stop", "insurance"],
            cwd=APP_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        insurance_line = next(line for line in stopped.splitlines() if line.startswith("insurance"))
        assert "down" in insurance_line
        assert "HEALTHY" in next(line for line in stopped.splitlines() if line.startswith("anpr"))

        started = subprocess.run(
            [str(SETU), "--root", str(tmp_path), "start", "insurance"],
            cwd=APP_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        assert "HEALTHY" in next(
            line for line in started.splitlines() if line.startswith("insurance")
        )
    finally:
        subprocess.run(
            [str(SETU), "--root", str(tmp_path), "down"],
            cwd=APP_ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
    for port in service_ports:
        assert holder_on(port) is None


def test_answered_empty_health_is_not_no_response() -> None:
    """HTTP 200 with zero rows is reachable. A timeout is not."""
    unreachable = fetch_health("http://127.0.0.1:1/health", timeout_s=0.2)
    assert unreachable.reachable is False
    assert unreachable.status == "no-response"
    assert unreachable.row_counts == ()


def test_the_probe_reads_three_kinds_of_health_body() -> None:
    """`D-024` — a wrapper's store report, a liveness ping, and something unreadable.

    The third tier is the one that matters. Until `D-024` every body the probe failed to
    parse came back as ``HEALTHY`` with no engine and no database, so `bin/setu status`
    answered "fine" about a response it had not understood — and a wrapper pointed at
    the wrong store is exactly the failure that reports itself plausibly.
    """
    from manage.probe import _parse_body

    wrapper = _parse_body(
        HealthResponse(
            source_id="anpr",
            status=ServiceStatus.HEALTHY,
            engine=StorageEngine.SQLITE,
            database="var/db/anpr.sqlite",
            schema_version="anpr-1",
            row_counts=(RelationRowCount(relation="plate_reads", row_count=4000),),
            server_time=datetime.now(UTC),
        ).model_dump_json()
    )
    assert wrapper.status == "HEALTHY"
    assert wrapper.engine == "SQLITE"
    assert wrapper.row_counts == (("plate_reads", 4000),)

    # The mediator and the GUI are not sources: no engine, no store, no row counts.
    ping = _parse_body('{"status": "HEALTHY", "source_id": "mediator"}')
    assert ping.reachable is True
    assert ping.status == "HEALTHY"
    assert ping.engine is None

    for body in ("not json at all", "[1, 2, 3]", '{"no_status": true}', ""):
        unreadable = _parse_body(body)
        assert unreadable.status == "unreadable", body
        assert unreadable.status != "HEALTHY"
        assert unreadable.detail, "an unreadable body must say what could not be read"


def test_main_startup_allows_cold_imports_without_extending_small_wrapper_waits(monkeypatch):
    from unittest.mock import Mock

    fleet = Manager(APP_ROOT, stubs=True, engines=False)
    monkeypatch.setattr("manage.manager.start_process", Mock(return_value=123456))
    wait = Mock()
    monkeypatch.setattr(fleet, "_wait_ready", wait)
    for name, budget in [("mediator", 60.0), ("gui", 60.0), ("anpr", 180.0), ("theft", 8.0)]:
        fleet.start(name)
        assert wait.call_args.kwargs["timeout_s"] == budget
