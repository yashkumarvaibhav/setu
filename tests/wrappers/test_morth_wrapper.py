"""The `morth` wrapper (`SETU-0017`, `§4.5`, `§17.3`, `H4`, `H8`, `D-012`).

The only non-relational source and the only one Setu writes to, so this file covers two
things no other wrapper has: a document flattened into a relation with its projection
recorded, and an idempotent write.

The write's negative cases matter more than its positive one. Six sightings of one
vehicle in one window must produce one case, and a case with no evidence must not be
filed at all — a filed case nobody can check is an accusation, and this is the source a
citizen's fine comes out of.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from common.source_access import KEY_HEADER, source_key
from common.vocabulary import DateFormat, PlateFormat, StorageEngine, WireFormat
from sources.generator import FIXTURE_CLEAN_INSURED, FIXTURE_SCRAPPED_STILL_SIGHTED, Plate
from sources.morth.load import CORPUS_RELATIVE
from sources.morth.load import load as load_morth
from sources.morth.schema import CHALLAN, ENFORCEMENT_CASE
from sources.morth.store import MANIFEST_NAME, ensure
from sources.settings import load_settings
from wrappers.framework import create_app
from wrappers.morth import DESCRIPTOR, PROJECTION, MorthSource, build_app

APP_ROOT = Path(__file__).resolve().parents[2]
WRAPPER_MODULE = APP_ROOT / "src" / "wrappers" / "morth.py"
OTHER_SOURCES = ("anpr", "insurance", "rto", "theft")
WINDOW = "2026-09-01/2026-09-07"


@pytest.fixture(scope="module")
def settings() -> Any:
    return load_settings(APP_ROOT)


@pytest.fixture(scope="module")
def read_root(tmp_path_factory: pytest.TempPathFactory, settings: Any) -> Path:
    """An isolated store for the read tests, seeded from the corpus."""
    root = tmp_path_factory.mktemp("morth-read")
    _seed(root, settings)
    return root


@pytest.fixture(scope="module")
def client(read_root: Path, settings: Any) -> TestClient:
    return TestClient(create_app(MorthSource(read_root, settings), WireFormat.JSON))


@pytest.fixture
def write_root(tmp_path: Path, settings: Any) -> Path:
    """A fresh store per write test — these mutate, so they must not share one."""
    _seed(tmp_path, settings)
    return tmp_path


@pytest.fixture
def writer(write_root: Path, settings: Any) -> TestClient:
    return TestClient(
        build_app(write_root, settings),
        headers={KEY_HEADER: source_key(write_root, "morth")},
    )


def _seed(root: Path, settings: Any) -> None:
    """Seed an isolated store from the real corpus.

    The store is a temp directory so the write tests cannot disturb the operator's, but
    the corpus stays where it is — copying it would test a copy.
    """
    ensure(root, settings)
    load_morth(app_root=root, settings=settings, corpus_dir=APP_ROOT / CORPUS_RELATIVE)


def payload(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return json.loads(response.text)["payload"]


def case(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "vehicle_id": FIXTURE_CLEAN_INSURED,
        "category": "UNINSURED",
        "severity": "MEDIUM",
        "sighting_window": WINDOW,
        "reported_by": "Setu Mediator",
        "evidence_bundle": {"verdict": "UNINSURED", "confidence": 0.94},
    }
    body.update(overrides)
    return body


# ── H8: a document store behind a relational query surface ──────────────────────


def test_the_nested_object_is_projected_into_declared_attributes() -> None:
    """`H4`, `H8` — TWO name columns where `rto` has one, and the path is recorded."""
    relation = DESCRIPTOR.relation(ENFORCEMENT_CASE)
    first = next(a for a in relation.attributes if a.name == "reported_by_first_name")
    last = next(a for a in relation.attributes if a.name == "reported_by_last_name")
    assert first.document_path == "reported_by.first_name"
    assert last.document_path == "reported_by.last_name"
    assert relation.document_path == "enforcement_case"
    # The flat rto spelling must not appear as an attribute here.
    assert "owner_full_name" not in relation.attribute_names
    assert "reported_by" not in relation.attribute_names


def test_a_query_returns_the_flattened_row(client: TestClient) -> None:
    answer = payload(
        client.get(
            "/query",
            params={
                "relation": ENFORCEMENT_CASE,
                "vehicle_id": Plate(FIXTURE_SCRAPPED_STILL_SIGHTED).compact,
            },
        )
    )
    assert answer["matched_row_count"] == 1
    row = answer["rows"][0]
    assert set(row) == set(PROJECTION[ENFORCEMENT_CASE])
    assert row["reported_by_first_name"]
    assert row["reported_by_last_name"]
    assert "reported_by" not in row


def test_the_dates_are_the_fourth_spelling(client: TestClient) -> None:
    """`H3` — `DD/MM/YYYY`. Same field order as `insurance`, different separator."""
    opened = next(
        a for a in DESCRIPTOR.relation(ENFORCEMENT_CASE).attributes if a.name == "opened_on"
    )
    assert opened.date_format is DateFormat.DMY_SLASH
    rows = payload(client.get(f"/query?relation={ENFORCEMENT_CASE}"))["rows"]
    assert rows
    for row in rows[:20]:
        assert row["opened_on"][2] == "/" and row["opened_on"][5] == "/"
        assert "-" not in row["opened_on"]


def test_the_plate_is_compact_and_no_other_spelling_matches(client: TestClient) -> None:
    assert DESCRIPTOR.shared_key.plate_format is PlateFormat.COMPACT_UPPER
    assert DESCRIPTOR.shared_key.attribute == "vehicle_id"
    plate = Plate(FIXTURE_SCRAPPED_STILL_SIGHTED)
    for wrong in (plate.spaced, plate.hyphenated, plate.lower):
        answer = payload(
            client.get("/query", params={"relation": ENFORCEMENT_CASE, "vehicle_id": wrong})
        )
        assert answer["matched_row_count"] == 0, wrong


def test_a_predicate_on_a_projected_attribute_works(client: TestClient) -> None:
    """The projection is not decoration — it is the query surface (`§4.7`)."""
    rows = payload(client.get(f"/query?relation={ENFORCEMENT_CASE}"))["rows"]
    first = rows[0]["reported_by_first_name"]
    answer = payload(
        client.get(
            "/query",
            params={"relation": ENFORCEMENT_CASE, "reported_by_first_name": first},
        )
    )
    assert answer["matched_row_count"] >= 1
    assert all(r["reported_by_first_name"] == first for r in answer["rows"])


def test_a_boolean_and_a_number_survive_the_document_scan(client: TestClient) -> None:
    paid = payload(client.get(f"/query?relation={CHALLAN}&paid=false"))
    assert paid["matched_row_count"] > 0
    assert all(row["paid"] is False for row in paid["rows"])
    challans = payload(client.get(f"/query?relation={CHALLAN}"))["rows"]
    amounts = [row["amount_inr"] for row in challans]
    assert amounts
    assert all(isinstance(value, int | float) for value in amounts)


def test_health_names_the_directory_this_wrapper_owns(
    client: TestClient, read_root: Path, settings: Any
) -> None:
    body = json.loads(client.get("/health").text)
    assert body["source_id"] == "morth"
    assert body["engine"] == StorageEngine.FILESYSTEM_JSON.value
    assert body["database"] == str(settings.morth_dir(read_root))
    counts = {c["relation"]: c["row_count"] for c in body["row_counts"]}
    assert counts[ENFORCEMENT_CASE] == 40
    assert counts[CHALLAN] == 20


def test_candidates_is_not_supported(client: TestClient) -> None:
    response = client.get("/candidates?plate_length=10&state_code=ZZ")
    assert response.status_code == 501
    assert DESCRIPTOR.serves_candidates is False
    assert "circular" in json.loads(response.text)["error"]["message"]


def test_a_missing_store_is_unavailable_not_empty(tmp_path: Path, settings: Any) -> None:
    """`§14.2` — no directory is not "the Ministry holds no case against this vehicle"."""
    orphan = TestClient(create_app(MorthSource(tmp_path / "gone", settings), WireFormat.JSON))
    assert orphan.get(f"/query?relation={ENFORCEMENT_CASE}").status_code == 503
    assert json.loads(orphan.get("/health").text)["status"] == "DEGRADED"


# ── §17.3: the one write ────────────────────────────────────────────────────────


def test_a_case_is_filed_and_readable_back(writer: TestClient) -> None:
    response = writer.post("/case", json=case())
    assert response.status_code == 201, response.text
    filed = json.loads(response.text)
    assert filed["created"] is True
    assert filed["case_ref"].startswith("MORTH/")
    assert filed["vehicle_id"] == FIXTURE_CLEAN_INSURED
    back = payload(
        writer.get(
            "/query",
            params={"relation": ENFORCEMENT_CASE, "vehicle_id": FIXTURE_CLEAN_INSURED},
        )
    )
    assert back["matched_row_count"] == 1
    assert back["rows"][0]["case_ref"] == filed["case_ref"]
    assert back["rows"][0]["status"] == "OPEN"


def test_six_sightings_in_one_window_produce_one_case(writer: TestClient) -> None:
    """`§17.3` — the whole reason the write is keyed rather than appended."""
    refs = set()
    for _ in range(6):
        response = writer.post("/case", json=case())
        assert response.status_code in (200, 201), response.text
        refs.add(json.loads(response.text)["case_ref"])
    assert len(refs) == 1
    filed = payload(
        writer.get(
            "/query",
            params={"relation": ENFORCEMENT_CASE, "vehicle_id": FIXTURE_CLEAN_INSURED},
        )
    )
    assert filed["matched_row_count"] == 1


def test_the_second_filing_reports_that_it_did_not_create(writer: TestClient) -> None:
    """"We filed one" and "one was already on file" are different facts."""
    first = writer.post("/case", json=case())
    second = writer.post("/case", json=case())
    assert first.status_code == 201
    assert json.loads(first.text)["created"] is True
    assert second.status_code == 200
    assert json.loads(second.text)["created"] is False
    assert json.loads(second.text)["case_ref"] == json.loads(first.text)["case_ref"]


def test_a_different_window_is_a_different_offence(writer: TestClient) -> None:
    one = writer.post("/case", json=case())
    two = writer.post("/case", json=case(sighting_window="2026-10-01/2026-10-07"))
    assert one.status_code == 201
    assert two.status_code == 201
    assert json.loads(one.text)["case_ref"] != json.loads(two.text)["case_ref"]


def test_a_different_category_is_a_different_case(writer: TestClient) -> None:
    one = writer.post("/case", json=case())
    two = writer.post("/case", json=case(category="STOLEN", severity="HIGH"))
    assert one.status_code == 201
    assert two.status_code == 201
    assert json.loads(one.text)["case_ref"] != json.loads(two.text)["case_ref"]


def test_the_name_is_mapped_into_two_fields_not_copied(writer: TestClient) -> None:
    """`§9.7`, `H4` — one name in the global schema, two in this source."""
    writer.post("/case", json=case(reported_by="Anjali Rao"))
    row = payload(
        writer.get(
            "/query",
            params={"relation": ENFORCEMENT_CASE, "vehicle_id": FIXTURE_CLEAN_INSURED},
        )
    )["rows"][0]
    assert row["reported_by_first_name"] == "Anjali"
    assert row["reported_by_last_name"] == "Rao"


def test_a_single_word_name_leaves_the_surname_empty(writer: TestClient) -> None:
    """Inventing a surname is a fabricated fact in a government record."""
    writer.post("/case", json=case(reported_by="Mediator"))
    row = payload(
        writer.get(
            "/query",
            params={"relation": ENFORCEMENT_CASE, "vehicle_id": FIXTURE_CLEAN_INSURED},
        )
    )["rows"][0]
    assert row["reported_by_first_name"] == "Mediator"
    assert row["reported_by_last_name"] == ""


def test_a_case_with_no_evidence_is_refused(writer: TestClient) -> None:
    """`§17.3` — the Ministry receives the reasoning, not just the accusation."""
    response = writer.post("/case", json=case(evidence_bundle={}))
    assert response.status_code == 400
    assert "evidence" in json.loads(response.text)["error"]["message"]
    assert (
        payload(
            writer.get(
                "/query",
                params={"relation": ENFORCEMENT_CASE, "vehicle_id": FIXTURE_CLEAN_INSURED},
            )
        )["matched_row_count"]
        == 0
    )


def test_the_evidence_envelope_is_stored_with_the_case(
    writer: TestClient, write_root: Path, settings: Any
) -> None:
    filed = json.loads(writer.post("/case", json=case()).text)
    path = (
        settings.morth_dir(write_root)
        / ENFORCEMENT_CASE
        / f"{filed['case_ref'].replace('/', '-')}.json"
    )
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["evidence_bundle"]["verdict"] == "UNINSURED"
    assert document["evidence_bundle"]["confidence"] == 0.94
    assert document["evidence_bundle"]["sighting_window"] == WINDOW


def test_a_canonical_plate_is_rendered_into_this_source_s_spelling(
    writer: TestClient,
) -> None:
    """`§10.2` inverted for a write — the mediator holds no source-format knowledge."""
    filed = json.loads(
        writer.post("/case", json=case(vehicle_id="zz 0a aa-0001")).text
    )
    assert filed["vehicle_id"] == "ZZ0AAA0001"


def test_a_malformed_window_is_refused(writer: TestClient) -> None:
    """An unparseable key silently files a second case for the same offence."""
    for bad in ("2026-09-01", "last week", "2026-09-07/2026-09-01"):
        assert writer.post("/case", json=case(sighting_window=bad)).status_code == 400, bad


def test_an_unknown_category_is_refused(writer: TestClient) -> None:
    assert writer.post("/case", json=case(category="VIBES")).status_code == 400


def test_the_manifest_sequence_advances_so_no_case_ref_is_reused(
    writer: TestClient, write_root: Path, settings: Any
) -> None:
    manifest_path = settings.morth_dir(write_root) / MANIFEST_NAME
    before = json.loads(manifest_path.read_text(encoding="utf-8"))["next_case_seq"]
    first = json.loads(writer.post("/case", json=case()).text)["case_ref"]
    second = json.loads(
        writer.post("/case", json=case(sighting_window="2026-10-01/2026-10-07")).text
    )["case_ref"]
    after = json.loads(manifest_path.read_text(encoding="utf-8"))["next_case_seq"]
    assert after == before + 2
    assert first != second
    # And it never collides with a seeded case.
    seeded = {
        json.loads(p.read_text(encoding="utf-8"))["case_ref"]
        for p in (settings.morth_dir(write_root) / ENFORCEMENT_CASE).glob("*.json")
    }
    assert len(seeded) == 42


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
            assert not name.startswith(f"sources.{other}"), f"morth wrapper imports {name}"
            assert not name.startswith(f"wrappers.{other}"), f"morth wrapper imports {name}"
        assert "psycopg" not in name
        assert "pymysql" not in name
        assert "sqlite3" not in name
