"""Write an explicit per-member topology without sharing database credentials."""

from __future__ import annotations

import ipaddress
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from manage.errors import ManagerError
from manage.procs import pid_alive, read_pid, run_dir

ROLE_SOURCES: Final[dict[str, tuple[str, ...]]] = {
    "yash": ("anpr", "theft"),
    "pinaksh": ("insurance",),
    "harsha": ("rto",),
    "priyanshu": ("morth",),
}
SOURCE_PORTS: Final[dict[str, int]] = {
    "anpr": 7101,
    "insurance": 7102,
    "rto": 7103,
    "theft": 7104,
    "morth": 7105,
}


def peer_address(value: str) -> str:
    """A private interface IP, not localhost, a URL or an all-interface bind."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise ManagerError(f"{value!r}: supply a private LAN/VPN IP address") from exc
    cgnat = isinstance(address, ipaddress.IPv4Address) and address in ipaddress.ip_network(
        "100.64.0.0/10"
    )
    if (
        address.is_loopback
        or address.is_unspecified
        or address.is_multicast
        or address.is_link_local
        or not (address.is_private or cgnat)
    ):
        raise ManagerError(f"{value!r}: supply a reachable private LAN/VPN IP, not loopback")
    return str(address)


def join_team(root: Path, role: str, peers: Mapping[str, str], *, replace: bool = False) -> Path:
    if role not in ROLE_SOURCES or set(peers) != set(ROLE_SOURCES):
        raise ManagerError("join requires a known role and all four member addresses")
    hosts = {name: peer_address(value) for name, value in peers.items()}
    if len(set(hosts.values())) != 4:
        raise ManagerError("each member must have a different machine address")
    lines = [f"# Generated for {role}; private deployment addresses only."]
    for owner, names in ROLE_SOURCES.items():
        host = hosts[owner]
        url_host = f"[{host}]" if ":" in host else host
        for name in names:
            lines.extend(
                (
                    "",
                    f"[services.{name}]",
                    f"local = {str(owner == role).lower()}",
                    f'base_url = "http://{url_host}:{SOURCE_PORTS[name]}"',
                    "budget_ms = 5000",
                )
            )
            if owner == role:
                lines.append(f'host = "{host}"')
    if role != "yash":
        for name in ("mediator", "gui"):
            lines.extend(("", f"[services.{name}]", "enabled = false"))
    text = "\n".join(lines) + "\n"
    destination = root / "config/services.local.toml"
    if destination.exists() and destination.read_text() == text:
        return destination
    for path in run_dir(root).glob("*.pid"):
        pid = read_pid(path)
        if pid is not None and pid_alive(pid):
            raise ManagerError("run bin/setu down with the old configuration before joining")
    if destination.exists() and not replace:
        raise ManagerError("deployment configuration already exists; use join --replace after down")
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
