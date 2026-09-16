"""PostgreSQL and MariaDB, as compose project `setu` (`D-017`).

The project name is the whole safety property. This box already runs other
people's containers; a bare stop/rm/prune would take them with us. Every argv
this module execs is built by :func:`compose_argv` and checked by :func:`_run`
before it reaches the daemon.
"""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from manage.errors import EngineError

COMPOSE_PROJECT: Final[str] = "setu"
COMPOSE_FILE: Final[str] = "docker-compose.yml"
ENGINE_SERVICES: Final[tuple[str, ...]] = ("postgres", "mariadb")
ENGINE_PORTS: Final[dict[str, int]] = {"postgres": 7106, "mariadb": 7107}


@dataclass(frozen=True)
class EngineStatus:
    name: str
    port: int
    running: bool
    health: str


def compose_argv(app_root: Path, *args: str) -> list[str]:
    """The only argv shape this package is allowed to exec against Docker."""
    if not args:
        raise EngineError("compose_argv requires a subcommand")
    compose_file = app_root / COMPOSE_FILE
    return [
        "docker",
        "compose",
        "-p",
        COMPOSE_PROJECT,
        "-f",
        str(compose_file),
        "--env-file",
        str(app_root / ".env"),
        *args,
    ]


def _run(argv: list[str], *, timeout_s: float = 60.0) -> subprocess.CompletedProcess[str]:
    """Refuse anything that is not `docker compose -p setu ...`."""
    if argv[:4] != ["docker", "compose", "-p", COMPOSE_PROJECT]:
        raise RuntimeError(f"refusing an un-scoped docker invocation: {argv!r}")
    try:
        result = subprocess.run(
            argv,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except FileNotFoundError as exc:
        raise EngineError("docker is not on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise EngineError(f"timed out running: {' '.join(argv)}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
        raise EngineError(detail)
    return result


def engines_up(
    app_root: Path, *, timeout_s: float = 120.0,
    services: tuple[str, ...] = ENGINE_SERVICES,
) -> None:
    """`up -d`, then wait until both healthchecks pass.

    Starting a wrapper against a database that is still initialising presents as
    a mysterious connection error, so the wait is not optional.
    """
    _validate_services(services)
    if not services:
        return
    compose_file = app_root / COMPOSE_FILE
    if not compose_file.is_file():
        raise EngineError(f"missing {compose_file}")
    _run(compose_argv(app_root, "up", "-d", *services), timeout_s=90.0)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        statuses = engines_status(app_root)
        by_name = {item.name: item for item in statuses}
        if all(
            (item := by_name.get(name)) is not None and item.running and item.health == "healthy"
            for name in services
        ):
            return
        time.sleep(1)
    raise EngineError(
        "engine healthchecks did not pass within "
        f"{timeout_s:.0f}s: {engines_status(app_root)!r}"
    )


def engines_stop(app_root: Path, *, services: tuple[str, ...] = ENGINE_SERVICES) -> None:
    """Stop the project. Volumes stay; destroying data is SETU-0004's reset."""
    _validate_services(services)
    if services:
        _run(compose_argv(app_root, "stop", *services), timeout_s=60.0)


def _validate_services(services: tuple[str, ...]) -> None:
    if set(services) - set(ENGINE_SERVICES):
        raise EngineError("unknown database engine requested")


def engines_destroy(app_root: Path) -> None:
    """`down -v` for compose project `setu` only — containers, network, volumes.

    `bin/setu down` must never call this. It is SETU-0004 teardown / reset.
    The `-p setu` prefix is the whole safety property on this shared box.
    """
    _run(compose_argv(app_root, "down", "-v", "--remove-orphans"), timeout_s=90.0)


def engines_status(app_root: Path) -> tuple[EngineStatus, ...]:
    result = _run(compose_argv(app_root, "ps", "-a", "--format", "json"), timeout_s=30.0)
    records: list[EngineStatus] = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        if not isinstance(raw, dict):
            continue
        service = str(raw.get("Service") or "")
        if service not in ENGINE_SERVICES:
            continue
        state = str(raw.get("State") or "")
        health = str(raw.get("Health") or "")
        running = state == "running"
        if not running:
            health = "stopped"
        elif not health:
            health = "starting"
        records.append(
            EngineStatus(
                name=service,
                port=ENGINE_PORTS[service],
                running=running,
                health=health,
            )
        )
    return tuple(sorted(records, key=lambda item: item.port))
