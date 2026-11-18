"""Registries on different machines: real sockets, real per-host configuration (Part C §2).

The phase requires the database instances to run on different machines with the query
federated to each. A machine is an address; this test gives each registry its own — five
different loopback addresses — serves the genuine wrapper applications there, and points the
mediator's catalog at them *only* through `config/services.local.toml` (the per-host file the
Docker and native deployments already use). Nothing is mocked between the mediator and the
wrappers: a request is a TCP connection to a different host, and a stopped host is a refused
connection.

Linux (and WSL) route all of 127.0.0.0/8 to loopback. Where the extra addresses cannot be bound
(macOS, Windows) the test skips instead of failing.
"""

from __future__ import annotations

import shutil
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from corpus_fleet import Fleet

from mediator.catalog import SourceCatalog
from mediator.context import discover_context

APP_ROOT = Path(__file__).resolve().parents[2]
HOSTS = {
    "anpr": "127.0.1.1",
    "insurance": "127.0.1.2",
    "rto": "127.0.1.3",
    "theft": "127.0.1.4",
    "morth": "127.0.1.5",
}


def _free_port(host: str) -> int:
    with socket.socket() as probe:
        probe.bind((host, 0))
        return int(probe.getsockname()[1])


class _Host:
    """One registry served on its own address, stoppable like a machine going down."""

    def __init__(self, app: object, host: str, port: int) -> None:
        config = uvicorn.Config(app, host=host, port=port, log_level="error")  # type: ignore[arg-type]
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.host, self.port = host, port

    def start(self) -> None:
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError(f"{self.host}:{self.port} did not start")
            time.sleep(0.02)

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


@pytest.fixture()
def machines(corpus, tmp_path: Path, app_root: Path) -> Iterator[tuple[dict[str, _Host], Path]]:  # type: ignore[no-untyped-def]
    try:
        for host in HOSTS.values():
            _free_port(host)
    except OSError:
        pytest.skip("this platform does not route 127.0.1.x to loopback")
    fleet = Fleet(corpus)
    hosts = {
        name: _Host(fleet.apps[name].app, HOSTS[name], _free_port(HOSTS[name]))
        for name in HOSTS
    }
    for machine in hosts.values():
        machine.start()
    root = tmp_path / "console"
    (root / "config").mkdir(parents=True)
    shutil.copy(APP_ROOT / "config" / "services.toml", root / "config" / "services.toml")
    overrides = "\n".join(
        f'[services.{name}]\nlocal = false\nbase_url = "http://{m.host}:{m.port}"\n'
        for name, m in hosts.items()
    )
    (root / "config" / "services.local.toml").write_text(overrides, encoding="utf-8")
    shutil.copytree(app_root / "var" / "db" / "documents", root / "var" / "db" / "documents")
    try:
        yield hosts, root
    finally:
        for machine in hosts.values():
            if machine.thread.is_alive():
                machine.stop()


def test_each_registry_is_registered_at_its_own_machine(
    machines: tuple[dict[str, _Host], Path],
) -> None:
    _hosts, root = machines
    catalog = SourceCatalog.from_app(root)
    seen = {r.source_id: r.base_url for r in catalog.registrations}
    assert {name: url.split("//")[1].split(":")[0] for name, url in seen.items()} == HOSTS
    assert len(set(seen.values())) == 5


def test_the_query_is_federated_to_five_machines_and_each_discovers_its_own_context(
    machines: tuple[dict[str, _Host], Path],
) -> None:
    hosts, root = machines
    document = discover_context(root, "ZZ0AAA0005 stolen", catalog=SourceCatalog.from_app(root))
    first = {c["source_id"]: c for c in document["federation"]["calls"] if c["round"] == 1}
    assert {c["state"] for c in first.values()} == {"answered"}
    assert all(len(c["relations"]) >= 2 for c in first.values())
    assert document["federation"]["completeness"] == 1.0
    assert document["documents"]["state"] == "answered"
    assert {i["source_id"] for i in document["context"]["items"]} == set(hosts)


def test_a_machine_that_goes_down_is_named_and_the_others_still_contribute(
    machines: tuple[dict[str, _Host], Path],
) -> None:
    hosts, root = machines
    hosts["insurance"].stop()
    document = discover_context(
        root, "ZZ0AAA0005 stolen", catalog=SourceCatalog.from_app(root), rounds=1
    )
    calls = {c["source_id"]: c for c in document["federation"]["calls"]}
    assert calls["insurance"]["state"] == "no-response"
    assert "TRANSPORT" in calls["insurance"]["reason"]
    assert document["federation"]["silent"] == ["insurance"]
    assert document["federation"]["completeness"] == pytest.approx(0.8)
    assert {i["source_id"] for i in document["context"]["items"]} == {
        "anpr", "rto", "theft", "morth",
    }


def test_context_crosses_machines_through_a_neighbouring_vehicle(
    machines: tuple[dict[str, _Host], Path],
) -> None:
    _hosts, root = machines
    document = discover_context(root, "ZZ0AAA0012", catalog=SourceCatalog.from_app(root))
    assert "ZZ0AAA0013" in document["federation"]["bridges_followed"]
    second = {c["source_id"] for c in document["federation"]["calls"] if c["round"] == 2}
    assert second == set(HOSTS), "the other vehicle was asked about on every machine"
