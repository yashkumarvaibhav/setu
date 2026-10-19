"""First-start delivery, explicit insert-only demo upgrade and offline-only artifacts."""

from __future__ import annotations

import ast
import json
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

from manage.container import initialize_source
from sources.anpr.store import connect
from sources.demo import DemoConflict, install_demo
from sources.generator.part_b_artifacts import emit_offline, inspect_fixture
from sources.settings import load_settings
from wrappers.anpr import AnprSource

APP = Path(__file__).resolve().parents[2]


def root_at(path: Path) -> Path:
    (path / "config").mkdir()
    shutil.copy(APP / "config/services.toml", path / "config/services.toml")
    shutil.copy(APP / ".env", path / ".env")
    return path


def test_fresh_start_and_restart_preserve_edits_audits_and_main_state(tmp_path: Path) -> None:
    root = root_at(tmp_path)
    initialize_source(root, "anpr")
    source = AnprSource(root)
    cfg = load_settings(root)
    with connect(cfg.anpr_file(root)) as conn:
        assert (
            conn.execute("SELECT plate_text FROM plate_reads WHERE read_id=900060").fetchone()[0]
            == "ZZOABA006O"
        )
        conn.execute("UPDATE plate_reads SET plate_text='DL8CAB1234' WHERE read_id=900060")
        conn.execute("INSERT INTO plate_edit_audit(read_id,entry_json) VALUES (900060,'{}')")
    state = {
        "var/review.json": b"preserve review",
        "var/cases.json": b"preserve case",
        "var/operator-rules.json": b"preserve rules",
    }
    for rel, data in state.items():
        (root / rel).write_bytes(data)
    private = root / "var/private/anpr.write-key"
    # Snapshot actual capability files wherever the existing implementation owns them.
    key_files = {
        p: p.read_bytes()
        for p in (root / "var").rglob("*")
        if p.is_file() and ("key" in str(p) or "capabil" in str(p))
    }
    with patch("sources.generator.emit_corpus", side_effect=AssertionError("no reseed")):
        initialize_source(root, "anpr")
    assert all((root / p).read_bytes() == data for p, data in state.items())
    assert all(p.read_bytes() == data for p, data in key_files.items())
    assert private.exists() and private.read_bytes()
    records = AnprSource(root).records()
    read = next(
        r for r in records.records if r.relation == "plate_reads" and r.key["read_id"] == 900060
    )
    assert read.values["plate_text"] == "DL8CAB1234"
    assert not any(
        p.name in {"manifest.json", "validation.json", "test.json"}
        for p in (root / "var/corpus").rglob("*")
    )
    assert source.source_id == "anpr"


def test_existing_install_is_explicit_idempotent_and_refuses_conflicts(tmp_path: Path) -> None:
    root = root_at(tmp_path)
    from sources.anpr.load import load_app
    from sources.generator import emit_corpus

    emit_corpus(root / "var/corpus")
    load_app(root)
    cfg = load_settings(root)
    AnprSource(root)
    with connect(cfg.anpr_file(root)) as conn:
        legacy = tuple(conn.execute("SELECT * FROM plate_reads WHERE read_id=1").fetchone())
    assert install_demo(root, "anpr") > 0
    assert install_demo(root, "anpr") == 0
    with connect(cfg.anpr_file(root)) as conn:
        assert tuple(conn.execute("SELECT * FROM plate_reads WHERE read_id=1").fetchone()) == legacy
        conn.execute("UPDATE plate_reads SET plate_text='owner edit' WHERE read_id=900060")
    with pytest.raises(DemoConflict, match="conflict"):
        install_demo(root, "anpr")
    with connect(cfg.anpr_file(root)) as conn:
        assert (
            conn.execute("SELECT plate_text FROM plate_reads WHERE read_id=900060").fetchone()[0]
            == "owner edit"
        )


