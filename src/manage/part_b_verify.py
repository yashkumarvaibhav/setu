"""Reversible synthetic mutation probe, executed inside ONE owning registry host.

The direct path uses native SQL/SQLite/locked JSON, never a wrapper write. The API
path uses the same source-scoped authenticated endpoint as main. Neither opens a
second store. This is an explicit operator command, never a request-time loader.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from contextlib import closing
from importlib import import_module
from pathlib import Path
from typing import Any

import httpx

from common.network import SOURCE_PORTS
from common.records import ProjectionSnapshot
from common.source_access import KEY_HEADER, source_key
from manage.config import default_registry
from manage.errors import ManagerError
from sources.settings import load_settings
from wrappers.serve import BUILDERS

ROOT = Path(__file__).resolve().parents[2]
MARKER = "PARTB-GATE-0071"
READ_ID = 990071
TARGET = "ZZ0PBA0071"
NOISY = "ZZOPBAOO71"
FAR = "ZZ9PBA9971"
RELATIONS = {
    "anpr": "plate_reads",
    "rto": "registration",
    "insurance": "policy",
    "theft": "theft_report",
    "morth": "challan",
}
PLATES = {
    "anpr": "plate_text",
    "rto": "registration_mark",
    "insurance": "vehicle_regn",
    "theft": "veh_reg_num",
    "morth": "vehicle_id",
}
KEYS = {
    "anpr": "read_id",
    "rto": "registration_mark",
    "insurance": "policy_no",
    "theft": "fir_no",
    "morth": "challan_no",
}


def owned(root: Path, source: str) -> None:
    if source not in SOURCE_PORTS or not default_registry(root).get(source).local:
        raise ManagerError("mutations requires one owned registry; run on its owning host")


def snapshot(root: Path, source: str) -> ProjectionSnapshot:
    owned(root, source)
    return BUILDERS[source][0](root).records()  # type: ignore[attr-defined,no-any-return]


def recipe(root: Path, source: str) -> dict[str, Any]:
    """Fixed reserved probe keys; reuse existing owned FK parents without modifying them."""
    snap = snapshot(root, source)

    def parent(relation: str, key: str) -> Any:
        return next(r.values[key] for r in snap.records if r.relation == relation)

    values: dict[str, Any]
    if source == "anpr":
        values = {
            "read_id": READ_ID,
            "plate_text": NOISY,
            "ocr_confidence": 0.9,
            "camera_id": parent("cameras", "camera_id"),
            "captured_at": "2026-10-19T00:00:00Z",
        }
    elif source == "rto":
        values = {
            "registration_mark": TARGET,
            "chassis_no": MARKER,
            "engine_no": MARKER,
            "owner_id": parent("owner", "owner_id"),
            "registered_on": "2026-01-01",
            "make": "TATA",
            "model": "NEXON",
            "colour": "BULE",
        }
    elif source == "insurance":
        values = {
            "policy_no": MARKER,
            "vehicle_regn": NOISY,
            "insurer_code": parent("insurer", "insurer_code"),
            "cover_type": "THIRD_PARTY",
            "start_dt": "01-01-2026",
            "end_dt": "31-12-2026",
            "pol_status": "A",
        }
    elif source == "theft":
        values = {
            "fir_no": MARKER,
            "veh_reg_num": NOISY,
            "reported_on": "2026/10/19",
            "recovery_status": "NOT_RECOVERED",
        }
    else:
        values = {
            "challan_no": MARKER,
            "vehicle_id": NOISY,
            "issued_on": "19/10/2026",
            "section": "TEST",
            "amount_inr": 1,
            "paid": False,
        }
    return values


def locator(source: str, modified: bool = False) -> str:
    return (
        (FAR if modified else TARGET)
        if source == "rto"
        else (str(READ_ID) if source == "anpr" else MARKER)
    )


def direct(root: Path, source: str, action: str) -> dict[str, Any]:
    """One committed operation. Refuse collisions and independently modified probe rows."""
    owned(root, source)
    values = recipe(root, source)
    relation, key, plate = RELATIONS[source], KEYS[source], PLATES[source]
    current_key = locator(source, action == "delete")
    expected = FAR if action == "delete" else values[plate]
    cfg = load_settings(root)
    if source == "morth":
        from sources.morth.schema import validate
        from sources.morth.store import registry_lock

        base = cfg.morth_dir(root)
        path = base / "challan" / (MARKER + ".json")
        with registry_lock(base):
            before_size = path.stat().st_size if path.exists() else None
            if action == "insert":
                if path.exists():
                    raise ManagerError("probe key already exists; inspect it before acting")
                document = values
            else:
                document = json.loads(path.read_text())
                expected_doc = dict(values, vehicle_id=expected)
                if document != expected_doc:
                    raise ManagerError("probe changed independently; inspect before acting")
                if action == "delete":
                    path.unlink()
                    return {"action": action, "committed": True, "same_size": None}
                document[plate] = FAR
            validate("challan", document)
            fd, name = tempfile.mkstemp(dir=path.parent, prefix=".gate-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w") as stream:
                    json.dump(document, stream, sort_keys=True)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(name, path)
            finally:
                Path(name).unlink(missing_ok=True)
            return {
                "action": action,
                "committed": True,
                "same_size": before_size == path.stat().st_size if before_size else None,
            }
    store = import_module(f"sources.{source}.store")
    conn = store.connect(
        cfg.anpr_file(root)
        if source == "anpr"
        else cfg.theft_file(root)
        if source == "theft"
        else cfg
    )
    placeholder = "?" if source in {"anpr", "theft"} else "%s"
    try:
        if source in {"anpr", "theft"}:
            conn.execute("BEGIN IMMEDIATE")
        with closing(conn.cursor()) as cur:
            if action == "insert":
                columns = tuple(values)
                cur.execute(
                    f"INSERT INTO {relation} ({','.join(columns)}) VALUES ("
                    + ",".join([placeholder] * len(columns))
                    + ")",
                    tuple(values.values()),
                )
            else:
                cur.execute(
                    f"SELECT * FROM {relation} WHERE {key}={placeholder}"
                    + (" FOR UPDATE" if source in {"rto", "insurance"} else ""),
                    (current_key,),
                )
                row = cur.fetchone()
                expected_values = dict(values, **{plate: expected})
                if row is None or any(str(row[k]) != str(v) for k, v in expected_values.items()):
                    raise ManagerError("probe changed independently; inspect before acting")
                if action == "modify":
                    cur.execute(
                        f"UPDATE {relation} SET {plate}={placeholder} WHERE {key}={placeholder}",
                        (FAR, current_key),
                    )
                else:
                    cur.execute(f"DELETE FROM {relation} WHERE {key}={placeholder}", (current_key,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"action": action, "committed": True}


def api(root: Path, source: str, action: str) -> dict[str, Any]:
    owned(root, source)
    base = f"http://127.0.0.1:{SOURCE_PORTS[source]}"
    key = locator(source, action == "delete")
    from urllib.parse import quote

    path = f"/records/{RELATIONS[source]}/{quote(key, safe='')}"
    body: dict[str, Any] = {"reason": "Synthetic deployment gate", "actor": "gate-operator"}
    with httpx.Client(base_url=base, timeout=30) as client:
        if action == "insert":
            body.update(relation=RELATIONS[source], expected_hash=None, values=recipe(root, source))
            method, path = "POST", "/records"
        else:
            state = client.get(f"/record-state/{RELATIONS[source]}/{quote(key, safe='')}")
            state.raise_for_status()
            held = state.json()
            body.update(
                expected_hash=held["record"]["content_hash"],
                expected_children_hash=held["children_hash"],
                values={PLATES[source]: FAR} if action == "modify" else {},
            )
            method = "PATCH" if action == "modify" else "DELETE"
        response = client.request(
            method, path, json=body, headers={KEY_HEADER: source_key(root, source)}
        )
        response.raise_for_status()
    return {"action": action, "committed": True}


def mutations(root: Path, source: str, path: str, *, pause: bool = False) -> dict[str, Any]:
    before = snapshot(root, source)
    if not before.complete:
        raise ManagerError("source capped; probe cannot verify complete restoration")
    operations = []
    for action in ("insert", "modify", "delete"):
        result = (direct if path == "direct" else api)(root, source, action)
        current = snapshot(root, source)
        rows = [
            r
            for r in current.records
            if r.relation == RELATIONS[source]
            and str(r.key[KEYS[source]]) == locator(source, action != "insert")
        ]
        assert bool(rows) == (action != "delete"), "committed probe readback failed"
        search_plate = (TARGET if source == "rto" else NOISY) if action == "insert" else FAR
        result.update(
            passed=True,
            digest=current.digest,
            rows_returned=current.rows_returned,
            search_plate=search_plate,
        )
        operations.append(result)
        print(json.dumps(result), flush=True)
        if pause:
            input(f"{source} {action}: search {search_plate} in both directions, then Enter: ")
    after = snapshot(root, source)
    assert after.digest == before.digest, "baseline changed; inspect the owning source"
    return {"source": source, "path": path, "operations": operations, "baseline_restored": True}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["mutations"])
    parser.add_argument("--source", choices=tuple(SOURCE_PORTS), required=True)
    parser.add_argument("--path", choices=["direct", "api"], required=True)
    parser.add_argument("--pause", action="store_true")
    parser.add_argument("--action", choices=["insert", "modify", "delete"])
    args = parser.parse_args()
    try:
        result = (
            (direct if args.path == "direct" else api)(ROOT, args.source, args.action)
            if args.action
            else mutations(ROOT, args.source, args.path, pause=args.pause)
        )
        print(json.dumps(result))
        return 0
    except Exception as exc:
        # Never print driver connection details or keys.
        print(
            f"Probe stopped ({type(exc).__name__}); inspect record/history before retrying",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
