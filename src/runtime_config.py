"""One parser for the gitignored per-install runtime configuration (`D-041`)."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Final

ENV_FILE: Final[str] = ".env"


class RuntimeConfigError(RuntimeError):
    """The runtime configuration is absent, exposed by permissions, or malformed."""


def parse_env_file(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            raise RuntimeConfigError("runtime configuration contains a malformed line")
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values

def load_runtime_values(
    app_root: Path,
    keys: Iterable[str],
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Read only the requested names, then apply explicit process overrides."""
    path = app_root / ENV_FILE
    if not path.is_file():
        raise RuntimeConfigError(
            f"{path} is missing; run bin/setu configure before provision or up"
        )
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise RuntimeConfigError(
            f"{path} is readable by other users (mode {mode:04o}); run chmod 600 .env"
        )
    requested = frozenset(keys)
    parsed = parse_env_file(path.read_text(encoding="utf-8"))
    values = {key: value for key, value in parsed.items() if key in requested}
    source = os.environ if environ is None else environ
    for key in requested:
        value = source.get(key)
        if value is not None:
            values[key] = value
    return values
