"""Filesystem JSON store for `morth`. This directory is the store; it shares nothing."""

from __future__ import annotations

import fcntl
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from sources.settings import Settings

Outcome = Literal["created", "already_present"]
MANIFEST_NAME = "manifest.json"
MANIFEST = {
    "source": "morth",
    "engine": "filesystem",
    "format": "json-documents",
    "note": "Isolated document directory. No cases yet — schema and seed are later tasks.",
}


def manifest_path(app_root: Path, settings: Settings) -> Path:
    return settings.morth_dir(app_root) / MANIFEST_NAME


def ensure(app_root: Path, settings: Settings) -> Outcome:
    directory = settings.morth_dir(app_root)
    path = directory / MANIFEST_NAME
    if path.is_file():
        return "already_present"
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(MANIFEST, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return "created"


def drop(app_root: Path, settings: Settings) -> None:
    directory = settings.morth_dir(app_root)
    if not directory.exists():
        return
    for child in directory.rglob("*"):
        if child.is_file():
            child.unlink()
    for child in sorted(directory.rglob("*"), reverse=True):
        if child.is_dir():
            child.rmdir()
    if directory.exists():
        directory.rmdir()


@contextmanager
def registry_lock(root: Path) -> Iterator[None]:
    """Cooperating source-local readers/writers share this process-safe file lock."""
    with (root / ".registry.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
