"""The `anpr` wrapper (`SETU-0013`, `§4.1`, `§4.6`, `§4.7`, `D-009`).

The framework is tested against a fake source in `test_framework.py`; this file is about
`anpr` specifically — that its descriptor tells the truth about the live schema, that its
profile is computed rather than pinned, and that the one value `§10.2` inverts predicates
through is the one the loader actually writes.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from common.vocabulary import DateFormat, PlateFormat, StorageEngine, WireFormat
from sources.anpr.load import load_app as load_anpr
from sources.anpr.store import connect
from sources.generator import FIXTURE_SCRAPPED_STILL_SIGHTED, Plate
from sources.provision import provision
from sources.settings import load_settings
from wrappers.anpr import DESCRIPTOR, RELATION_COLUMNS, ROW_CAP, AnprSource
from wrappers.framework import create_app

APP_ROOT = Path(__file__).resolve().parents[2]
WRAPPER_MODULE = APP_ROOT / "src" / "wrappers" / "anpr.py"
OTHER_SOURCES = ("insurance", "rto", "theft", "morth")


@pytest.fixture(scope="module")
def seeded() -> Any:
    provision(APP_ROOT)
    load_anpr(APP_ROOT)
    return load_settings(APP_ROOT)


@pytest.fixture(scope="module")
def source(seeded: Any) -> AnprSource:
    return AnprSource(APP_ROOT, seeded)


@pytest.fixture(scope="module")
def client(source: AnprSource) -> TestClient:
    return TestClient(create_app(source, WireFormat.JSON))


def payload(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return json.loads(response.text)["payload"]


def health_body(response: Any) -> Any:
    """`/health` is a bare HealthResponse on every wrapper (`D-024`)."""
    assert response.status_code == 200, response.text
    return json.loads(response.text)


def test_the_descriptor_matches_the_live_schema(client: TestClient, seeded: Any) -> None:
    """A descriptor that drifts from the schema is what `§16.3` exists to catch — so it
    must not drift here, where it is written by hand beside the DDL."""
    described = payload(client.get("/descriptor"))
    assert {r["name"] for r in described["relations"]} == set(RELATION_COLUMNS)
    conn = connect(seeded.anpr_file(APP_ROOT))
    try:
        for relation in described["relations"]:
            live = [row[1] for row in conn.execute(f"PRAGMA table_info('{relation['name']}')")]
            assert [a["name"] for a in relation["attributes"]] == live, relation["name"]
    finally:
        conn.close()


def test_the_declared_plate_format_is_the_one_the_loader_writes() -> None:
    """`§10.2` inverts predicates through this. Wrong here and every query returns zero
    rows, which reads at the GUI as a vehicle that was never seen."""
    assert DESCRIPTOR.shared_key.plate_format is PlateFormat.SPACED_UPPER
    assert DESCRIPTOR.shared_key.attribute == "plate_text"
    plate = Plate(FIXTURE_SCRAPPED_STILL_SIGHTED)
    assert plate.spaced != plate.compact


def test_a_predicate_in_this_source_s_spelling_finds_the_vehicle(client: TestClient) -> None:
    spaced = Plate(FIXTURE_SCRAPPED_STILL_SIGHTED).spaced
    answer = payload(client.get("/query", params={"relation": "plate_reads", "plate_text": spaced}))
    assert answer["matched_row_count"] > 0
    assert all(row["plate_text"] == spaced for row in answer["rows"])


def test_another_source_s_spelling_of_the_same_plate_finds_nothing(client: TestClient) -> None:
    """Not a bug — it is `§4.6`, and it is why `§11` normalization exists."""
    plate = Plate(FIXTURE_SCRAPPED_STILL_SIGHTED)
    for wrong in (plate.compact, plate.hyphenated, plate.lower):
        answer = payload(
            client.get("/query", params={"relation": "plate_reads", "plate_text": wrong})
        )
        assert answer["matched_row_count"] == 0, wrong


def test_the_timestamp_column_declares_its_format_and_never_infers_it() -> None:
    """`§11.2`, `H3` — this is the only source carrying a timestamp rather than a date."""
    reads = DESCRIPTOR.relation("plate_reads")
    captured = next(a for a in reads.attributes if a.name == "captured_at")
    assert captured.date_format is DateFormat.ISO_TIMESTAMP_UTC


def test_a_date_range_over_the_window_is_pushed_down(client: TestClient) -> None:
    """`Q2` (`§10.5`) is exactly this: a window pushed into `captured_at`."""
    answer = payload(
        client.get(
            "/query",
            params={
                "relation": "plate_reads",
                "captured_at": "range:2026-08-01T00:00:00Z..2026-08-07T23:59:59Z",
            },
        )
    )
    assert answer["matched_row_count"] > 0
    for row in answer["rows"]:
        assert "2026-08-01" <= row["captured_at"][:10] <= "2026-08-07"


def test_the_profile_is_computed_from_the_live_database(source: AnprSource, seeded: Any) -> None:
    """A profile pinned at build time stops describing the source and nothing can tell."""
    before = source.profile()
    plate_text = next(
        p for p in before.attributes if p.relation == "plate_reads" and p.attribute == "plate_text"
    )
    conn = connect(seeded.anpr_file(APP_ROOT))
    try:
        camera = str(conn.execute("SELECT camera_id FROM cameras LIMIT 1").fetchone()[0])
        conn.execute(
            "INSERT INTO plate_reads (read_id, plate_text, ocr_confidence, camera_id, "
            "captured_at, lane_no, speed_kmph, image_ref) VALUES (?,?,?,?,?,?,?,?)",
            (999999, "ZZ 9Z ZZ 9999", 0.5, camera, "2026-09-04T00:00:00Z", 1, 10.0, None),
        )
        conn.commit()
        after = source.profile()
    finally:
        conn.execute("DELETE FROM plate_reads WHERE read_id = 999999")
        conn.commit()
        conn.close()
    grown = next(
        p for p in after.attributes if p.relation == "plate_reads" and p.attribute == "plate_text"
    )
    assert grown.row_count == plate_text.row_count + 1
    assert grown.distinct_count == plate_text.distinct_count + 1
    assert after.generated_at >= before.generated_at


def test_the_profile_shows_this_source_s_plate_length(source: AnprSource) -> None:
    """`§4.6` shows up in the length histogram without a value leaving the source."""
    plate_text = next(
        p
        for p in source.profile().attributes
        if p.relation == "plate_reads" and p.attribute == "plate_text"
    )
    # 'ZZ 0A AA 0001' — thirteen characters, spaced. `insurance` profiles at ten.
    assert set(plate_text.length_histogram) == {13}
    assert plate_text.alphabet.whitespace > 0.0
    assert plate_text.null_count == 0


def test_the_profile_reports_a_null_rate_where_the_column_is_nullable(
    source: AnprSource,
) -> None:
    image_ref = next(
        p
        for p in source.profile().attributes
        if p.relation == "plate_reads" and p.attribute == "image_ref"
    )
    assert image_ref.row_count > 0
    assert 0.0 <= image_ref.null_rate <= 1.0


def test_health_names_the_engine_and_the_file_this_wrapper_owns(
    client: TestClient, seeded: Any
) -> None:
    """`bin/check` and `bin/setu status` both read this."""
    body = health_body(client.get("/health"))
    assert body["source_id"] == "anpr"
    assert body["engine"] == StorageEngine.SQLITE.value
    assert body["database"] == str(seeded.anpr_file(APP_ROOT))
    assert "anpr" in body["database"]
    assert "theft" not in body["database"], "this wrapper must not be pointed at theft's file"
    counts = {c["relation"]: c["row_count"] for c in body["row_counts"]}
    assert set(counts) == set(RELATION_COLUMNS)
    assert counts["plate_reads"] > 0


def test_health_row_counts_are_the_live_ones(client: TestClient, seeded: Any) -> None:
    body = health_body(client.get("/health"))
    counts = {c["relation"]: c["row_count"] for c in body["row_counts"]}
    conn = connect(seeded.anpr_file(APP_ROOT))
    try:
        for relation, reported in counts.items():
            live = int(conn.execute(f"SELECT COUNT(*) FROM {relation}").fetchone()[0])
            assert reported == live, relation
    finally:
        conn.close()


def test_candidates_is_not_supported_and_says_so(client: TestClient) -> None:
    """`D-012` — `anpr` is where the damaged plate came from; `§12.1` blocks against `rto`."""
    response = client.get("/candidates?plate_length=13&state_code=ZZ")
    assert response.status_code == 501
    assert DESCRIPTOR.serves_candidates is False
    message = json.loads(response.text)["error"]["message"]
    assert "identity" in message


def test_a_large_relation_is_capped_and_says_it_was(client: TestClient) -> None:
    """`§16.2` — a partial answer that says it is partial is usable."""
    response = client.get("/query?relation=plate_reads")
    answer = payload(response)
    assert answer["matched_row_count"] >= len(answer["rows"])
    assert len(answer["rows"]) <= ROW_CAP
    if answer["matched_row_count"] > ROW_CAP:
        assert answer["truncated"] is True


def test_a_missing_database_is_unavailable_not_empty(tmp_path: Path, seeded: Any) -> None:
    """`§14.2` — the wrapper must not answer 'no sightings' when it has no store."""
    orphan = AnprSource(tmp_path, seeded)
    response = TestClient(create_app(orphan, WireFormat.JSON)).get("/query?relation=plate_reads")
    assert response.status_code == 503
    health = json.loads(TestClient(create_app(orphan, WireFormat.JSON)).get("/health").text)
    assert health["status"] == "DEGRADED"
    assert health["detail"]


def test_the_registry_and_the_service_config_agree_on_the_port() -> None:
    """Two files name this port. If they disagree, `bin/setu status` probes one port
    and the wrapper binds the other, which reads as a wrapper that will not start."""
    from manage.config import load_registry
    from wrappers.serve import BUILDERS

    registry = load_registry(APP_ROOT / "config" / "services.toml")
    for source_id, (_make, wire, port) in BUILDERS.items():
        spec = registry.get(source_id)
        assert spec.port == port, source_id
        assert spec.wire is wire, source_id
        assert spec.command is not None, f"{source_id} has no command in services.toml"
        assert source_id in spec.command


def test_this_wrapper_opens_only_this_source(client: TestClient) -> None:
    """`D-009`, `§4`. The one module that opens `anpr`, and it opens nothing else."""
    tree = ast.parse(WRAPPER_MODULE.read_text(encoding="utf-8"), filename=str(WRAPPER_MODULE))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    for name in imported:
        for other in OTHER_SOURCES:
            assert not name.startswith(f"sources.{other}"), f"anpr wrapper imports {name}"
            assert not name.startswith(f"wrappers.{other}"), f"anpr wrapper imports {name}"
        assert "psycopg" not in name
        assert "pymysql" not in name
