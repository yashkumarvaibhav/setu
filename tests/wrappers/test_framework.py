"""The wrapper framework (`SETU-0012`, `§4.7`, `§10.4`, `§16`, `D-003`, `D-012`).

Run against a fake in-memory source, so a failure here is a framework bug and never a
wrapper bug. The five real wrappers are `SETU-0013`..`SETU-0017`.

The assertions that carry this task are the refusals. A bounded query surface is only
bounded if the things outside the bound are rejected loudly — a request that is silently
ignored returns rows that look right, and a source that cannot answer must not be
reported as a source that answered nothing (`§14.2`).
"""

from __future__ import annotations

import csv
import io
import json
from typing import Any
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from common.vocabulary import WireFormat
from conftest import K_CAP, SCHEMA_VERSION, SOURCE_ID, FakeSource
from wrappers.framework import (
    CODE_BAD_REQUEST,
    CODE_NOT_SUPPORTED,
    CODE_SOURCE_UNAVAILABLE,
    HEADER_K_CAP,
    HEADER_MATCHED_ROWS,
    HEADER_TRUNCATED,
    create_app,
)
from wrappers.serialize import (
    HEADER_SCHEMA_VERSION,
    HEADER_SERVER_TIME,
    HEADER_SOURCE_ID,
)

ALL_FORMATS = (WireFormat.JSON, WireFormat.XML, WireFormat.CSV)
CANDIDATES = "/candidates?plate_length=13&state_code=ZZ"
OPERATIONS = (
    "/descriptor",
    "/profile",
    "/query?relation=sighting",
    CANDIDATES,
    "/health",
)


def client(wire_format: WireFormat = WireFormat.JSON, **kwargs: Any) -> TestClient:
    return TestClient(create_app(FakeSource(**kwargs), wire_format))


def json_payload(response: Any) -> Any:
    return json.loads(response.text)["payload"]


def health_body(response: Any) -> Any:
    """`/health` is a bare HealthResponse, not an envelope (`D-024`)."""
    return json.loads(response.text)


def csv_rows(response: Any) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(response.text)))


# ── the four operations, in all three serializations ────────────────────────────


@pytest.mark.parametrize("wire_format", ALL_FORMATS)
@pytest.mark.parametrize("path", OPERATIONS)
def test_every_operation_answers_in_every_format(wire_format: WireFormat, path: str) -> None:
    response = client(wire_format).get(path)
    assert response.status_code == 200, response.text
    assert response.text.strip(), f"{path} in {wire_format} returned an empty body"


@pytest.mark.parametrize("wire_format", ALL_FORMATS)
@pytest.mark.parametrize("path", OPERATIONS)
def test_every_response_carries_source_schema_and_time(
    wire_format: WireFormat, path: str
) -> None:
    """`§15` attributes values to a source; `§16.3` diffs the version; `§14` needs the clock."""
    response = client(wire_format).get(path)
    assert response.headers[HEADER_SOURCE_ID] == SOURCE_ID
    assert response.headers[HEADER_SCHEMA_VERSION] == SCHEMA_VERSION
    assert response.headers[HEADER_SERVER_TIME]


def test_json_and_xml_also_carry_the_envelope_in_the_body() -> None:
    body = json.loads(client(WireFormat.JSON).get("/descriptor").text)
    assert body["source_id"] == SOURCE_ID
    assert body["schema_version"] == SCHEMA_VERSION
    root = ElementTree.fromstring(client(WireFormat.XML).get("/descriptor").text)
    assert root.attrib["source_id"] == SOURCE_ID
    assert root.attrib["schema_version"] == SCHEMA_VERSION


def test_the_media_type_matches_the_declared_wire_format() -> None:
    assert "json" in client(WireFormat.JSON).get("/descriptor").headers["content-type"]
    assert "xml" in client(WireFormat.XML).get("/descriptor").headers["content-type"]
    assert "csv" in client(WireFormat.CSV).get("/descriptor").headers["content-type"]


@pytest.mark.parametrize("wire_format", ALL_FORMATS)
def test_health_is_always_json_whatever_the_source_speaks(wire_format: WireFormat) -> None:
    """`D-024` — its consumers are operator tools that must read all five the same way.

    A fleet monitor that has to parse three formats is a monitor that fails when things
    are already failing, and `bin/check`'s assertion that a wrapper owns the store it is
    supposed to own is exactly the check you need working then.
    """
    response = client(wire_format).get("/health")
    assert "json" in response.headers["content-type"]
    body = health_body(response)
    # Bare, not enveloped: HealthResponse already carries all three envelope fields.
    assert body["source_id"] == SOURCE_ID
    assert body["schema_version"] == SCHEMA_VERSION
    assert body["server_time"]
    assert "payload" not in body
    # The headers still go out, so nothing that reads them has to special-case /health.
    assert response.headers[HEADER_SOURCE_ID] == SOURCE_ID


