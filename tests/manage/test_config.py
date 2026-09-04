"""The service list is configuration (`SETU-0003`, `D-021`).

P02 adds real wrappers by editing `config/services.toml`, not `src/manage/`. These
tests pin that the committed file is what the manager will start, so a port typo
is a failing test rather than a mysterious bind error on demo day.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from pydantic import ValidationError

from common.vocabulary import StorageEngine, WireFormat
from manage.config import (
    REQUIRED_SERVICES,
    WRAPPERS,
    ServiceKind,
    ServiceSpec,
    load_registry,
)

APP_ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = APP_ROOT / "config" / "services.toml"

CANONICAL_PORTS = {
    "mediator": 7100,
    "anpr": 7101,
    "insurance": 7102,
    "rto": 7103,
    "theft": 7104,
    "morth": 7105,
    "gui": 7200,
}


def test_committed_registry_is_toml_not_yaml() -> None:
    """D-021: no YAML parser in the dependency set, stdlib tomllib instead."""
    assert REGISTRY_PATH.is_file()
    assert not (APP_ROOT / "config" / "sources.yaml").exists()
    loaded = tomllib.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    assert "services" in loaded


def test_committed_registry_names_the_seven_services_and_their_ports() -> None:
    registry = load_registry(REGISTRY_PATH)
    names = {s.name for s in registry.services}
    assert names == REQUIRED_SERVICES
    assert {s.name: s.port for s in registry.services} == CANONICAL_PORTS
    assert registry.bind == "127.0.0.1"
    assert registry.compose_project == "setu"


def test_wrappers_declare_engine_wire_and_budget() -> None:
    registry = load_registry(REGISTRY_PATH)
    expected_engine = {
        "anpr": StorageEngine.SQLITE,
        "insurance": StorageEngine.MARIADB,
        "rto": StorageEngine.POSTGRESQL,
        "theft": StorageEngine.SQLITE,
        "morth": StorageEngine.FILESYSTEM_JSON,
    }
    expected_wire = {
        "anpr": WireFormat.JSON,
        "insurance": WireFormat.XML,
        "rto": WireFormat.JSON,
        "theft": WireFormat.CSV,
        "morth": WireFormat.JSON,
    }
    for name in WRAPPERS:
        service = registry.get(name)
        assert service.kind is ServiceKind.WRAPPER
        assert service.engine is expected_engine[name]
        assert service.wire is expected_wire[name]
        assert service.budget_ms == 2000


def test_mediator_and_gui_are_not_wrappers() -> None:
    registry = load_registry(REGISTRY_PATH)
    assert registry.get("mediator").kind is ServiceKind.MEDIATOR
    assert registry.get("gui").kind is ServiceKind.GUI
    assert registry.get("mediator").engine is None
    assert registry.get("gui").engine is None


def test_a_command_is_present_exactly_when_its_service_is_built() -> None:
    """A fabricated default command would start the wrong thing and hide a hole.

    Until P02 that meant no service had one. Now that wrappers are landing one at a
    time (`SETU-0013`..`0017`), the invariant is sharper: a command exists only for a
    service that has something to run, and when it exists it names that service. A
    command copied from a neighbour and left pointing at the wrong source id is the
    failure this replaces — it starts, it answers, and it answers for the wrong store.
    """
    from wrappers.serve import BUILDERS

    registry = load_registry(REGISTRY_PATH)
    for service in registry.services:
        if service.command is None:
            assert service.name not in BUILDERS, (
                f"{service.name} has a wrapper registered but no command in services.toml"
            )
            continue
        assert service.name in service.command, (
            f"{service.name}'s command does not name it: {service.command}"
        )
        assert str(service.port) in service.command, (
            f"{service.name}'s command does not bind its assigned port {service.port}"
        )


def test_registry_rejects_a_sixth_source(tmp_path: Path) -> None:
    extra = REGISTRY_PATH.read_text(encoding="utf-8") + """
[services.warehouse]
port = 7199
kind = "wrapper"
wire = "JSON"
engine = "SQLITE"
budget_ms = 2000
"""
    path = tmp_path / "services.toml"
    path.write_text(extra, encoding="utf-8")
    with pytest.raises(ValidationError, match="extra"):
        load_registry(path)


def test_wrapper_without_engine_is_rejected() -> None:
    with pytest.raises(ValidationError, match="engine and wire"):
        ServiceSpec(
            name="anpr",
            port=7101,
            kind=ServiceKind.WRAPPER,
            budget_ms=2000,
        )


def test_ordered_is_by_port() -> None:
    registry = load_registry(REGISTRY_PATH)
    assert [s.name for s in registry.ordered()] == [
        "mediator",
        "anpr",
        "insurance",
        "rto",
        "theft",
        "morth",
        "gui",
    ]
