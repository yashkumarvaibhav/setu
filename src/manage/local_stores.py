"""Initialize only stores owned by this machine, one source loader at a time."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from manage.config import ServiceRegistry
from manage.engines import engines_up
from manage.errors import ManagerError

if TYPE_CHECKING:
    from sources.context_data import ContextDataReport


def seed_local(
    root: Path,
    registry: ServiceRegistry,
    *,
    confirmed: bool,
    sources: Sequence[str] | None = None,
) -> str:
    if not confirmed:
        raise ManagerError(
            "seed-local replaces owned synthetic stores and filed MoRTH cases; "
            "pass --yes after reading the deployment guide"
        )
    from manage.procs import pid_alive, pid_path, read_pid, run_dir
    from sources.generator import emit_corpus
    from sources.settings import load_settings

    names = tuple(spec.name for spec in registry.ordered() if spec.kind == "wrapper" and spec.local)
    if sources is not None:
        requested = frozenset(sources)
        if not requested or requested - set(names):
            raise ManagerError(
                "seed-local --sources must select only this machine's owned registries"
            )
        names = tuple(name for name in names if name in requested)
    if not names:
        raise ManagerError("this machine owns no source stores")
    for name in names:
        pid = read_pid(pid_path(run_dir(root), name))
        if pid is not None and pid_alive(pid):
            raise ManagerError("stop this machine's wrappers with bin/setu down before seed-local")
    engines = tuple(
        engine
        for source, engine in (("rto", "postgres"), ("insurance", "mariadb"))
        if source in names
    )
    # Pure corpus emission never opens a store. All members use the committed seed/version.
    emit_corpus(root / "var/corpus")
    settings = load_settings(root)
    engines_up(root, services=engines)
    reports: list[str] = []
    report: object
    for name in names:
        if name == "anpr":
            from sources.anpr.load import load_app as load_anpr

            report = load_anpr(root, settings)
        elif name == "theft":
            from sources.theft.load import load_app as load_theft

            report = load_theft(root, settings)
        elif name == "insurance":
            from sources.insurance.load import load_app as load_insurance

            report = load_insurance(root, settings)
        elif name == "rto":
            from sources.rto.load import load_app as load_rto

            report = load_rto(root, settings)
        elif name == "morth":
            from sources.morth.load import load_app as load_morth

            report = load_morth(root, settings)
        else:
            raise ManagerError(f"unknown owned source {name}")
        reports.append(f"{name}: {report}")
    return "\n".join(reports)


def _require_stopped_owner(
    root: Path, registry: ServiceRegistry, source: str, command: str,
) -> None:
    from manage.procs import pid_alive, pid_path, read_pid, run_dir
    from sources.demo import SOURCES

    if source not in SOURCES or not registry.get(source).local:
        raise ManagerError(f"{command} requires one owned registry; run on its owning host")
    pid = read_pid(pid_path(run_dir(root), source))
    if pid is not None and pid_alive(pid):
        raise ManagerError(f"stop {source} before {command}; existing records will be preserved")


def demo_data(root: Path, registry: ServiceRegistry, source: str) -> int:
    """Add Part B fixtures to one stopped owned store, migrating without reseeding."""
    from sources.demo import install_demo

    _require_stopped_owner(root, registry, source, "demo-data")
    return install_demo(root, source)


def context_data(root: Path, registry: ServiceRegistry, source: str) -> ContextDataReport:
    """Add Part C fixtures to one stopped owned store, migrating without reseeding."""
    from sources.context_data import install_context_data

    _require_stopped_owner(root, registry, source, "context-data")
    return install_context_data(root, source)
