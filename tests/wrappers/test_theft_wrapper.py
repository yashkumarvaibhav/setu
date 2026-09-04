"""The `theft` wrapper (`SETU-0016`, `§4.4`, `§4.6`, `D-003`, `H9`, `H13`).

The source that makes `§11.4` type coercion real. Everything leaves as untyped text with
a header row, and the descriptor still declares the true types — the gap between the two
is what coercion crosses, and a wrapper that closed it by downgrading its descriptor
would have thrown away the only thing that could reopen it.
"""

from __future__ import annotations

import ast
import csv
import io
import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from common.vocabulary import AttributeType, DateFormat, PlateFormat, StorageEngine, WireFormat
from sources.generator import (
    FIXTURE_CLEAN_INSURED,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    FIXTURE_STOLEN_RECOVERED,
    FIXTURE_STOLEN_UNRECOVERED,
    Plate,
)
from sources.provision import provision
from sources.settings import load_settings
from sources.theft.load import load_app as load_theft
from sources.theft.store import connect
from wrappers.framework import HEADER_MATCHED_ROWS, create_app
from wrappers.theft import DESCRIPTOR, RELATION_COLUMNS, TheftSource

APP_ROOT = Path(__file__).resolve().parents[2]
WRAPPER_MODULE = APP_ROOT / "src" / "wrappers" / "theft.py"
OTHER_SOURCES = ("anpr", "insurance", "rto", "morth")
YMD_SLASH = re.compile(r"^\d{4}/\d{2}/\d{2}$")
RECOVERY = frozenset({"NOT_RECOVERED", "RECOVERED", "PARTIAL"})


@pytest.fixture(scope="module")
def seeded() -> Any:
    provision(APP_ROOT)
    load_theft(APP_ROOT)
    return load_settings(APP_ROOT)


@pytest.fixture(scope="module")
def source(seeded: Any) -> TheftSource:
    return TheftSource(APP_ROOT, seeded)


@pytest.fixture(scope="module")
def client(source: TheftSource) -> TestClient:
    """The real wire format for this source (`D-003`)."""
    return TestClient(create_app(source, WireFormat.CSV))


@pytest.fixture(scope="module")
def json_client(source: TheftSource) -> TestClient:
    return TestClient(create_app(source, WireFormat.JSON))


def rows(response: Any) -> list[dict[str, str]]:
    assert response.status_code == 200, response.text
    return list(csv.DictReader(io.StringIO(response.text)))


