"""The `rto` wrapper (`SETU-0015`, `§4.3`, `§4.6`, `§4.7`, `§12.1`, `D-012`, `D-025`).

`rto` is the identity anchor and the only source that serves `GET /candidates`. That
operation is what makes `§12.1`'s two-stage resolution possible at all, so most of the
weight here is on it: that it blocks in the canonical length rather than this source's
own, that its cap is the wrapper's, and that its cap is large enough for the block to be
usable against a corpus drawn from one reserved state (`D-025`).
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from common.vocabulary import AttributeType, DateFormat, PlateFormat, StorageEngine, WireFormat
from sources.generator import (
    FIXTURE_OCR_CORRUPTED,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    FIXTURE_SIGHTED_NOT_IN_RTO,
    Plate,
)
from sources.provision import provision
from sources.rto.load import load_app as load_rto
from sources.rto.store import connect
from sources.settings import load_settings
from wrappers.framework import create_app
from wrappers.rto import DESCRIPTOR, K_CAP, RELATION_COLUMNS, RtoSource

APP_ROOT = Path(__file__).resolve().parents[2]
WRAPPER_MODULE = APP_ROOT / "src" / "wrappers" / "rto.py"
OTHER_SOURCES = ("anpr", "insurance", "theft", "morth")
CANON_LENGTH = 10


@pytest.fixture(scope="module")
def seeded() -> Any:
    provision(APP_ROOT)
    load_rto(APP_ROOT)
    return load_settings(APP_ROOT)


@pytest.fixture(scope="module")
def source(seeded: Any) -> RtoSource:
    return RtoSource(APP_ROOT, seeded)


@pytest.fixture(scope="module")
def client(source: RtoSource) -> TestClient:
    return TestClient(create_app(source, WireFormat.JSON))


def payload(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return json.loads(response.text)["payload"]


def health_body(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return json.loads(response.text)


def test_the_descriptor_matches_the_live_schema(client: TestClient, seeded: Any) -> None:
    described = payload(client.get("/descriptor"))
    assert {r["name"] for r in described["relations"]} == set(RELATION_COLUMNS)
    conn = connect(seeded)
    try:
        with conn.cursor() as cur:
            for relation in described["relations"]:
                cur.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position",
                    (relation["name"],),
                )
                live = [str(row["column_name"]) for row in cur.fetchall()]
                assert [a["name"] for a in relation["attributes"]] == live, relation["name"]
    finally:
        conn.close()


def test_the_declared_plate_format_is_the_one_the_loader_writes() -> None:
    assert DESCRIPTOR.shared_key.plate_format is PlateFormat.HYPHENATED_UPPER
    assert DESCRIPTOR.shared_key.attribute == "registration_mark"
    # `D-004`'s lossy-mediation check reads the anchor from all three.
    assert set(DESCRIPTOR.shared_key.relations) == {
        "registration",
        "fitness",
        "hypothecation",
    }


def test_this_is_the_only_multi_relation_source_and_its_keys_are_declared() -> None:
    """`Ssim` (`C§4.7`) needs a real tree, not one flat table."""
    foreign = [
        (relation.name, attribute.name, attribute.references)
        for relation in DESCRIPTOR.relations
        for attribute in relation.attributes
        if attribute.is_foreign_key
    ]
    assert len(DESCRIPTOR.relations) == 5, "four Part A relations plus ownership_transfer"
    targets = {(r, a, ref.relation) for r, a, ref in foreign if ref is not None}
    assert ("registration", "owner_id", "owner") in targets
    assert ("fitness", "registration_mark", "registration") in targets
    assert ("hypothecation", "registration_mark", "registration") in targets
    assert {
        ("ownership_transfer", "registration_mark", "registration"),
        ("ownership_transfer", "from_owner_id", "owner"),
        ("ownership_transfer", "to_owner_id", "owner"),
    } <= targets


def test_registered_on_is_declared_a_typed_date(client: TestClient) -> None:
    """`H3` — the only typed date in the federation, and declared, never inferred."""
    registration = DESCRIPTOR.relation("registration")
    registered_on = next(a for a in registration.attributes if a.name == "registered_on")
    assert registered_on.declared_type is AttributeType.DATE
    assert registered_on.date_format is DateFormat.ISO_DATE
    rows = payload(client.get("/query?relation=registration"))["rows"]
    assert rows
    for row in rows[:20]:
        assert len(row["registered_on"]) == 10
        assert row["registered_on"][4] == "-"


def test_owner_full_name_stays_one_column(client: TestClient) -> None:
    """`H4` — `morth` splits the same person in two. `§9.7` resolves it."""
    owner = DESCRIPTOR.relation("owner")
    assert "owner_full_name" in owner.attribute_names
    assert "first_name" not in owner.attribute_names
    assert "last_name" not in owner.attribute_names


def test_a_predicate_in_this_source_s_spelling_finds_the_vehicle(client: TestClient) -> None:
    mark = Plate(FIXTURE_SCRAPPED_STILL_SIGHTED).hyphenated
    answer = payload(
        client.get("/query", params={"relation": "registration", "registration_mark": mark})
    )
    assert answer["matched_row_count"] == 1
    assert answer["rows"][0]["registration_mark"] == mark


def test_another_source_s_spelling_of_the_same_plate_finds_nothing(client: TestClient) -> None:
    plate = Plate(FIXTURE_SCRAPPED_STILL_SIGHTED)
    for wrong in (plate.compact, plate.spaced, plate.lower):
        answer = payload(
            client.get("/query", params={"relation": "registration", "registration_mark": wrong})
        )
        assert answer["matched_row_count"] == 0, wrong


def test_a_boolean_predicate_is_coerced_against_the_declared_type(client: TestClient) -> None:
    """`hp_active` is a real BOOLEAN here; `insurance.pol_status` is an opaque letter."""
    active = payload(client.get("/query?relation=hypothecation&hp_active=true"))
    inactive = payload(client.get("/query?relation=hypothecation&hp_active=false"))
    assert active["matched_row_count"] > 0
    assert inactive["matched_row_count"] > 0
    assert all(row["hp_active"] is True for row in active["rows"])
    assert all(row["hp_active"] is False for row in inactive["rows"])


def test_a_date_range_is_pushed_into_the_typed_column(client: TestClient) -> None:
    answer = payload(
        client.get("/query?relation=registration&registered_on=range:2020-01-01..2020-12-31")
    )
    assert answer["matched_row_count"] > 0
    for row in answer["rows"]:
        assert row["registered_on"].startswith("2020-")


# ── §12.1 stage 1: /candidates, which only this source serves ───────────────────


def test_this_is_the_source_that_serves_candidates(client: TestClient) -> None:
    """`D-012` — without this, no damaged plate ever reaches the resolver."""
    assert DESCRIPTOR.serves_candidates is True
    response = client.get(f"/candidates?plate_length={CANON_LENGTH}&state_code=ZZ")
    assert response.status_code == 200
    body = payload(response)
    assert body["candidates"]
    assert body["k_cap"] == K_CAP


def test_candidates_blocks_on_the_canonical_length_not_this_source_s(
    client: TestClient,
) -> None:
    """`D-025`. Marks are stored hyphenated at 13; the canonical form is 10.

    Asking for 13 — this source's own stored length — must find nothing, because the
    contract counts the canonical form. If this ever passes for 13, the resolver is
    measuring edit distance between a spaced string and a hyphenated one.
    """
    ten = payload(client.get(f"/candidates?plate_length={CANON_LENGTH}&state_code=ZZ"))
    thirteen = payload(client.get("/candidates?plate_length=13&state_code=ZZ"))
    assert ten["candidates"]
    assert thirteen["candidates"] == []
    for candidate in ten["candidates"][:5]:
        assert len(candidate) == 13, "returned in this source's own spelling (§4.7)"
        assert candidate.count("-") == 3
        assert len(candidate.replace("-", "")) == CANON_LENGTH


def test_candidates_returns_identity_values_and_nothing_else(client: TestClient) -> None:
    body = payload(client.get(f"/candidates?plate_length={CANON_LENGTH}&state_code=ZZ"))
    assert set(body) == {"candidates", "k_cap", "truncated"}
    assert all(isinstance(value, str) for value in body["candidates"])


def test_the_ocr_fixture_is_reachable_through_the_block(client: TestClient) -> None:
    """The whole point: the damaged plate's true vehicle must be in the candidate set."""
    body = payload(client.get(f"/candidates?plate_length={CANON_LENGTH}&state_code=ZZ"))
    assert Plate(FIXTURE_OCR_CORRUPTED).hyphenated in body["candidates"]