def test_offline_artifacts_are_reproducible_disjoint_with_validation_smoke(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    emit_offline(a)
    emit_offline(b)
    assert {p.relative_to(a): p.read_bytes() for p in a.rglob("*") if p.is_file()} == {
        p.relative_to(b): p.read_bytes() for p in b.rglob("*") if p.is_file()
    }
    manifest = json.loads((a / "manifest.json").read_text())
    val = json.loads((a / "validation.json").read_text())
    test = json.loads((a / "test.json").read_text())
    smoke = json.loads((a / "smoke.json").read_text())
    assert not set(val["entities"]) & set(test["entities"])
    assert set(val["entities"]) | set(test["entities"]) == {e["id"] for e in manifest["entities"]}
    assert set(smoke["entities"]) <= set(val["entities"])
    assert all(manifest["input_hashes"].values())
    for name in ("manifest.json", "validation.json", "test.json", "smoke.json", "checksums.json"):
        assert (a / name).read_bytes() == (APP / "benchmarks/part-b/v1" / name).read_bytes()
    fixture = inspect_fixture(a, "FIXTURE_B_OCR_SUBSTITUTION")
    assert fixture["clean"]["plate"] == "ZZ0ABA0060"
    assert fixture["split"] == "validation"
    assert (a / "smoke/anpr/plate_reads.json").is_file()


def test_runtime_image_and_request_modules_do_not_load_offline_truth() -> None:
    docker = (APP / "Dockerfile").read_text()
    assert "COPY benchmarks" not in docker and "COPY tools" not in docker
    assert "!config/record-matcher.toml" in (APP / ".dockerignore").read_text()
    assert "docs/part-b/cleansing-coverage-results.json" in (APP / ".dockerignore").read_text()
    for directory in ("record_match", "mediator", "wrappers", "cleanse"):
        for path in (APP / "src" / directory).glob("*.py"):
            text = path.read_text()
            imports = [
                node.module or ""
                for node in ast.walk(ast.parse(text))
                if isinstance(node, ast.ImportFrom)
            ]
            assert not any(m.startswith("sources.generator") for m in imports), path
            assert "benchmarks/" not in text and "part_b_artifacts" not in text, path


@pytest.mark.parametrize("source", ["rto", "insurance", "theft", "morth"])
def test_each_owning_adapter_preserves_baseline_and_keeps_noisy_values(
    tmp_path: Path,
    source: str,
) -> None:
    from importlib import import_module

    from sources.generator import emit_corpus
    from sources.generator.part_b import generate_part_b

    root = root_at(tmp_path)
    emit_corpus(root / "var/corpus")
    loader = import_module(f"sources.{source}.load")
    cfg = load_settings(root)
    loader.load_app(root, cfg)
    tables = generate_part_b().datasets[source]
    if source == "morth":
        store = cfg.morth_dir(root)
        before = {p: p.read_bytes() for p in store.rglob("*") if p.is_file()}
        assert install_demo(root, source) > 0
        assert install_demo(root, source) == 0
        assert all(
            p.read_bytes() == data for p, data in before.items() if p.name != "manifest.json"
        )
        for row in tables["enforcement_case"]:
            filename = row["case_ref"].replace("/", "-") + ".json"
            assert json.loads((store / "enforcement_case" / filename).read_text()) == row
        return
    store_module = import_module(f"sources.{source}.store")

    def opened():
        return (
            store_module.connect(cfg.theft_file(root))
            if source == "theft"
            else store_module.connect(cfg)
        )

    conn = opened()
    try:
        with_cursor = conn.cursor()
        before = {}
        for table in tables:
            with_cursor.execute(f"SELECT * FROM {table}")
            before[table] = [dict(r) for r in with_cursor.fetchall()]
        with_cursor.close()
    finally:
        conn.close()
    assert install_demo(root, source) > 0
    assert install_demo(root, source) == 0
    conn = opened()
    try:
        cur = conn.cursor()
        for table, old_rows in before.items():
            cur.execute(f"SELECT * FROM {table}")
            now = [dict(r) for r in cur.fetchall()]
            assert all(row in now for row in old_rows)
        if source == "rto":
            cur.execute("SELECT colour FROM registration WHERE registration_mark='ZZ-0A-BA-0060'")
            assert cur.fetchone()["colour"] == "BLUE"
            cur.execute("SELECT model,colour FROM registration WHERE model='TSET MODEL'")
            assert all(r["colour"] == "BULE" for r in cur.fetchall())
        if source == "insurance":
            row = next(r for r in tables["policy"] if r["vehicle_regn"].startswith("XZ"))
            cur.execute("SELECT vehicle_regn FROM policy WHERE policy_no=%s", (row["policy_no"],))
            assert cur.fetchone()["vehicle_regn"] == row["vehicle_regn"]
        cur.close()
    finally:
        conn.close()
