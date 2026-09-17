"""Shared, credential-free service addresses and optional per-host overrides."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


def service_config(path: Path) -> dict[str, Any]:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    services = raw.get("services")
    if not isinstance(services, dict):
        raise ValueError(f"{path}: services must be a table")
    override = path.with_name("services.local.toml")
    if override.is_file():
        local = tomllib.loads(override.read_text(encoding="utf-8"))
        if set(local) - {"services"} or not isinstance(local.get("services"), dict):
            raise ValueError(f"{override}: only a services table is supported")
        for name, settings in local["services"].items():
            if name not in services or not isinstance(settings, dict):
                raise ValueError(f"{override}: unknown or invalid service {name!r}")
            allowed = {"local", "base_url", "host", "budget_ms", "enabled"}
            if set(settings) - allowed:
                raise ValueError(f"{override}: unsupported overrides for {name}")
            services[name].update(settings)
    for name, body in services.items():
        if not isinstance(body, dict):
            raise ValueError(f"service {name!r} must be a table")
        enabled = body.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError(f"{name}: enabled must be a boolean")
        if not enabled and body.get("kind") == "wrapper":
            raise ValueError(f"{name}: source wrappers cannot be disabled; configure remote URLs")
        budget = body.get("budget_ms")
        if budget is not None and (type(budget) is not int or budget < 1):
            raise ValueError(f"{name}: budget_ms must be a positive integer")
        local_service = body.get("local", True)
        if not isinstance(local_service, bool):
            raise ValueError(f"{name}: local must be a boolean")
        if not local_service and body.get("kind") != "wrapper":
            raise ValueError(f"{name}: only source wrappers can be remote")
        url = body.get("base_url")
        if not local_service and not url:
            raise ValueError(f"{name}: remote wrappers require an explicit base_url")
        if url is not None:
            if not isinstance(url, str):
                raise ValueError(f"{name}: base_url must be an HTTP(S) URL")
            parsed = urlsplit(url)
            if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                    or parsed.username is not None or parsed.password is not None
                    or parsed.query or parsed.fragment):
                raise ValueError(f"{name}: use an HTTP(S) base_url without credentials or query")
            _ = parsed.port  # Validate the port rather than failing later during dispatch.
        if "host" in body and (not isinstance(body["host"], str) or not body["host"].strip()):
            raise ValueError(f"{name}: host must be a nonempty address")
    return raw


def service_url(body: dict[str, Any], bind: str) -> str:
    url = body.get("base_url")
    if isinstance(url, str):
        return url.rstrip("/")
    host = body.get("host", bind)
    # Wildcard listen addresses are not client destinations.
    if host == "0.0.0.0":
        host = "127.0.0.1"
    elif host == "::":
        host = "::1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{body['port']}"