def test_the_cap_is_above_the_registry_so_the_block_is_usable(client: TestClient) -> None:
    """`D-025` — the coupling that would otherwise fail silently.

    `§6.4` puts every plate in one reserved state and every canonical plate at ten
    characters, so this block selects nearly the whole registry. A cap below that
    truncates on every request, `§12.1` reads a truncated set as `AMBIGUOUS`, and every
    OCR-damaged plate resolves to `AMBIGUOUS` — which looks exactly like a resolver bug.
    """
    body = payload(client.get(f"/candidates?plate_length={CANON_LENGTH}&state_code=ZZ"))
    assert body["truncated"] is False, (
        f"the block truncated at {K_CAP}: the registry has outgrown the cap, and every "
        f"damaged plate now resolves AMBIGUOUS (D-025)"
    )
    assert len(body["candidates"]) <= K_CAP
    assert len(body["candidates"]) < K_CAP, "no headroom left before truncation begins"


def test_an_unknown_state_code_blocks_to_nothing(client: TestClient) -> None:
    body = payload(client.get(f"/candidates?plate_length={CANON_LENGTH}&state_code=XY"))
    assert body["candidates"] == []
    assert body["truncated"] is False


def test_candidates_takes_no_other_parameter(client: TestClient) -> None:
    """The cap is the wrapper's, not the caller's (`D-012`)."""
    response = client.get(f"/candidates?plate_length={CANON_LENGTH}&state_code=ZZ&k=9999")
    assert response.status_code == 400