def payload(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return json.loads(response.text)["payload"]


def test_this_source_answers_csv_with_a_header_row(client: TestClient) -> None:
    response = client.get("/query?relation=theft_report")
    assert "csv" in response.headers["content-type"]
    lines = response.text.splitlines()
    assert lines[0].split(",") == list(RELATION_COLUMNS["theft_report"])
    assert len(lines) > 1
    assert DESCRIPTOR.wire_format is WireFormat.CSV


def test_every_value_on_the_wire_is_untyped_text(client: TestClient) -> None:
    """`H9` — this is what `§11.4` has to coerce, and why it is not theoretical."""
    scrappage = rows(client.get("/query?relation=scrappage"))
    assert scrappage
    for row in scrappage:
        for value in row.values():
            assert isinstance(value, str)
    weights = [row["hulk_weight_kg"] for row in scrappage if row["hulk_weight_kg"]]
    assert weights
    for weight in weights[:20]:
        assert isinstance(weight, str)
        float(weight)  # parseable, but the wire carried no type saying so


def test_the_descriptor_declares_true_types_the_wire_cannot_carry() -> None:
    """`SETU-0016` step 4 — the gap is the point; closing it destroys the information."""
    scrappage = DESCRIPTOR.relation("scrappage")
    weight = next(a for a in scrappage.attributes if a.name == "hulk_weight_kg")
    assert weight.declared_type is AttributeType.FLOAT, (
        "downgrading this to STRING to match CSV would leave §11.4 nothing to coerce with"
    )
    report = DESCRIPTOR.relation("theft_report")
    reported_on = next(a for a in report.attributes if a.name == "reported_on")
    assert reported_on.date_format is DateFormat.YMD_SLASH


def test_json_recovers_the_type_that_csv_flattened(
    client: TestClient, json_client: TestClient
) -> None:
    """The same source, the same rows: the difference is the serializer, not the store."""
    as_csv = rows(client.get("/query?relation=scrappage"))
    as_json = payload(json_client.get("/query?relation=scrappage"))["rows"]
    assert len(as_csv) == len(as_json)
    typed = [r["hulk_weight_kg"] for r in as_json if r["hulk_weight_kg"] is not None]
    assert typed
    assert all(isinstance(value, float) for value in typed)


def test_the_dates_are_the_third_spelling(client: TestClient) -> None:
    """`H3` — `YYYY/MM/DD`, not the `DD-MM-YYYY` of `insurance` nor a native DATE."""
    for relation, column in (("theft_report", "reported_on"), ("scrappage", "scrapped_on")):
        values = [row[column] for row in rows(client.get(f"/query?relation={relation}"))]
        assert values
        for value in values:
            assert YMD_SLASH.fullmatch(value), value
            assert "-" not in value


def test_the_plate_is_lowercase_compact_and_no_other_spelling_matches(
    json_client: TestClient,
) -> None:
    """`§4.6` — the only source that lowercases. SQLite `=` is case-sensitive."""
    assert DESCRIPTOR.shared_key.plate_format is PlateFormat.COMPACT_LOWER
    assert DESCRIPTOR.shared_key.attribute == "veh_reg_num"
    plate = Plate(FIXTURE_STOLEN_UNRECOVERED)
    hit = payload(
        json_client.get(
            "/query", params={"relation": "theft_report", "veh_reg_num": plate.lower}
        )
    )
    assert hit["matched_row_count"] == 1
    for wrong in (plate.compact, plate.spaced, plate.hyphenated):
        miss = payload(
            json_client.get("/query", params={"relation": "theft_report", "veh_reg_num": wrong})
        )
        assert miss["matched_row_count"] == 0, wrong


def test_recovery_status_stays_this_source_s_own_vocabulary(json_client: TestClient) -> None:
    """`H13` — three columns called 'status', none equivalent. No translation here."""
    values = {
        row["recovery_status"]
        for row in payload(json_client.get("/query?relation=theft_report"))["rows"]
    }
    assert values
    assert values <= RECOVERY
    # Not translated toward insurance's letters or morth's OPEN/CLOSED words.
    assert not values & {"A", "L", "C", "X", "OPEN", "UNDER_REVIEW", "CLOSED"}


def test_the_recovered_fixture_is_recovered(json_client: TestClient) -> None:
    """`§14.1`'s recovery rule needs this to be distinguishable, not just 'stolen'."""
    answer = payload(
        json_client.get(
            "/query",
            params={
                "relation": "theft_report",
                "veh_reg_num": Plate(FIXTURE_STOLEN_RECOVERED).lower,
            },
        )
    )
    assert answer["matched_row_count"] == 1
    assert answer["rows"][0]["recovery_status"] == "RECOVERED"


def test_the_scrapped_fixture_is_in_scrappage_and_not_in_theft_report(
    json_client: TestClient,
) -> None:
    """Two relations, no foreign key between them (`§4.4`) — a vehicle can be in either."""
    plate = Plate(FIXTURE_SCRAPPED_STILL_SIGHTED).lower
    scrapped = payload(
        json_client.get("/query", params={"relation": "scrappage", "veh_reg_num": plate})
    )
    assert scrapped["matched_row_count"] == 1
    reported = payload(
        json_client.get("/query", params={"relation": "theft_report", "veh_reg_num": plate})
    )
    assert reported["matched_row_count"] == 0


def test_a_vehicle_this_source_never_heard_of_is_answered_not_silent(
    json_client: TestClient,
) -> None:
    """`H10` — most vehicles are in neither relation, and that is an answer."""
    answer = payload(
        json_client.get(
            "/query",
            params={
                "relation": "theft_report",
                "veh_reg_num": Plate(FIXTURE_CLEAN_INSURED).lower,
            },
        )
    )
    assert answer["matched_row_count"] == 0
    assert answer["rows"] == []


def test_completeness_travels_in_headers_because_a_csv_body_cannot_carry_it(
    client: TestClient,
) -> None:
    """`§16.2` — a partial answer that says it is partial is usable."""
    response = client.get("/query?relation=theft_report")
    assert response.headers[HEADER_MATCHED_ROWS] == str(len(rows(response)))


def test_this_wrapper_opens_a_different_file_from_anpr(
    client: TestClient, seeded: Any
) -> None:
    """`§4` — two SQLite sources, two files, never two schemas in one store."""
    body = json.loads(client.get("/health").text)
    assert body["source_id"] == "theft"
    assert body["engine"] == StorageEngine.SQLITE.value
    assert body["database"] == str(seeded.theft_file(APP_ROOT))
    assert "theft" in body["database"]
    assert "anpr" not in body["database"]
    assert body["database"] != str(seeded.anpr_file(APP_ROOT))


def test_health_row_counts_are_the_live_ones(client: TestClient, seeded: Any) -> None:
    counts = {
        c["relation"]: c["row_count"]
        for c in json.loads(client.get("/health").text)["row_counts"]
    }
    assert set(counts) == set(RELATION_COLUMNS)
    conn = connect(seeded.theft_file(APP_ROOT))
    try:
        for relation, reported in counts.items():
            live = int(conn.execute(f"SELECT COUNT(*) FROM {relation}").fetchone()[0])
            assert reported == live, relation
    finally:
        conn.close()


def test_the_profile_shows_this_source_s_lowercase_plate(source: TheftSource) -> None:
    veh = next(
        p
        for p in source.profile().attributes
        if p.relation == "theft_report" and p.attribute == "veh_reg_num"
    )
    assert set(veh.length_histogram) == {10}
    assert veh.alphabet.letters_lower > 0.0
    assert veh.alphabet.letters_upper == 0.0, "this source alone lowercases (§4.6)"


def test_candidates_is_not_supported_and_the_error_is_csv(client: TestClient) -> None:
    response = client.get("/candidates?plate_length=10&state_code=ZZ")
    assert response.status_code == 501
    assert "csv" in response.headers["content-type"]
    assert DESCRIPTOR.serves_candidates is False
    error = next(iter(csv.DictReader(io.StringIO(response.text))))
    assert error["error_code"] == "NOT_SUPPORTED"
    assert "near-empty" in error["error_message"]


def test_the_csv_descriptor_flattens_to_one_row_per_attribute(client: TestClient) -> None:
    """A CSV source's own self-description is CSV too — it does not switch formats."""
    described = rows(client.get("/descriptor"))
    declared = sum(len(cols) for cols in RELATION_COLUMNS.values())
    assert len(described) == declared
    weight = next(r for r in described if r["attribute"] == "hulk_weight_kg")
    assert weight["declared_type"] == "FLOAT"


def test_this_wrapper_opens_only_this_source() -> None:
    tree = ast.parse(WRAPPER_MODULE.read_text(encoding="utf-8"), filename=str(WRAPPER_MODULE))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    for name in imported:
        for other in OTHER_SOURCES:
            assert not name.startswith(f"sources.{other}"), f"theft wrapper imports {name}"
            assert not name.startswith(f"wrappers.{other}"), f"theft wrapper imports {name}"
        assert "psycopg" not in name
        assert "pymysql" not in name
