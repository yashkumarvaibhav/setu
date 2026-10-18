"""Insert-only documents, run with the owning wrapper stopped. No case/audit replacement."""

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from sources.demo import DemoConflict
from sources.settings import Settings

from .schema import document_id, validate


def install(root: Path, settings: Settings, tables: dict[str, list[dict[str, Any]]]) -> int:
    pending: list[tuple[Path, dict[str, Any]]] = []
    for collection, rows in tables.items():
        directory = settings.morth_dir(root) / collection
        directory.mkdir(parents=True, exist_ok=True)
        for row in rows:
            validate(collection, row)
            path = directory / (document_id(collection, row) + ".json")
            if path.exists():
                if json.loads(path.read_text()) != row:
                    raise DemoConflict(f"{collection}: demo key conflict; existing data preserved")
            else:
                pending.append((path, row))
    for path, row in pending:
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".demo-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as handle:
                json.dump(row, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            # Atomic publication with no overwrite even if an uncooperative writer races.
            os.link(name, path)
        finally:
            Path(name).unlink(missing_ok=True)
    # Keep the existing source allocator monotone; never replace a case or its audit.
    if pending:
        manifest_path = settings.morth_dir(root) / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        highest = max(int(row["case_ref"].rsplit("/", 1)[1]) for row in tables["enforcement_case"])
        manifest["next_case_seq"] = max(int(manifest.get("next_case_seq", 1)), highest + 1)
        for collection in tables:
            entry = manifest.get("collections", {}).get(collection)
            if isinstance(entry, dict):
                entry["count"] = len(list((manifest_path.parent / collection).glob("*.json")))
        fd, name = tempfile.mkstemp(dir=manifest_path.parent, prefix=".demo-manifest-")
        try:
            with os.fdopen(fd, "w") as handle:
                json.dump(manifest, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(name, manifest_path)
        finally:
            Path(name).unlink(missing_ok=True)
    return len(pending)