# ── H9: CSV is untyped text ─────────────────────────────────────────────────────


def test_csv_emits_a_header_row_and_untyped_text() -> None:
    """`H9` — `§11.4` coercion needs something real to coerce."""
    response = client(WireFormat.CSV).get("/query?relation=sighting")
    lines = response.text.splitlines()
    assert lines[0].split(",")[:2] == ["tag", "camera"]
    rows = csv_rows(response)
    assert len(rows) == 3
    for row in rows:
        for value in row.values():
            assert isinstance(value, str)
    # The float, the int and the boolean all arrive as text — nothing is pre-typed.
    assert rows[0]["speed"] == "41.5"
    assert rows[0]["lane"] == "1"
    assert rows[0]["flagged"] == "true"


def test_json_preserves_the_types_csv_flattens() -> None:
    """The same source, the same query, two formats — the difference is the point."""
    rows = json_payload(client(WireFormat.JSON).get("/query?relation=sighting"))["rows"]
    assert rows[0]["speed"] == 41.5
    assert rows[0]["lane"] == 1
    assert rows[0]["flagged"] is True


def test_csv_null_and_xml_null_are_distinguishable_where_the_format_allows_it() -> None:
    """`note` is NULL in row 1. XML can say so; CSV cannot, and `§11.4` resolves it."""
    root = ElementTree.fromstring(client(WireFormat.XML).get("/query?relation=sighting").text)
    notes = root.findall(".//rows/item/note")
    assert notes[0].get("null") == "true"
    assert notes[1].text == "clear"
    assert csv_rows(client(WireFormat.CSV).get("/query?relation=sighting"))[0]["note"] == ""


# ── §10.4: the bound is a bound ─────────────────────────────────────────────────


def test_equality_membership_and_range_all_work() -> None:
    c = client()
    one = json_payload(c.get("/query?relation=sighting&camera=C2"))
    assert [r["tag"] for r in one["rows"]] == ["ZZ 0A AA 0003"]
    many = json_payload(c.get("/query?relation=sighting&lane=in:1"))
    assert len(many["rows"]) == 2
    ranged = json_payload(c.get("/query?relation=sighting&speed=range:50..90"))
    assert [r["speed"] for r in ranged["rows"]] == [62.0, 88.25]


def test_a_range_honours_its_inclusivity_brackets() -> None:
    c = client()
    inclusive = json_payload(c.get("/query?relation=sighting&speed=range:[41.5..62.0]"))
    exclusive = json_payload(c.get("/query?relation=sighting&speed=range:(41.5..62.0)"))
    assert [r["speed"] for r in inclusive["rows"]] == [41.5, 62.0]
    assert exclusive["rows"] == []


def test_a_date_range_stays_a_string_for_the_source_to_compare() -> None:
    """`§11.2` — the mediator converts on the way down; the wrapper does not re-decide."""
    rows = json_payload(
        client().get("/query?relation=sighting&seen_on=range:2026-09-02..2026-09-30")
    )
    assert [r["seen_on"] for r in rows["rows"]] == ["2026-09-05", "2026-09-09"]


def test_an_unknown_parameter_is_rejected_and_never_ignored() -> None:
    """Ignoring a typo returns every row, which is not obviously wrong to a reader."""
    response = client().get("/query?relation=sighting&camerra=C2")
    assert response.status_code == 400
    body = json.loads(response.text)
    assert body["error"]["code"] == CODE_BAD_REQUEST
    assert "camerra" in body["error"]["message"]
    assert "camera" in body["error"]["message"], "the message must name what IS declared"


def test_an_unsupported_operator_is_rejected_naming_the_vocabulary() -> None:
    """`D-012` — no LIKE, on purpose. `/candidates` is the answer to what LIKE was for."""
    response = client().get("/query?relation=sighting&tag=like:ZZ0A%")
    assert response.status_code == 400
    message = json.loads(response.text)["error"]["message"]
    assert "like" in message
    assert "in:" in message and "range:" in message
    assert "candidates" in message


def test_a_repeated_parameter_is_rejected_rather_than_last_one_wins() -> None:
    response = client().get("/query?relation=sighting&camera=C1&camera=C2")
    assert response.status_code == 400
    assert "One restriction per attribute" in json.loads(response.text)["error"]["message"]


