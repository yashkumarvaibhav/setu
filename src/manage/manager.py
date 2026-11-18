"""Orchestration for the seven processes and the two engine containers."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from pathlib import Path

from manage.config import ServiceRegistry, ServiceSpec, default_registry
from manage.engines import engines_status, engines_stop, engines_up
from manage.errors import EngineError, ManagerError
from manage.ports import holder_on
from manage.probe import HealthSnapshot, fetch_health
from manage.procs import (
    pid_alive,
    pid_path,
    read_pid,
    run_dir,
    start_process,
    stop_process,
    stub_command,
)
from manage.setup import (
    SENSITIVE_ENV_KEYS,
    operator_environment,
    require_configuration,
)


@dataclass(frozen=True)
class ServiceRuntime:
    spec: ServiceSpec
    pid: int | None
    health: str
    engine: str | None
    row_counts: tuple[tuple[str, int], ...]
    detail: str


class Manager:
    def __init__(
        self,
        app_root: Path,
        *,
        stubs: bool = False,
        engines: bool = True,
        registry: ServiceRegistry | None = None,
    ) -> None:
        self.app_root = app_root
        self.stubs = stubs
        self.engines_enabled = engines
        self.registry: ServiceRegistry = registry or default_registry(app_root)

    def command_for(self, spec: ServiceSpec) -> list[str]:
        # --stubs wins over a configured command. The flag means "run the health
        # stubs"; once real wrappers have commands, preferring the real one would make
        # `bin/setu --stubs up` silently start the fleet it was asked not to.
        if self.stubs:
            return stub_command(spec, spec.host or self.registry.bind)
        if spec.command is not None:
            command = [self._resolve(part) for part in spec.command]
            if spec.host is not None:
                command.extend(("--host", spec.host))
            return command
        raise ManagerError(
            f"no command configured for {spec.name} "
            "(real services land in P02; pass --stubs to run the health stubs)"
        )

    @staticmethod
    def _resolve(part: str) -> str:
        """`{python}` is the interpreter running this manager.

        `config/services.toml` must not hardcode `.venv/bin/python`: the venv path is a
        local fact, and `uv run python -m ...` cannot be used either — `uv` forks the
        real server as a child, so the pid recorded here would be the launcher while the
        port is held by something else, and `stop` then refuses to signal it. Using this
        interpreter makes the pid the manager records the pid that holds the port.
        """
        return sys.executable if part == "{python}" else part

    def up(self) -> None:
        missing = [
            spec.name
            for spec in self.registry.ordered()
            if spec.enabled and spec.local and spec.command is None and not self.stubs
        ]
        if missing:
            raise ManagerError(
                "no command configured for: "
                + ", ".join(missing)
                + " (real services land in P02; pass --stubs to run the health stubs)"
            )
        if not self.stubs:
            require_configuration(self.app_root)
        if self.engines_enabled:
            engines_up(self.app_root, services=self.local_engines)
        for spec in self.registry.ordered():
            if spec.enabled and spec.local:
                self.start(spec.name)

    def down(self) -> None:
        errors: list[str] = []
        for spec in reversed(self.registry.ordered()):
            if not spec.enabled or not spec.local:
                continue
            try:
                stop_process(self.app_root, spec, bind=spec.host or self.registry.bind)
            except ManagerError as exc:
                errors.append(str(exc))
        if self.engines_enabled:
            engines_stop(self.app_root, services=self.local_engines)
        if errors:
            raise ManagerError("; ".join(errors))

    def start(self, name: str) -> int:
        try:
            spec = self.registry.get(name)
        except KeyError as exc:
            raise ManagerError(str(exc)) from exc
        if not spec.enabled:
            raise ManagerError(f"{name} is disabled on this host")
        if not spec.local:
            raise ManagerError(f"{name} is remote; start it on its owning machine")
        command = self.command_for(spec)
        environment = (
            operator_environment(self.app_root)
            if spec.name == "gui" and not self.stubs
            else None
        )
        pid = start_process(
            self.app_root,
            spec,
            command,
            bind=spec.host or self.registry.bind,
            environment=environment,
            scrub_keys=SENSITIVE_ENV_KEYS,
        )
        # ANPR renders assets; main imports the complete matcher/OCR surface on cold start.
        timeout = 180.0 if name == "anpr" else 60.0 if name in {"mediator", "gui"} else 8.0
        self._wait_ready(spec, pid, timeout_s=timeout)
        return pid

    def stop(self, name: str) -> None:
        try:
            spec = self.registry.get(name)
        except KeyError as exc:
            raise ManagerError(str(exc)) from exc
        if not spec.enabled:
            raise ManagerError(f"{name} is disabled on this host")
        if not spec.local:
            raise ManagerError(f"{name} is remote; stop it on its owning machine")
        stop_process(self.app_root, spec, bind=spec.host or self.registry.bind)

    @property
    def local_engines(self) -> tuple[str, ...]:
        return tuple(engine for source, engine in (("rto", "postgres"), ("insurance", "mariadb"))
                     if self.registry.get(source).local)

    def runtime(self) -> tuple[ServiceRuntime, ...]:
        return tuple(self._runtime_one(spec) for spec in self.registry.ordered())

    def format_status(self) -> str:
        lines = [
            f"{'SERVICE':<12} {'PORT':<5} {'PID':>7}  {'HEALTH':<12}  {'ENGINE':<16}  ROWS"
        ]
        for item in self.runtime():
            pid = "-" if item.pid is None else str(item.pid)
            engine = item.engine or "-"
            rows = (
                ",".join(f"{relation}={count}" for relation, count in item.row_counts)
                if item.row_counts
                else "-"
            )
            lines.append(
                f"{item.spec.name:<12} {item.spec.port:<5} {pid:>7}  "
                f"{item.health:<12}  {engine:<16}  {rows}"
                + (f"  remote={item.spec.url(self.registry.bind)}" if not item.spec.local else "")
            )
        lines.append("")
        lines.extend(self._engine_lines())
        return "\n".join(lines) + "\n"

    def seed(self) -> str:
        """Regenerate the corpus, then load each source through its OWN loader.

        `§6.3` — there is no shared staging step here on purpose. Five loaders run
        one after another, each opening only the store it owns; the sequence is a
        convenience for the operator, not a pipeline the sources share.
        """
        if any(not spec.local for spec in self.registry.services):
            raise ManagerError("seed operates on all local stores; remote deployment is active")
        from documents.store import install_from_corpus
        from sources.anpr.load import load_app as load_anpr
        from sources.generator import emit_corpus, scale_line
        from sources.insurance.load import load_app as load_insurance
        from sources.morth.load import load_app as load_morth
        from sources.rto.load import load_app as load_rto
        from sources.theft.load import load_app as load_theft

        out = self.app_root / "var" / "corpus"
        fixtures = emit_corpus(out)
        documents = install_from_corpus(self.app_root)
        loaded = [
            f"anpr={_rows(load_anpr(self.app_root))}",
            f"insurance={_rows(load_insurance(self.app_root))}",
            f"rto={_rows(load_rto(self.app_root))}",
            f"theft={_rows(load_theft(self.app_root))}",
            f"morth={_rows(load_morth(self.app_root))}",
        ]
        return (
            f"wrote five datasets to {out} ({scale_line(fixtures)})\n"
            f"loaded five isolated stores: {'  '.join(loaded)}\n"
            f"installed the document repository: {documents.documents} documents"
        )

    def _wait_ready(self, spec: ServiceSpec, pid: int, *, timeout_s: float = 8.0) -> None:
        url = spec.url(self.registry.bind) + spec.health_path
        deadline = time.monotonic() + timeout_s
        last = HealthSnapshot(
            reachable=False,
            status="no-response",
            engine=None,
            database=None,
            row_counts=(),
            detail="not probed",
        )
        while time.monotonic() < deadline:
            if not pid_alive(pid):
                raise ManagerError(
                    f"{spec.name} (pid {pid}) exited before /health answered"
                )
            last = fetch_health(url, timeout_s=0.4)
            if last.reachable:
                return
            time.sleep(0.05)
        raise ManagerError(
            f"{spec.name} did not answer {url} within {timeout_s:.0f}s ({last.detail})"
        )

    def _runtime_one(self, spec: ServiceSpec) -> ServiceRuntime:
        if not spec.enabled:
            return ServiceRuntime(spec, None, "NOT_HOSTED", None, (), "not assigned to this host")
        if not spec.local:
            snap = fetch_health(spec.url(self.registry.bind) + spec.health_path, timeout_s=0.6)
            return ServiceRuntime(
                spec=spec, pid=None, health=snap.status,
                engine=snap.engine or (spec.engine.value if spec.engine else None),
                row_counts=snap.row_counts, detail=snap.detail,
            )
        recorded = read_pid(pid_path(run_dir(self.app_root), spec.name))
        alive = recorded is not None and pid_alive(recorded)
        configured_engine = spec.engine.value if spec.engine is not None else None
        if not alive:
            # Down is "did not answer", never "answered nothing".
            return ServiceRuntime(
                spec=spec,
                pid=None,
                health="down",
                engine=configured_engine,
                row_counts=(),
                detail="process not running",
            )
        url = spec.url(self.registry.bind) + spec.health_path
        snap = fetch_health(url, timeout_s=0.6)
        if not snap.reachable:
            return ServiceRuntime(
                spec=spec,
                pid=recorded,
                health="no-response",
                engine=configured_engine,
                row_counts=(),
                detail=snap.detail,
            )
        return ServiceRuntime(
            spec=spec,
            pid=recorded,
            health=snap.status,
            engine=snap.engine or configured_engine,
            row_counts=snap.row_counts,
            detail=snap.detail,
        )

    def _engine_lines(self) -> list[str]:
        if not self.local_engines:
            return []
        if not self.engines_enabled:
            return [
                "postgres     7106       -  not-managed   POSTGRESQL        -",
                "mariadb      7107       -  not-managed   MARIADB           -",
            ]
        try:
            statuses = engines_status(self.app_root)
        except EngineError as exc:
            return [f"engines        -      -  unreachable    -                 {exc}"]
        if not statuses:
            return [
                "postgres     7106       -  stopped       POSTGRESQL        -",
                "mariadb      7107       -  stopped       MARIADB           -",
            ]
        lines = []
        for item in statuses:
            engine = "POSTGRESQL" if item.name == "postgres" else "MARIADB"
            pid = "-"
            lines.append(
                f"{item.name:<12} {item.port:<5} {pid:>7}  "
                f"{item.health:<12}  {engine:<16}  -"
            )
        return lines


def _rows(report: object) -> int:
    """Total rows/documents a loader reported, without knowing its report shape."""
    return sum(
        value
        for value in vars(report).values()
        if isinstance(value, int) and not isinstance(value, bool)
    )


def ports_held_by_us(manager: Manager) -> tuple[int, ...]:
    """Ports in the service list that currently have a listener. Used by tests."""
    held: list[int] = []
    for spec in manager.registry.ordered():
        if holder_on(spec.port) is not None:
            held.append(spec.port)
    return tuple(held)
