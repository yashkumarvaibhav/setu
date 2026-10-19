#!/usr/bin/env python3
"""One disposable synthetic probe on ONE owning source host. Never a cross-source loader."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from sources.settings import load_settings  # noqa: E402

MARKER = "MATCH-PROBE-0067"
TARGET = "ZZ0PBA0067"
NOISY = "ZZOPBAOO67"
FAR = "ZZ9PBA9967"
ID = 990067


def run(source: str, action: str, root: Path) -> dict:
    settings = load_settings(root)
    if source in ("anpr", "theft"):
        if source == "anpr":
            from sources.anpr.store import connect

            path = settings.anpr_file(root)
            table, key, column = "plate_reads", "read_id", "plate_text"
            locator = ID
        else:
            from sources.theft.store import connect

            path = settings.theft_file(root)
            table, key, column = "theft_report", "fir_no", "veh_reg_num"
            locator = MARKER
        with closing(connect(path)) as conn, conn:
            if action == "insert":
                if source == "anpr":
                    conn.execute("INSERT INTO cameras(camera_id) VALUES (?)", (MARKER,))
                    conn.execute(
                        "INSERT INTO plate_reads(read_id,plate_text,ocr_confidence,"
                        "camera_id,captured_at) VALUES (?,?,.8,?,?)",
                        (ID, NOISY, MARKER, "2026-10-19T00:00:00Z"),
                    )
                    conn.execute(
                        "INSERT INTO observed_vehicle(read_id,model_seen,colour_seen) "
                        "VALUES (?,?,?)",
                        (ID, "Swfit", "BLU"),
                    )
                else:
                    conn.execute(
                        "INSERT INTO theft_report(fir_no,veh_reg_num,reported_on) VALUES (?,?,?)",
                        (MARKER, NOISY, "2026-10-19"),
                    )
            else:
                row = conn.execute(
                    f"SELECT {column} FROM {table} WHERE {key}=?", (locator,)
                ).fetchone()
                assert row and row[0] in (NOISY, FAR), (
                    "Probe missing or changed independently; inspect before acting"
                )
                if action == "update":
                    conn.execute(f"UPDATE {table} SET {column}=? WHERE {key}=?", (FAR, locator))
                else:
                    if source == "anpr":
                        conn.execute("DELETE FROM observed_vehicle WHERE read_id=?", (ID,))
                    conn.execute(f"DELETE FROM {table} WHERE {key}=?", (locator,))
                    if source == "anpr":
                        conn.execute("DELETE FROM cameras WHERE camera_id=?", (MARKER,))
            rows = [
                dict(r) for r in conn.execute(f"SELECT * FROM {table} WHERE {key}=?", (locator,))
            ]
    elif source == "insurance":
        from sources.insurance.store import connect

        conn = connect(settings)
        try:
            with conn.cursor() as cur:
                if action == "insert":
                    cur.execute(
                        "INSERT INTO insurer(insurer_code,insurer_name) VALUES (%s,%s)",
                        ("PB0067", MARKER),
                    )
                    cur.execute(
                        "INSERT INTO policy(policy_no,vehicle_regn,insurer_code,"
                        "start_dt,end_dt) VALUES (%s,%s,%s,%s,%s)",
                        (MARKER, NOISY, "PB0067", "01-01-2026", "31-12-2026"),
                    )
                else:
                    cur.execute(
                        "SELECT vehicle_regn FROM policy WHERE policy_no=%s FOR UPDATE", (MARKER,)
                    )
                    row = cur.fetchone()
                    assert row and row["vehicle_regn"] in (NOISY, FAR), "Probe changed; inspect"
                    if action == "update":
                        cur.execute(
                            "UPDATE policy SET vehicle_regn=%s WHERE policy_no=%s", (FAR, MARKER)
                        )
                    else:
                        cur.execute("DELETE FROM policy WHERE policy_no=%s", (MARKER,))
                        cur.execute(
                            "DELETE FROM insurer WHERE insurer_code=%s AND insurer_name=%s",
                            ("PB0067", MARKER),
                        )
                cur.execute("SELECT * FROM policy WHERE policy_no=%s", (MARKER,))
                rows = cur.fetchall()
            conn.commit()
        finally:
            conn.close()
    elif source == "rto":
        from sources.rto.store import connect

        with connect(settings) as conn, conn.cursor() as cur:
            if action == "insert":
                cur.execute(
                    "INSERT INTO owner(owner_id,owner_full_name) VALUES (%s,%s)", (ID, MARKER)
                )
                cur.execute(
                    "INSERT INTO registration(registration_mark,chassis_no,engine_no,owner_id,"
                    "registered_on,make,model,colour) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    (TARGET, MARKER, MARKER, ID, "2026-01-01", "Synthetic", "Swift", "BLUE"),
                )
            else:
                cur.execute(
                    "SELECT registration_mark FROM registration WHERE chassis_no=%s FOR UPDATE",
                    (MARKER,),
                )
                row = cur.fetchone()
                assert row and row["registration_mark"] in (TARGET, FAR), "Probe changed; inspect"
                if action == "update":
                    cur.execute(
                        "UPDATE registration SET registration_mark=%s WHERE chassis_no=%s",
                        (FAR, MARKER),
                    )
                else:
                    cur.execute("DELETE FROM registration WHERE chassis_no=%s", (MARKER,))
                    cur.execute(
                        "DELETE FROM owner WHERE owner_id=%s AND owner_full_name=%s", (ID, MARKER)
                    )
            cur.execute("SELECT * FROM registration WHERE chassis_no=%s", (MARKER,))
            rows = cur.fetchall()
    else:
        from sources.morth.store import registry_lock

        store = settings.morth_dir(root)
        path = store / "challan" / (MARKER + ".json")
        with registry_lock(store):
            if action == "insert":
                with path.open("x") as f:
                    json.dump(
                        {
                            "challan_no": MARKER,
                            "vehicle_id": NOISY,
                            "issued_on": "19/10/2026",
                            "section": "SYNTHETIC",
                            "amount_inr": 0,
                            "paid": False,
                        },
                        f,
                    )
            else:
                document = json.loads(path.read_text())
                assert document["challan_no"] == MARKER and document["vehicle_id"] in (
                    NOISY,
                    FAR,
                ), "Probe changed; inspect"
                if action == "update":
                    document["vehicle_id"] = FAR
                    temp = path.with_suffix(".tmp")
                    temp.write_text(json.dumps(document))
                    temp.replace(path)
                else:
                    path.unlink()
            rows = [json.loads(path.read_text())] if path.exists() else []
    return {"source": source, "action": action, "target": TARGET, "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=("anpr", "insurance", "rto", "theft", "morth"))
    parser.add_argument("action", choices=("insert", "update", "delete"))
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    print(json.dumps(run(args.source, args.action, args.root), default=str))
