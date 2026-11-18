"""`GET /context` on a wrapper: the HTTP contract, in every wire format (`D-003`, `§14.2`).

The four federated data operations speak each source's own format — JSON, XML or CSV. The
context operation nests rows, edges and entities, which a CSV body cannot carry, so it is JSON
on every wrapper (like `/health`). A refusal is a status code and a JSON message, never an
empty context.
"""

from __future__ import annotations

import json

import pytest
from corpus_fleet import Fleet

from sources.generator import FIXTURE_STOLEN_UNRECOVERED

KEYS = {
    "anpr": "ZZ 0A AA 0005",
    "insurance": "ZZ0AAA0005",
    "rto": "ZZ-0A-AA-0005",
    "theft": "zz0aaa0005",
    "morth": "ZZ0AAA0005",
}


def test_the_fixture_is_the_one_these_keys_spell() -> None:
    assert FIXTURE_STOLEN_UNRECOVERED == "ZZ0AAA0005"


@pytest.mark.parametrize("source_id", sorted(KEYS))
def test_context_is_json_whatever_the_sources_wire_format(fleet: Fleet, source_id: str) -> None:
    response = fleet.apps[source_id].get("/context", params={"key": KEYS[source_id]})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    body = json.loads(response.text)
    assert body["source_id"] == source_id
    assert body["seed_count"] >= 1
    assert body["schema_version"] == fleet.sources[source_id].descriptor().schema_version
    assert response.headers["x-setu-source-id"]


def test_a_csv_source_still_serves_its_data_as_csv(fleet: Fleet) -> None:
    """The context operation being JSON must not change a source's own wire format."""
    response = fleet.apps["theft"].get(
        "/query", params=[("relation", "theft_report"), ("veh_reg_num", "zz0aaa0005")]
    )
    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]


def test_repeated_terms_and_keys_are_accepted(fleet: Fleet) -> None:
    response = fleet.apps["rto"].get(
        "/context",
        params=[
            ("key", KEYS["rto"]),
            ("key", "ZZ-0A-AA-0012"),
            ("term", "owner"),
            ("term", "fuel"),
        ],
    )
    assert response.status_code == 200
    assert json.loads(response.text)["seed_count"] >= 2


def test_a_request_with_no_seed_is_refused(fleet: Fleet) -> None:
    response = fleet.apps["theft"].get("/context")
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "BAD_REQUEST"
    assert "key or a term" in body["message"]


@pytest.mark.parametrize(
    "params",
    [
        [("key", "x"), ("hops", "9")],
        [("key", "x"), ("hops", "two")],
        [("key", "x"), ("cap", "0")],
        [("key", "x"), ("floor", "1.5")],
        [("key", "x"), ("hops", "1"), ("hops", "2")],
    ],
)
def test_bounds_outside_the_contract_are_a_bad_request(
    fleet: Fleet, params: list[tuple[str, str]]
) -> None:
    response = fleet.apps["theft"].get("/context", params=params)
    assert response.status_code == 400
    assert response.json()["code"] == "BAD_REQUEST"


def test_an_unknown_parameter_is_refused_by_name(fleet: Fleet) -> None:
    response = fleet.apps["theft"].get("/context", params={"key": "x", "sql": "select 1"})
    assert response.status_code == 400
    assert "sql" in response.json()["message"]


def test_a_stopped_store_is_a_503_never_an_empty_context(fleet: Fleet) -> None:
    fleet.sources["insurance"].down = True
    response = fleet.apps["insurance"].get("/context", params={"key": KEYS["insurance"]})
    assert response.status_code == 503
    assert response.json()["code"] == "SOURCE_UNAVAILABLE"


def test_an_unknown_plate_is_a_200_with_zero_seeds(fleet: Fleet) -> None:
    response = fleet.apps["morth"].get("/context", params={"key": "ZZ9ZZZ9999"})
    assert response.status_code == 200
    assert response.json()["seed_count"] == 0


def test_the_response_validates_against_the_contract(fleet: Fleet) -> None:
    from common.context import ContextResponse

    for source_id, key in KEYS.items():
        parsed = ContextResponse.model_validate_json(
            fleet.apps[source_id].get("/context", params={"key": key}).text
        )
        assert parsed.items, source_id
        assert all(item.score <= 1.0 for item in parsed.items)
