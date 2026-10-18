"""Private interface validation and source addresses; no store access."""

from __future__ import annotations

import ipaddress
from typing import Final


class ManagerError(Exception):
    """Operational configuration or service failure."""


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
