"""Write an explicit per-member topology without sharing database credentials."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from common.network import SOURCE_PORTS as SOURCE_PORTS
from common.network import peer_address as peer_address
from manage.errors import ManagerError
from manage.procs import pid_alive, read_pid, run_dir

ROLE_SOURCES: Final[dict[str, tuple[str, ...]]] = {
    "yash": ("anpr", "theft"),
    "pinaksh": ("insurance",),
    "harsha": ("rto",),
    "priyanshu": ("morth",),
}


def join_team(root: Path, role: str, peers: Mapping[str, str], *, replace: bool = False) -> Path:
    if role not in ROLE_SOURCES or set(peers) != set(ROLE_SOURCES):
        raise ManagerError("join requires a known role and all four member addresses")
    hosts = {name: peer_address(value) for name, value in peers.items()}
    if len(set(hosts.values())) != 4:
        raise ManagerError("each member must have a different machine address")
    addresses = {source: hosts[owner] for owner, names in ROLE_SOURCES.items() for source in names}
    roles = ROLE_SOURCES[role] + (("main",) if role == "yash" else ())
    return deploy(root, hosts[role], roles, addresses, replace=replace)


def deploy(
    root: Path,
    host: str,
    roles: Sequence[str],
    addresses: Mapping[str, str],
    *,
    replace: bool = False,
) -> Path:
    """Any host can run any role combination; every source still has an explicit address."""
    chosen = frozenset(roles)
    if not chosen or chosen - (set(SOURCE_PORTS) | {"main"}):
        raise ManagerError("select one or more of main/anpr/theft/insurance/rto/morth")
    if set(addresses) != set(SOURCE_PORTS):
        raise ManagerError("supply the addresses of all five registries")
    own_host = peer_address(host)
    hosts = {name: peer_address(value) for name, value in addresses.items()}
    for name in chosen - {"main"}:
        if hosts[name] != own_host:
            raise ManagerError(f"{name}: a local role must use this host's private IP")
    lines = [f"# Hosted roles: {', '.join(sorted(chosen))}; private addresses only."]
    for name, port in SOURCE_PORTS.items():
        source_host = hosts[name]
        url_host = f"[{source_host}]" if ":" in source_host else source_host
        local = name in chosen
        lines.extend(
            (
                "",
                f"[services.{name}]",
                f"local = {str(local).lower()}",
                f'base_url = "http://{url_host}:{port}"',
                "budget_ms = 5000",
            )
        )
        if local:
            lines.append(f'host = "{own_host}"')
    if "main" not in chosen:
        for name in ("mediator", "gui"):
            lines.extend(("", f"[services.{name}]", "enabled = false"))
    return _write_topology(root, "\n".join(lines) + "\n", replace=replace)


def _write_topology(root: Path, text: str, *, replace: bool) -> Path:
    destination = root / "config/services.local.toml"
    if destination.exists() and destination.read_text() == text:
        return destination
    for path in run_dir(root).glob("*.pid"):
        pid = read_pid(path)
        if pid is not None and pid_alive(pid):
            raise ManagerError(
                "run bin/setu down with the old configuration before changing deployment"
            )
    if destination.exists() and not replace:
        raise ManagerError("deployment configuration already exists; use --replace after down")
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".services-", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        # The relay/owner controls this checkout; replace is explicit for existing files.
        os.replace(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return destination
