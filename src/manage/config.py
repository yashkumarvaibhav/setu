"""The seven-service registry, loaded from TOML (`D-021`).

The service list is data so P02 can point `command` at a real wrapper without
editing the manager. Ports, wire formats and engines are declared here rather
than inferred: a missing insurance wrapper must present as a missing process,
not as a default that hides the hole `§21` step 9 is meant to open.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, model_validator

from common.service_config import service_config, service_url
from common.vocabulary import StorageEngine, WireFormat

REQUIRED_SERVICES: Final[frozenset[str]] = frozenset(
    {"mediator", "anpr", "insurance", "rto", "theft", "morth", "gui"}
)
WRAPPERS: Final[frozenset[str]] = frozenset({"anpr", "insurance", "rto", "theft", "morth"})
CONFIG_RELATIVE: Final[str] = "config/services.toml"


class ServiceKind(StrEnum):
    WRAPPER = "wrapper"
    MEDIATOR = "mediator"
    GUI = "gui"


class ServiceSpec(BaseModel):
    """One long-running process the manager knows how to start, stop and probe."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1, max_length=32)
    port: int = Field(ge=1, le=65535)
    kind: ServiceKind
    health_path: str = "/health"
    wire: WireFormat | None = None
    engine: StorageEngine | None = None
    budget_ms: int | None = Field(default=None, ge=1)
    command: tuple[str, ...] | None = None
    enabled: bool = True
    local: bool = True
    base_url: str | None = None
    host: str | None = None

    def url(self, bind: str) -> str:
        return service_url(self.model_dump(exclude_none=True), bind)

    @model_validator(mode="after")
    def _wrappers_declare_store_and_wire(self) -> ServiceSpec:
        if self.kind is ServiceKind.WRAPPER:
            if self.engine is None or self.wire is None:
                raise ValueError(f"{self.name}: a wrapper must declare engine and wire")
            if self.budget_ms is None:
                raise ValueError(f"{self.name}: a wrapper must declare budget_ms")
        return self


class ServiceRegistry(BaseModel):
    """The whole fleet: bind address, compose identity, seven services."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bind: str
    compose_project: str
    compose_file: str
    services: tuple[ServiceSpec, ...]

    @model_validator(mode="after")
    def _the_assignment_is_seven_named_services(self) -> ServiceRegistry:
        names = tuple(s.name for s in self.services)
        missing = REQUIRED_SERVICES.difference(names)
        extra = set(names) - REQUIRED_SERVICES
        if missing or extra:
            raise ValueError(
                f"service registry must be exactly {sorted(REQUIRED_SERVICES)}; "
                f"missing={sorted(missing)} extra={sorted(extra)}"
            )
        if self.compose_project != "setu":
            # D-017: the project name is what makes teardown scopeable on a shared box.
            raise ValueError(
                f"compose_project must be 'setu' (D-017), not {self.compose_project!r}"
            )
        ports = [s.port for s in self.services]
        if len(ports) != len(set(ports)):
            raise ValueError("service ports must be unique")
        return self

    def get(self, name: str) -> ServiceSpec:
        for service in self.services:
            if service.name == name:
                return service
        known = ", ".join(s.name for s in self.services)
        raise KeyError(f"unknown service {name!r}; known: {known}")

    def ordered(self) -> tuple[ServiceSpec, ...]:
        """Start order: lowest port first (mediator, wrappers, GUI)."""
        return tuple(sorted(self.services, key=lambda s: s.port))


def load_registry(path: Path) -> ServiceRegistry:
    raw = service_config(path)
    bind = raw.get("bind")
    compose_project = raw.get("compose_project")
    compose_file = raw.get("compose_file")
    services_raw = raw.get("services")
    if not isinstance(bind, str) or not isinstance(compose_project, str):
        raise ValueError("bind and compose_project must be strings")
    if not isinstance(compose_file, str):
        raise ValueError("compose_file must be a string")
    if not isinstance(services_raw, dict):
        raise ValueError("services must be a table of named services")

    services: list[ServiceSpec] = []
    for name, body in services_raw.items():
        if not isinstance(body, dict):
            raise ValueError(f"service {name!r} must be a table")
        command = body.get("command")
        command_tuple: tuple[str, ...] | None
        if command is None:
            command_tuple = None
        elif isinstance(command, list) and all(isinstance(part, str) for part in command):
            command_tuple = tuple(command)
        else:
            raise ValueError(f"service {name!r} command must be an array of strings")
        services.append(
            ServiceSpec(
                name=name,
                port=body["port"],
                kind=body["kind"],
                health_path=body.get("health_path", "/health"),
                wire=body.get("wire"),
                engine=body.get("engine"),
                budget_ms=body.get("budget_ms"),
                command=command_tuple,
                enabled=body.get("enabled", True),
                local=body.get("local", True),
                base_url=body.get("base_url"),
                host=body.get("host"),
            )
        )
    return ServiceRegistry(
        bind=bind,
        compose_project=compose_project,
        compose_file=compose_file,
        services=tuple(services),
    )


def default_registry(app_root: Path) -> ServiceRegistry:
    return load_registry(app_root / CONFIG_RELATIVE)
