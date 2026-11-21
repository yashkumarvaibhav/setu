"""morth source schema and loader (`SETU-0010`, `§4.5`, `§6.3`, `§17`, `H3`, `H4`, `H8`).

Plates stay compact uppercase under `vehicle_id`. Dates stay `DD/MM/YYYY` strings —
this source does not type them. `reported_by` stays a nested object with two name
fields; collapsing it into `rto`'s single `owner_full_name` would delete the
granularity conflict `§9.7` resolves. A failure should name the document or fixture
that broke.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

import pytest

from sources.generator import (
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    Plate,
    emit_corpus,
)
from sources.morth.load import CORPUS_RELATIVE, LoadError, load
from sources.morth.schema import (
    ALL_COLLECTIONS,
    CATEGORY,
    CHALLAN,
    ENFORCEMENT_CASE,
    KEY_FIELD,
    REFERENCES,
    SEVERITY,
    STATUS,
    SchemaError,
    document_id,
    validate,
)
from sources.morth.store import MANIFEST_NAME, ensure
from sources.settings import load_settings

APP_ROOT = Path(__file__).resolve().parents[2]
SRC = APP_ROOT / "src"
MORTH_DIR = SRC / "sources" / "morth"
OTHER_SOURCES = frozenset({"anpr", "insurance", "rto", "theft"})
COMPACT = re.compile(r"^ZZ[0-9][A-Z][A-Z]{2}[0-9]{4}$")
DMY_SLASH = re.compile(r"^\d{2}/\d{2}/\d{4}$")
CASE_REF = re.compile(r"^MORTH/\d{4}/\d{6}$")


@pytest.fixture(scope="module")
def settings() -> Any:
    return load_settings(APP_ROOT)


@pytest.fixture(scope="module")
def corpus_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("corpus")
    emit_corpus(out)
    return out


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An isolated app root, so a test load never disturbs the operator's store."""
    return tmp_path_factory.mktemp("morth-root")


@pytest.fixture(scope="module")
def loaded(settings: Any, corpus_dir: Path, store: Path) -> Any:
    ensure(store, settings)
    return load(app_root=store, settings=settings, corpus_dir=corpus_dir / "morth")


def _documents(store: Path, settings: Any, collection: str) -> list[dict[str, Any]]:
    directory = settings.morth_dir(store) / collection
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(directory.glob("*.json"))
    ]


def _manifest(store: Path, settings: Any) -> dict[str, Any]:
    path = settings.morth_dir(store) / MANIFEST_NAME
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_store_holds_five_linked_collections_of_documents(
    settings: Any, store: Path, loaded: Any
) -> None:
    assert loaded is not None
    root = settings.morth_dir(store)
    assert (root / MANIFEST_NAME).is_file()
    assert {path.name for path in root.iterdir() if path.is_dir()} == {
        "enforcement_case", "challan", "officer", "case_action", "challan_payment",
    }
    documents = {name: _documents(store, settings, name) for name in ALL_COLLECTIONS}
    for name, rows in documents.items():
        assert len(rows) == getattr(loaded, name) > 0
    for child, parent_fields in REFERENCES.items():
        for field, parent in parent_fields.items():
            parent_keys = {row[KEY_FIELD[parent]] for row in documents[parent]}
            assert {row[field] for row in documents[child]} <= parent_keys


def test_document_shape_matches_section_4_5(settings: Any, store: Path, loaded: Any) -> None:
    assert loaded is not None
    cases = _documents(store, settings, ENFORCEMENT_CASE)
    challans = _documents(store, settings, CHALLAN)
    assert cases
    assert challans
    for case in cases:
        assert set(case) == {
            "case_ref",
            "vehicle_id",
            "opened_on",
            "category",
            "severity",
            "status",
            "reported_by",
            "evidence_bundle",
        }
        assert CASE_REF.fullmatch(str(case["case_ref"])), case["case_ref"]
        assert case["category"] in CATEGORY
        assert case["severity"] in SEVERITY
        assert case["status"] in STATUS
        assert isinstance(case["evidence_bundle"], dict)
    for challan in challans:
        assert set(challan) == {
            "challan_no",
            "vehicle_id",
            "issued_on",
            "section",
            "amount_inr",
            "paid",
        }
        assert isinstance(challan["paid"], bool)
        assert isinstance(challan["amount_inr"], int | float)


