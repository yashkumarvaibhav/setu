"""The `insurance` wrapper (`SETU-0014`, `§4.2`, `§4.6`, `D-003`, `H3`, `H6`).

The source that speaks XML, and the one whose dates are deliberately not dates. Most of
the weight here is on what the wrapper must *not* do: not reformat `DD-MM-YYYY` on the
way out, not expand `pol_status` from a letter, not turn a money `DECIMAL` into a float.
Each of those would be a helpful-looking change that erases the conflict `§11` exists to
resolve, at the layer built to expose it.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from common.vocabulary import AttributeType, DateFormat, PlateFormat, StorageEngine, WireFormat
from sources.generator import (
    FIXTURE_CANCELLED_ONLY,
    FIXTURE_NEVER_INSURED,
    FIXTURE_OVERLAPPING_POLICIES,
    Plate,
)
from sources.insurance.load import load_app as load_insurance
from sources.insurance.store import connect
from sources.provision import provision
from sources.settings import load_settings
from wrappers.framework import create_app
from wrappers.insurance import DESCRIPTOR, RELATION_COLUMNS, InsuranceSource

APP_ROOT = Path(__file__).resolve().parents[2]
WRAPPER_MODULE = APP_ROOT / "src" / "wrappers" / "insurance.py"
OTHER_SOURCES = ("anpr", "rto", "theft", "morth")
DMY = re.compile(r"^\d{2}-\d{2}-\d{4}$")
POL_STATUS = frozenset({"A", "L", "C", "X"})


@pytest.fixture(scope="module")
def seeded() -> Any:
    provision(APP_ROOT)
    load_insurance(APP_ROOT)
    return load_settings(APP_ROOT)


@pytest.fixture(scope="module")
def source(seeded: Any) -> InsuranceSource:
    return InsuranceSource(APP_ROOT, seeded)


@pytest.fixture(scope="module")
def client(source: InsuranceSource) -> TestClient:
    """The real wire format for this source (`D-003`)."""
    return TestClient(create_app(source, WireFormat.XML))


@pytest.fixture(scope="module")
def json_client(source: InsuranceSource) -> TestClient:
    """Same source, JSON — used where a test is about data rather than serialization."""
    return TestClient(create_app(source, WireFormat.JSON))


def payload(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return json.loads(response.text)["payload"]


def xml_root(response: Any) -> ElementTree.Element:
    assert response.status_code == 200, response.text
    return ElementTree.fromstring(response.text)


def test_this_source_answers_xml(client: TestClient) -> None:
    """`D-003` — five identical JSON calls would demonstrate nothing about rubric item 7."""
    response = client.get("/descriptor")
    assert "xml" in response.headers["content-type"]
    root = xml_root(response)
    assert root.tag == "response"
    assert root.attrib["source_id"] == "insurance"
    assert DESCRIPTOR.wire_format is WireFormat.XML


def test_a_query_answers_well_formed_xml_rows(client: TestClient) -> None:
    root = xml_root(
        client.get(
            "/query",
            params={
                "relation": "policy",
                "vehicle_regn": Plate(FIXTURE_OVERLAPPING_POLICIES).compact,
            },
        )
    )
    rows = root.findall(".//rows/item")
    assert len(rows) >= 2, "the overlapping-policies fixture holds two live policies"
    for row in rows:
        assert row.findtext("policy_no")
        assert row.findtext("vehicle_regn") == Plate(FIXTURE_OVERLAPPING_POLICIES).compact


def test_the_dates_reach_the_wire_as_dd_dash_mm_dash_yyyy(client: TestClient) -> None:
    """`H3` — the serializer must not helpfully reformat them (`SETU-0014` step 4)."""
    root = xml_root(client.get("/query?relation=policy"))
    starts = [node.text for node in root.findall(".//rows/item/start_dt")]
    ends = [node.text for node in root.findall(".//rows/item/end_dt")]
    assert starts and ends
    for value in starts[:50] + ends[:50]:
        assert value is not None
        assert DMY.fullmatch(value), value
        assert value[2] == "-" and value[5] == "-"
        # An ISO date would mean something reformatted them on the way out.
        assert not re.fullmatch(r"^\d{4}-\d{2}-\d{2}$", value)


def test_the_descriptor_declares_the_dates_as_text_with_a_format() -> None:
    """`§11.2` parses against a format it was told, never one it inferred."""
    policy = DESCRIPTOR.relation("policy")
    for name in ("start_dt", "end_dt"):
        attribute = next(a for a in policy.attributes if a.name == name)
        assert attribute.declared_type is AttributeType.STRING
        assert attribute.date_format is DateFormat.DMY_DASH
        assert attribute.nullable is False


def test_pol_status_stays_a_single_opaque_letter(json_client: TestClient) -> None:
    """`H6` — `§11.3` maps vocabularies with a recorded rule; a wrapper would map it with none."""
    rows = payload(json_client.get("/query?relation=policy"))["rows"]
    statuses = {row["pol_status"] for row in rows}
    assert statuses
    assert statuses <= POL_STATUS
    for status in statuses:
        assert len(status) == 1, f"{status!r} has been expanded somewhere"


def test_the_cancelled_fixture_is_cancelled_not_expired(json_client: TestClient) -> None:
    """`NOT_COVERED` and `EXPIRED` are different verdicts (`§6.2`)."""
    rows = payload(
        json_client.get(
            "/query",
            params={"relation": "policy", "vehicle_regn": Plate(FIXTURE_CANCELLED_ONLY).compact},
        )
    )["rows"]
    assert rows
    assert {row["pol_status"] for row in rows} == {"C"}


def test_a_never_insured_vehicle_is_answered_not_silent(json_client: TestClient) -> None:
    """`H10` — this absence is what `UNINSURED` is made of, and it is an answer."""
    answer = payload(
        json_client.get(
            "/query",
            params={"relation": "policy", "vehicle_regn": Plate(FIXTURE_NEVER_INSURED).compact},
        )
    )
    assert answer["matched_row_count"] == 0
    assert answer["rows"] == []


def test_the_plate_format_is_compact_and_another_spelling_finds_nothing(
    json_client: TestClient,
) -> None:
    assert DESCRIPTOR.shared_key.plate_format is PlateFormat.COMPACT_UPPER
    assert DESCRIPTOR.shared_key.attribute == "vehicle_regn"
    plate = Plate(FIXTURE_OVERLAPPING_POLICIES)
    hit = payload(
        json_client.get(
            "/query", params={"relation": "policy", "vehicle_regn": plate.compact}
        )
    )
    assert hit["matched_row_count"] >= 2
    # Separators distinguish. Case does NOT, on this engine: the tables collate
    # utf8mb4_uca1400_ai_ci, so `= 'zz0aaa0010'` matches the stored uppercase value —
    # where the same predicate against rto (PostgreSQL) or theft (SQLite) would miss.
    # Left as it is on purpose: the wrapper speaks for the source as it is (§4.7), and a
    # forced BINARY comparison would make it answer differently from the database.
    for wrong in (plate.spaced, plate.hyphenated):
        miss = payload(
            json_client.get("/query", params={"relation": "policy", "vehicle_regn": wrong})
        )
        assert miss["matched_row_count"] == 0, wrong


def test_this_engine_compares_case_insensitively_and_that_is_recorded(
    json_client: TestClient,
) -> None:
    """A per-engine difference a cross-source test must not be built on.

    It changes no answer on the ordinary path — `§10.2` inverts through the declared
    COMPACT_UPPER format and never sends the wrong case — but a later test that showed
    "this source rejects another's spelling" using case alone would pass on `rto` and
    `theft` and silently prove nothing here.
    """
    plate = Plate(FIXTURE_OVERLAPPING_POLICIES)
    lowered = payload(
        json_client.get("/query", params={"relation": "policy", "vehicle_regn": plate.lower})
    )
    assert lowered["matched_row_count"] >= 2, (
        "expected MariaDB's case-insensitive collation; if this now misses, the collation "
        "changed and the note in wrappers/insurance.py is stale"
    )


def test_a_money_decimal_is_not_quietly_turned_into_a_float(json_client: TestClient) -> None:
    """`premium_inr` is DECIMAL(10,2); a binary float is a silent precision change."""
    rows = payload(json_client.get("/query?relation=policy"))["rows"]
    premiums = [row["premium_inr"] for row in rows if row["premium_inr"] is not None]
    assert premiums
    for premium in premiums[:20]:
        assert isinstance(premium, str), "a Decimal must not arrive as a float"
        assert re.fullmatch(r"-?\d+\.\d{2}", premium), premium


def test_a_null_is_distinguishable_from_an_empty_string_in_xml(client: TestClient) -> None:
    """XML can say NULL; `<x/>` and `<x></x>` both parse as empty text, so it says so."""
    root = xml_root(client.get("/query?relation=claim"))
    rows = root.findall(".//rows/item")
    assert rows
    # Whether or not this corpus has a null here, the mechanism must be the attribute.
    for row in rows[:5]:
        for child in row:
            if child.get("null") == "true":
                assert child.text is None
                break


def test_the_profile_shows_this_source_s_plate_length(source: InsuranceSource) -> None:
    """`§4.6` in the length histogram: compact is ten where `rto` is thirteen."""
    regn = next(
        p
        for p in source.profile().attributes
        if p.relation == "policy" and p.attribute == "vehicle_regn"
    )
    assert set(regn.length_histogram) == {10}
    assert regn.alphabet.other == 0.0, "compact carries no separators"
    assert regn.alphabet.whitespace == 0.0
    # Many policies over fewer vehicles: this column is NOT a key here, unlike in rto.
    assert regn.distinct_count < regn.row_count


def test_health_names_the_engine_and_the_database_this_wrapper_owns(
    client: TestClient, seeded: Any
) -> None:
    """`/health` is JSON even here (`D-024`) — its consumers are operator tools."""
    response = client.get("/health")
    assert "json" in response.headers["content-type"]
    body = json.loads(response.text)
    assert body["source_id"] == "insurance"
    assert body["engine"] == StorageEngine.MARIADB.value
    assert body["database"] == seeded.insurance_database
    assert "rto" not in body["database"]
    counts = {c["relation"]: c["row_count"] for c in body["row_counts"]}
    assert set(counts) == set(RELATION_COLUMNS)
    assert counts["policy"] > 0


def test_health_row_counts_are_the_live_ones(client: TestClient, seeded: Any) -> None:
    counts = {
        c["relation"]: c["row_count"]
        for c in json.loads(client.get("/health").text)["row_counts"]
    }
    conn = connect(seeded)
    try:
        with conn.cursor() as cur:
            for relation, reported in counts.items():
                cur.execute(f"SELECT COUNT(*) AS n FROM {relation}")
                row = cur.fetchone()
                assert row is not None
                assert reported == int(row["n"]), relation
    finally:
        conn.close()


def test_candidates_is_not_supported_and_the_error_is_xml(client: TestClient) -> None:
    """A source with no row for an uninsured vehicle cannot block for `§12` (`D-012`)."""
    response = client.get("/candidates?plate_length=10&state_code=ZZ")
    assert response.status_code == 501
    assert "xml" in response.headers["content-type"]
    assert DESCRIPTOR.serves_candidates is False
    error = ElementTree.fromstring(response.text).find("error")
    assert error is not None
    assert error.get("code") == "NOT_SUPPORTED"


def test_a_rejected_predicate_is_reported_in_xml(client: TestClient) -> None:
    response = client.get("/query?relation=policy&vehicle_regnn=X")
    assert response.status_code == 400
    error = ElementTree.fromstring(response.text).find("error")
    assert error is not None
    assert error.text is not None
    assert "vehicle_regn" in error.text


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
            assert not name.startswith(f"sources.{other}"), f"insurance wrapper imports {name}"
            assert not name.startswith(f"wrappers.{other}"), f"insurance wrapper imports {name}"
        assert "psycopg" not in name
        assert "sqlite3" not in name
