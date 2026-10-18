from dataclasses import replace
from pathlib import Path

import pytest

from sources.anpr.schema import apply_schema
from sources.anpr.store import connect
from sources.settings import load_settings
from wrappers.anpr import AnprSource

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_TARGET = "ZZ0AAA0001"


@pytest.fixture
def anpr(tmp_path: Path) -> AnprSource:
    path = tmp_path / "anpr.sqlite"
    with connect(path) as conn:
        apply_schema(conn)
        conn.execute("INSERT INTO cameras(camera_id) VALUES ('SYNTHETIC_CAMERA')")
        conn.execute(
            "INSERT INTO plate_reads(read_id,plate_text,ocr_confidence,camera_id,"
            "captured_at) VALUES (1,?,0.9,'SYNTHETIC_CAMERA','2026-10-18T00:00:00Z')",
            (FIXTURE_TARGET,),
        )
        conn.execute("INSERT INTO observed_vehicle(read_id,body_type) VALUES (1,'SEDAN')")
    return AnprSource(tmp_path, replace(load_settings(ROOT), anpr_relpath=str(path)))
