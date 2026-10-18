"""Private, source-scoped API capabilities. These are never database credentials."""

from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
from pathlib import Path
from typing import Any

KEY_HEADER = "X-Setu-Write-Key"
SOURCES = frozenset({"anpr", "insurance", "rto", "theft", "morth"})
KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$")


def private_dir(root: Path) -> Path:
    directory = root / "var/private"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.chmod(0o700)
    return directory


def source_key(root: Path, source: str) -> str:
    if source not in SOURCES:
        raise ValueError("unknown source")
    key = (root / f"var/private/{source}.write-key").read_text().strip()
    if not KEY_PATTERN.fullmatch(key):
        raise ValueError("invalid source key file")
    return key


def ensure_source_key(root: Path, source: str) -> str:
    if source not in SOURCES:
        raise ValueError("unknown source")
    path = private_dir(root) / f"{source}.write-key"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return source_key(root, source)
    with os.fdopen(fd, "w") as stream:
        stream.write(secrets.token_urlsafe(32) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return source_key(root, source)


def _access(root: Path) -> dict[str, Any]:
    path = root / "var/private/write-access.json"
    return json.loads(path.read_text()) if path.exists() else {}


def stored_key(root: Path, source: str, endpoint: str) -> str | None:
    entry = _access(root).get(source, {})
    key = entry.get("key") if entry.get("endpoint") == endpoint else None
    return key if isinstance(key, str) and KEY_PATTERN.fullmatch(key) else None


def set_access(root: Path, source: str, endpoint: str, key: str | None) -> None:
    access = _access(root)
    access[source] = {"endpoint": endpoint, "key": key}
    directory = private_dir(root)
    fd, temporary = tempfile.mkstemp(prefix=".access-", dir=directory)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(access, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, directory / "write-access.json")
    finally:
        Path(temporary).unlink(missing_ok=True)
