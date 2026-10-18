"""Attach a registry to a running main host at demo time (`D-048`, `§4.7`).

`§4.7` calls adding a source a registration rather than a code change. This module is
what that sentence costs in practice: an address, checked, written into the one file the
mediator already reads.

Nothing restarts. `mediator.lookup` builds its catalog per request from
`config/services.toml` and its local override, so the next lookup after a write uses the
new address. That is what lets the GUI stay up while the federation assembles underneath
it, which is the point of the demo — the operator watches five no-response chips become
five answering ones instead of being handed a system that was already complete.

**An unattached source is pointed at a loopback port nothing serves.** The mediator then
reports it exactly as it reports any source it cannot reach: no response, reason
TRANSPORT. That is honest — the mediator was never told where the registry is, and it did
not answer — and it keeps `§14.2`'s distinction intact, because at no point does an
unattached source look like a source that answered nothing.
"""

from __future__ import annotations

import os
import tempfile
import tomllib
from pathlib import Path
from typing import Any

import httpx

from common.health import HealthResponse
from common.network import SOURCE_PORTS, ManagerError, peer_address
from common.source_access import KEY_HEADER, KEY_PATTERN, set_access, stored_key

LOCAL_RELATIVE = Path("config") / "services.local.toml"
UNATTACHED_HOST = "127.0.0.1"
PROBE_TIMEOUT_S = 5.0
DEFAULT_BUDGET_MS = 5000

HEADER = (
    "# Written by `manage.attach` (D-048). Sources attach at runtime; an entry still\n"
    "# pointing at loopback has not been attached yet and reads as no response.\n"
)


def unattached_url(source: str) -> str:
    """Where an unattached registry points: a container-local port nothing serves."""
    return f"http://{UNATTACHED_HOST}:{SOURCE_PORTS[source]}"


def url_for(address: str, source: str) -> str:
    host = f"[{address}]" if ":" in address else address
    return f"http://{host}:{SOURCE_PORTS[source]}"


def read_local(root: Path) -> dict[str, dict[str, Any]]:
    """The local override table, or an empty one when the host has no overrides."""
    path = root / LOCAL_RELATIVE
    if not path.is_file():
        path = root / "var/services.local.toml"
    if not path.is_file():
        return {}
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    services = raw.get("services")
    if not isinstance(services, dict):
        raise ManagerError(f"{path}: 'services' must be a table")
    return {name: dict(body) for name, body in services.items()}


def _render(services: dict[str, dict[str, Any]]) -> str:
    lines = [HEADER]
    for name in sorted(services):
        lines.append(f"[services.{name}]")
        for key in sorted(services[name]):
            value = services[name][key]
            # bool before int: bool is an int subclass and `true` is not `1` in TOML.
            if isinstance(value, bool):
                lines.append(f"{key} = {str(value).lower()}")
            elif isinstance(value, int):
                lines.append(f"{key} = {value}")
            else:
                lines.append(f'{key} = "{value}"')
        lines.append("")
    return "\n".join(lines)


def write_local(root: Path, services: dict[str, dict[str, Any]]) -> Path:
    """Replace the override file atomically, so a half-written registry never loads."""
    destination = root / LOCAL_RELATIVE
    destination.parent.mkdir(parents=True, exist_ok=True)
    state = root / "var/services.local.toml"
    state.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".services-", dir=state.parent)
    link_fd, link_name = tempfile.mkstemp(prefix=".services-link-", dir=destination.parent)
    os.close(link_fd)
    link = Path(link_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(_render(services))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, state)
        link.unlink()
        link.symlink_to(Path("../var/services.local.toml"))
        os.replace(link, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)
        link.unlink(missing_ok=True)
    return destination


def attached_addresses(root: Path) -> dict[str, str]:
    """Registry → address, for the registries that have actually been attached."""
    out: dict[str, str] = {}
    for source, body in read_local(root).items():
        if source not in SOURCE_PORTS:
            continue
        url = body.get("base_url")
        if not isinstance(url, str) or url == unattached_url(source):
            continue
        host = url.removeprefix("http://").rsplit(":", 1)[0]
        out[source] = host.strip("[]")
    return out


def probe(source: str, address: str, *, client: httpx.Client | None = None) -> HealthResponse:
    """Confirm that what is listening there really is this registry.

    Two laptops that swap addresses would otherwise produce a federation that answers
    confidently and wrongly, which is worse than one that refuses.
    """
    url = f"{url_for(address, source)}/health"
    held = client if client is not None else httpx.Client(timeout=PROBE_TIMEOUT_S)
    try:
        response = held.get(url)
        response.raise_for_status()
        health = HealthResponse.model_validate_json(response.content)
    except httpx.HTTPError as exc:
        raise ManagerError(
            f"{source}: no wrapper answered at {url} ({type(exc).__name__}). Ask that "
            f"laptop to start {source}, and check the address."
        ) from exc
    except ValueError as exc:
        raise ManagerError(
            f"{source}: {url} answered something that is not a Setu health document. "
            "Something else is using that port on that laptop."
        ) from exc
    finally:
        if client is None:
            held.close()
    if health.source_id != source:
        raise ManagerError(
            f"{url} is the {health.source_id!r} registry, not {source!r}. "
            "Check which laptop hosts which registry."
        )
    return health


def attach(
    root: Path,
    source: str,
    ip: str,
    *,
    client: httpx.Client | None = None,
    write_key: str = "",
) -> HealthResponse:
    """Point the mediator at a live registry. Refuses before it writes, never after."""
    if source not in SOURCE_PORTS:
        raise ManagerError(f"{source!r}: choose one of {', '.join(sorted(SOURCE_PORTS))}")
    address = peer_address(ip)
    health = probe(source, address, client=client)
    endpoint = url_for(address, source)
    capability = stored_key(root, source, endpoint)
    if write_key:
        capability = None
        if KEY_PATTERN.fullmatch(write_key):
            held = client if client is not None else httpx.Client(timeout=PROBE_TIMEOUT_S)
            try:
                response = held.get(f"{endpoint}/write-access", headers={KEY_HEADER: write_key})
                if response.status_code == 200 and response.json() == {
                    "source_id": source,
                    "write_access": True,
                }:
                    capability = write_key
            except (httpx.HTTPError, ValueError):
                pass
            finally:
                if client is None:
                    held.close()
    set_access(root, source, endpoint, capability)
    services = read_local(root)
    entry = dict(services.get(source, {}))
    entry.update(
        {
            "local": False,
            "base_url": url_for(address, source),
            "budget_ms": int(entry.get("budget_ms", DEFAULT_BUDGET_MS)),
        }
    )
    services[source] = entry
    write_local(root, services)
    return health


def detach(root: Path, source: str) -> None:
    """Return a registry to unattached, so the demo can show it dropping out."""
    if source not in SOURCE_PORTS:
        raise ManagerError(f"{source!r}: choose one of {', '.join(sorted(SOURCE_PORTS))}")
    set_access(root, source, unattached_url(source), None)
    services = read_local(root)
    entry = dict(services.get(source, {}))
    entry.update(
        {
            "local": False,
            "base_url": unattached_url(source),
            "budget_ms": int(entry.get("budget_ms", DEFAULT_BUDGET_MS)),
        }
    )
    services[source] = entry
    write_local(root, services)