def test_a_literal_that_is_not_the_declared_type_is_rejected() -> None:
    response = client().get("/query?relation=sighting&lane=left")
    assert response.status_code == 400
    assert "integer" in json.loads(response.text)["error"]["message"]


def test_an_unknown_relation_is_rejected_naming_the_declared_ones() -> None:
    response = client().get("/query?relation=policy")
    assert response.status_code == 400
    message = json.loads(response.text)["error"]["message"]
    assert "sighting" in message and "camera" in message


def test_there_is_no_parameter_through_which_sql_reaches_the_source() -> None:
    """`sql`, `where` and friends are not attributes, so they are rejected as parameters."""
    c = client()
    for attempt in (
        "/query?relation=sighting&sql=SELECT+1",
        "/query?relation=sighting;DROP+TABLE+sighting",
        "/query?relation=sighting&where=1=1",
        "/query?sql=SELECT+*+FROM+sighting",
        "/query?relation=sighting&sighting.tag=x",
    ):
        response = c.get(attempt)
        assert response.status_code in (400, 404), f"{attempt} -> {response.status_code}"
    # The store is untouched, and the ordinary query still works.
    assert len(json_payload(c.get("/query?relation=sighting"))["rows"]) == 3


def test_sql_shaped_text_in_a_value_is_a_value_and_never_syntax() -> None:
    """The stronger property, and the reason there is no blocklist here.

    ``tag=eq:';DROP TABLE sighting;--`` is a perfectly legitimate request: it asks
    whether any row's tag equals that string. The right answer is 200 with no rows.
    Rejecting it because the text looks like SQL would be a blocklist — the weak
    defence, and one that also refuses honest values. The real guarantee is structural:
    the parser's output is a closed enum and a pydantic model, so a value has nowhere to
    become syntax on the way down. (An earlier version of the test above expected a 400
    here, which would have made a blocklist look required.)
    """
    c = client()
    for injection in (
        "';DROP TABLE sighting;--",
        "' OR '1'='1",
        "1; DELETE FROM sighting",
    ):
        answer = json_payload(c.get("/query", params={"relation": "sighting", "note": injection}))
        assert answer["rows"] == []
        assert answer["matched_row_count"] == 0
    assert len(json_payload(c.get("/query?relation=sighting"))["rows"]) == 3


# ── completeness is evidence (§16.2) ────────────────────────────────────────────


def test_a_truncated_result_says_so_in_every_format() -> None:
    for wire_format in ALL_FORMATS:
        response = client(wire_format, row_cap=1).get("/query?relation=sighting")
        assert response.headers[HEADER_TRUNCATED] == "true"
        assert response.headers[HEADER_MATCHED_ROWS] == "3"


def test_an_untruncated_result_says_that_too() -> None:
    response = client().get("/query?relation=sighting")
    assert response.headers[HEADER_TRUNCATED] == "false"
    assert response.headers[HEADER_MATCHED_ROWS] == "3"


# ── D-012: /candidates is separate and bounded ──────────────────────────────────


def test_candidates_returns_identity_values_and_nothing_else() -> None:
    payload = json_payload(client().get("/candidates?plate_length=13&state_code=ZZ"))
    assert payload["candidates"] == ["ZZ 0A AA 0001", "ZZ 0A AA 0002", "ZZ 0A AA 0003"]
    assert payload["k_cap"] == K_CAP
    assert "rows" not in payload


def test_the_cap_is_the_wrappers_and_the_caller_cannot_raise_it() -> None:
    """`D-012` — a caller-supplied k would make the bound a request, not a guarantee."""
    response = client().get("/candidates?plate_length=13&state_code=ZZ&k=1000")
    assert response.status_code == 400
    message = json.loads(response.text)["error"]["message"]
    assert "k" in message
    assert "cap" in message


def test_candidates_is_not_reachable_through_the_predicate_surface() -> None:
    """A prefix predicate would let any query scan any source (`§10.4`)."""
    for attempt in (
        "/query?relation=sighting&tag=prefix:ZZ",
        "/query?relation=sighting&tag=startswith:ZZ",
        "/query?relation=sighting&candidates=true",
    ):
        assert client().get(attempt).status_code == 400, attempt


def test_a_source_without_an_identity_column_says_not_supported_not_empty() -> None:
    """`§14.2` — a source that cannot be asked has not told us there are none."""
    response = client(serves_candidates=False).get(CANDIDATES)
    assert response.status_code == 501
    assert json.loads(response.text)["error"]["code"] == CODE_NOT_SUPPORTED
    assert response.status_code != 200, "an empty 200 reads as 'no candidates exist'"