def test_reported_by_is_nested_with_two_name_fields(
    settings: Any, store: Path, loaded: Any
) -> None:
    """`H4`/`H8` — `rto` has one `owner_full_name`; this source has two, nested."""
    assert loaded is not None
    cases = _documents(store, settings, ENFORCEMENT_CASE)
    assert cases
    for case in cases:
        reported_by = case["reported_by"]
        assert isinstance(reported_by, dict), case["case_ref"]
        assert set(reported_by) == {"first_name", "last_name"}
        assert reported_by["first_name"]
        assert reported_by["last_name"]
        # The flat rto spelling must not appear at either level.
        assert "owner_full_name" not in case
        assert "full_name" not in reported_by


def test_every_plate_is_compact_uppercase(settings: Any, store: Path, loaded: Any) -> None:
    assert loaded is not None
    plates = [
        str(document["vehicle_id"])
        for collection in (ENFORCEMENT_CASE, CHALLAN)
        for document in _documents(store, settings, collection)
    ]
    assert plates
    for plate in plates:
        assert COMPACT.fullmatch(plate), plate
        assert plate == plate.upper()
        assert " " not in plate
        assert "-" not in plate
    scrapped = Plate(FIXTURE_SCRAPPED_STILL_SIGHTED)
    assert scrapped.compact in plates
    assert scrapped.spaced not in plates
    assert scrapped.hyphenated not in plates
    assert scrapped.lower not in plates


def test_dates_are_dd_slash_mm_slash_yyyy_strings(
    settings: Any, store: Path, loaded: Any
) -> None:
    """`H3` — the fourth date format, and a string. Only `rto` types its dates."""
    assert loaded is not None
    pairs = [
        (ENFORCEMENT_CASE, "opened_on"),
        (CHALLAN, "issued_on"),
    ]
    for collection, field in pairs:
        documents = _documents(store, settings, collection)
        assert documents, collection
        for document in documents:
            value = document[field]
            assert isinstance(value, str), f"{collection}.{field} is typed, not text"
            assert DMY_SLASH.fullmatch(value), value
            assert "-" not in value


def test_counts_match_the_generator_manifest(
    settings: Any, store: Path, loaded: Any, corpus_dir: Path
) -> None:
    fixtures = json.loads((corpus_dir / "fixtures.json").read_text(encoding="utf-8"))
    expected = fixtures["counts"]["morth"]
    assert loaded.enforcement_case == expected["enforcement_case"]
    assert loaded.challan == expected["challan"]
    manifest = _manifest(store, settings)
    assert manifest["collections"][ENFORCEMENT_CASE]["count"] == expected["enforcement_case"]
    assert manifest["collections"][CHALLAN]["count"] == expected["challan"]


def test_manifest_lets_a_writer_append_without_scanning(
    settings: Any, store: Path, loaded: Any
) -> None:
    """`§17` writes to this source and no other; it allocates from the manifest."""
    assert loaded is not None
    manifest = _manifest(store, settings)
    assert manifest["source"] == "morth"
    assert manifest["engine"] == "filesystem"
    assert manifest["case_ref_format"] == "MORTH/YYYY/NNNNNN"
    seeded = [
        int(str(case["case_ref"]).rsplit("/", 1)[1])
        for case in _documents(store, settings, ENFORCEMENT_CASE)
    ]
    assert seeded
    # Strictly past every seeded case, or §17's first filing overwrites one.
    assert manifest["next_case_seq"] > max(seeded)


def test_document_ids_are_stable_across_reloads(
    settings: Any, store: Path, corpus_dir: Path, loaded: Any
) -> None:
    """A writer's references must survive a reseed, so ids are derived, not allocated."""
    before = {
        path.name
        for path in (settings.morth_dir(store) / ENFORCEMENT_CASE).glob("*.json")
    }
    second = load(app_root=store, settings=settings, corpus_dir=corpus_dir / "morth")
    after = {
        path.name
        for path in (settings.morth_dir(store) / ENFORCEMENT_CASE).glob("*.json")
    }
    assert before == after
    assert second == loaded