# ── coverage, health, isolation ─────────────────────────────────────────────────


def test_a_vehicle_absent_from_this_source_stays_absent(client: TestClient) -> None:
    """`H10` — and it is answered, not silent."""
    answer = payload(
        client.get(
            "/query",
            params={
                "relation": "registration",
                "registration_mark": Plate(FIXTURE_SIGHTED_NOT_IN_RTO).hyphenated,
            },
        )
    )
    assert answer["matched_row_count"] == 0
    assert answer["rows"] == []


def test_the_profile_is_computed_from_the_live_database(source: RtoSource) -> None:
    profile = source.profile()
    mark = next(
        p
        for p in profile.attributes
        if p.relation == "registration" and p.attribute == "registration_mark"
    )
    # Hyphenated at thirteen — anpr profiles at thirteen too but with whitespace, and
    # insurance at ten. The histogram is how §4.6 shows up without a value leaving.
    assert set(mark.length_histogram) == {13}
    assert mark.alphabet.other > 0.0, "the hyphens must show in the alphabet"
    assert mark.alphabet.whitespace == 0.0
    assert mark.distinct_count == mark.row_count, "the anchor is a key"


def test_health_names_the_engine_and_the_database_this_wrapper_owns(
    client: TestClient, seeded: Any
) -> None:
    body = health_body(client.get("/health"))
    assert body["source_id"] == "rto"
    assert body["engine"] == StorageEngine.POSTGRESQL.value
    assert body["database"] == seeded.rto_database
    assert "insurance" not in body["database"]
    counts = {c["relation"]: c["row_count"] for c in body["row_counts"]}
    assert set(counts) == set(RELATION_COLUMNS)
    assert counts["registration"] > 0


def test_health_row_counts_are_the_live_ones(client: TestClient, seeded: Any) -> None:
    counts = {
        c["relation"]: c["row_count"] for c in health_body(client.get("/health"))["row_counts"]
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
            assert not name.startswith(f"sources.{other}"), f"rto wrapper imports {name}"
            assert not name.startswith(f"wrappers.{other}"), f"rto wrapper imports {name}"
        assert "pymysql" not in name
        assert "sqlite3" not in name


def test_part_b_snapshot_covers_the_matching_relations(source: RtoSource) -> None:
    snapshot = source.records()
    assert snapshot.complete
    assert {row.relation for row in snapshot.records} == {
        "owner", "registration", "fitness", "hypothecation",
    }
    assert "ownership_transfer" in {relation.name for relation in source.descriptor().relations}
    assert any(
        row.values.get("registration_mark") == Plate(FIXTURE_SCRAPPED_STILL_SIGHTED).hyphenated
        for row in snapshot.records
        if row.relation == "registration"
    )
    partial = source.records(cap=1)
    assert not partial.complete and partial.reason == "row_cap" and partial.rows_returned == 1