def test_a_malformed_candidate_request_is_rejected() -> None:
    c = client()
    assert c.get("/candidates?plate_length=13&state_code=zz").status_code == 400
    assert c.get("/candidates?plate_length=nope&state_code=ZZ").status_code == 400
    assert c.get("/candidates?state_code=ZZ").status_code == 400


# ── §16.1: a dead store is not an empty one ─────────────────────────────────────


def test_an_unreachable_store_is_503_and_never_an_empty_200() -> None:
    """The single most important status code in this file (`§14.2`, `§16.1`)."""
    c = client(available=False)
    for path in ("/query?relation=sighting", CANDIDATES, "/profile"):
        response = c.get(path)
        assert response.status_code == 503, path
        assert json.loads(response.text)["error"]["code"] == CODE_SOURCE_UNAVAILABLE


def test_health_still_answers_when_the_store_is_down() -> None:
    """`§16` — a wrapper that can serve /health but not its store says DEGRADED."""
    payload = health_body(client(available=False).get("/health"))
    assert payload["status"] == "DEGRADED"
    assert payload["detail"]


def test_health_names_the_store_this_wrapper_owns() -> None:
    """`bin/check` compares this against what the source is supposed to own."""
    payload = health_body(client().get("/health"))
    assert payload["engine"] == "SQLITE"
    assert payload["database"] == ":memory:"
    assert {c["relation"] for c in payload["row_counts"]} == {"sighting", "camera"}


# ── errors speak the caller's format ────────────────────────────────────────────


def test_an_error_is_returned_in_the_callers_own_wire_format() -> None:
    """A CSV client that receives a JSON error has been failed by its wrapper."""
    bad = "/query?relation=sighting&camerra=C2"
    assert "csv" in client(WireFormat.CSV).get(bad).headers["content-type"]
    assert csv_rows(client(WireFormat.CSV).get(bad))[0]["error_code"] == CODE_BAD_REQUEST
    xml = ElementTree.fromstring(client(WireFormat.XML).get(bad).text)
    assert xml.find("error") is not None
    assert xml.find("error").get("code") == CODE_BAD_REQUEST  # type: ignore[union-attr]


def test_an_error_still_carries_the_envelope() -> None:
    response = client().get("/query?relation=sighting&camerra=C2")
    assert response.headers[HEADER_SOURCE_ID] == SOURCE_ID
    assert response.headers[HEADER_SCHEMA_VERSION] == SCHEMA_VERSION


# ── the descriptor and profile round-trip ───────────────────────────────────────


def test_the_descriptor_is_served_as_the_source_declares_it() -> None:
    payload = json_payload(client().get("/descriptor"))
    assert payload["source_id"] == SOURCE_ID
    assert {r["name"] for r in payload["relations"]} == {"sighting", "camera"}
    assert payload["shared_key"]["attribute"] == "tag"
    assert payload["serves_candidates"] is True


def test_the_csv_descriptor_flattens_to_one_row_per_attribute() -> None:
    rows = csv_rows(client(WireFormat.CSV).get("/descriptor"))
    assert len(rows) == 9
    assert {r["relation"] for r in rows} == {"sighting", "camera"}
    tag = next(r for r in rows if r["attribute"] == "tag")
    assert tag["is_key"] == "true"
    assert tag["declared_type"] == "STRING"


def test_more_matches_than_the_cap_are_cut_to_the_cap_and_marked_truncated() -> None:
    """`§12.1` treats a truncated candidate set as AMBIGUOUS rather than picking from it.

    Three tags block on `ZZ`; the wrapper's cap is one. It must return one and say the
    set was cut — the best match may be one of the two that did not fit, and resolving
    to the first of three would be a confident wrong identity.
    """
    response = client(k_cap=1).get(CANDIDATES)
    payload = json_payload(response)
    assert len(payload["candidates"]) == 1
    assert payload["k_cap"] == 1
    assert payload["truncated"] is True
    assert response.headers[HEADER_K_CAP] == "1"
    assert response.headers[HEADER_TRUNCATED] == "true"


def test_candidates_headers_report_the_cap_that_was_applied() -> None:
    response = client().get("/candidates?plate_length=13&state_code=ZZ")
    assert response.headers[HEADER_K_CAP] == str(K_CAP)
    assert response.headers[HEADER_TRUNCATED] == "false"