def test_loader_is_idempotent(settings: Any, store: Path, corpus_dir: Path, loaded: Any) -> None:
    second = load(app_root=store, settings=settings, corpus_dir=corpus_dir / "morth")
    third = load(app_root=store, settings=settings, corpus_dir=corpus_dir / "morth")
    assert loaded == second == third


def test_a_reload_drops_a_document_the_corpus_no_longer_has(
    settings: Any, corpus_dir: Path, tmp_path: Path
) -> None:
    """Replace, not merge — otherwise the store drifts past the manifest counts."""
    scratch_corpus = tmp_path / "corpus"
    scratch_corpus.mkdir()
    for collection in (ENFORCEMENT_CASE, CHALLAN):
        target = scratch_corpus / collection
        target.mkdir()
        for path in (corpus_dir / "morth" / collection).glob("*.json"):
            (target / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    root = tmp_path / "root"
    ensure(root, settings)
    first = load(app_root=root, settings=settings, corpus_dir=scratch_corpus)
    victim = sorted((scratch_corpus / ENFORCEMENT_CASE).glob("*.json"))[0]
    victim_name = victim.name
    victim.unlink()
    second = load(app_root=root, settings=settings, corpus_dir=scratch_corpus)
    assert second.enforcement_case == first.enforcement_case - 1
    live = settings.morth_dir(root) / ENFORCEMENT_CASE / victim_name
    assert not live.exists()


def test_missing_corpus_is_an_error(settings: Any, tmp_path: Path) -> None:
    with pytest.raises(LoadError, match="missing"):
        load(app_root=tmp_path, settings=settings, corpus_dir=tmp_path / "empty")


def test_schema_rejects_a_flattened_reported_by() -> None:
    """The specific edit this source exists to prevent (`H4`)."""
    document = {
        "case_ref": "MORTH/2026/000001",
        "vehicle_id": "ZZ0AAA0001",
        "opened_on": "01/09/2026",
        "category": "UNINSURED",
        "severity": "MEDIUM",
        "status": "OPEN",
        "reported_by": {"owner_full_name": "Someone Else"},
        "evidence_bundle": {},
    }
    with pytest.raises(SchemaError):
        validate(ENFORCEMENT_CASE, document)


def test_schema_keeps_part_b_noisy_plate_spelling() -> None:
    document = {
        "case_ref": "MORTH/2026/000001",
        "vehicle_id": "ZZ-0A-AA-0001",
        "opened_on": "01/09/2026",
        "category": "UNINSURED",
        "severity": "MEDIUM",
        "status": "OPEN",
        "reported_by": {"first_name": "A", "last_name": "B"},
        "evidence_bundle": {},
    }
    validate(ENFORCEMENT_CASE, document)


def test_document_id_refuses_to_escape_the_store() -> None:
    """A document id is a filename, and `§17` derives one from data it did not write."""
    with pytest.raises(SchemaError):
        document_id(ENFORCEMENT_CASE, {"case_ref": "../../etc/passwd"})
    with pytest.raises(SchemaError):
        document_id(ENFORCEMENT_CASE, {"case_ref": ""})
    assert document_id(ENFORCEMENT_CASE, {"case_ref": "MORTH/2026/000148"}) == "MORTH-2026-000148"


def test_corpus_relative_points_at_this_source_only() -> None:
    assert CORPUS_RELATIVE.parts[-1] == "morth"


def test_morth_modules_do_not_import_another_source_or_the_generator() -> None:
    for path in sorted(MORTH_DIR.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                for other in OTHER_SOURCES:
                    assert not name.startswith(f"sources.{other}"), f"{path} imports {name}"
                assert not name.startswith("sources.generator"), f"{path} imports {name}"
                assert "psycopg" not in name
                assert "pymysql" not in name
                assert "sqlite3" not in name
