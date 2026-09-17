"""Five isolated stores, created idempotently and torn down without touching this box."""

from __future__ import annotations

import ast
import json
import re
import subprocess
from pathlib import Path

import pytest

from manage.manager import Manager
from runtime_config import parse_env_file
from sources.insurance import store as insurance_store
from sources.morth import store as morth_store
from sources.provision import (
    RESET_DESTROYS,
    drop_logical_stores,
    format_reports,
    provision,
    reset,
    teardown,
)
from sources.rto import store as rto_store
from sources.settings import SettingsError, load_settings, sql_ident

APP_ROOT = Path(__file__).resolve().parents[2]
SRC = APP_ROOT / "src"
SOURCE_IDS = frozenset({"anpr", "insurance", "rto", "theft", "morth"})
CANARY = "unrelated_canary"
CANARY_VOLUME = "provision_canary_unrelated"


@pytest.fixture(scope="module", autouse=True)
def restore_canonical_fixtures() -> object:
    """Destructive provisioning checks must return the live demo to its seed state."""
    yield
    provision(APP_ROOT)
    Manager(APP_ROOT, engines=False).seed()


def _git(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *argv],
        cwd=APP_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def _docker(argv: list[str]) -> str:
    result = subprocess.run(
        ["docker", *argv],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def _logical_state() -> dict[str, object]:
    settings = load_settings(APP_ROOT)
    anpr = settings.anpr_file(APP_ROOT)
    theft = settings.theft_file(APP_ROOT)
    manifest = morth_store.manifest_path(APP_ROOT, settings)
    return {
        "rto": rto_store.database_exists(settings, settings.rto_database),
        "insurance": insurance_store.database_exists(settings, settings.insurance_database),
        "anpr": anpr.is_file(),
        "theft": theft.is_file(),
        "distinct_paths": anpr.resolve() != theft.resolve(),
        "anpr_ino": anpr.stat().st_ino if anpr.is_file() else None,
        "theft_ino": theft.stat().st_ino if theft.is_file() else None,
        "morth": manifest.read_text(encoding="utf-8") if manifest.is_file() else None,
    }


def test_sql_ident_rejects_injection() -> None:
    assert sql_ident("setu_rto") == "setu_rto"
    with pytest.raises(SettingsError, match="identifier"):
        sql_ident("setu_rto; DROP DATABASE postgres")


def test_env_example_is_placeholders_and_env_is_gitignored() -> None:
    example = (APP_ROOT / ".env.example").read_text(encoding="utf-8")
    values = parse_env_file(example)
    assert values["SETU_RTO_DATABASE"] == "setu_rto"
    assert values["SETU_INSURANCE_DATABASE"] == "setu_insurance"
    assert values["SETU_ANPR_PATH"] == "var/db/anpr.sqlite"
    assert values["SETU_THEFT_PATH"] == "var/db/theft.sqlite"
    assert values["SETU_PG_ADMIN_PASSWORD"] == ""
    assert values["SETU_MARIADB_ROOT_PASSWORD"] == ""
    assert values["SETU_RTO_PASSWORD"] == ""
    assert values["SETU_INSURANCE_PASSWORD"] == ""
    gitignore = (APP_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert re.search(r"^\.env$", gitignore, re.M)
    ignored = _git(["check-ignore", "-q", ".env"])
    assert ignored.returncode == 0
    tracked_env = _git(["ls-files", ".env"])
    assert tracked_env.stdout.strip() == ""


def test_mediator_imports_neither_sources_nor_database_drivers() -> None:
    forbidden = re.compile(
        r"\b(psycopg|pymysql|DATABASE_URL|load_settings|sources)\b"
    )
    for path in sorted((SRC / "mediator").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not forbidden.search(alias.name), f"{path}: import {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                assert not forbidden.search(module), f"{path}: from {module}"


def test_source_packages_do_not_import_each_other() -> None:
    for sid in SOURCE_IDS:
        for path in sorted((SRC / "sources" / sid).rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            for other in SOURCE_IDS - {sid}:
                assert f"sources.{other}" not in text, f"{path} imports sources.{other}"
                assert f"from sources.{other}" not in text


def test_provision_source_never_issues_unscoped_docker() -> None:
    text = (SRC / "sources" / "provision.py").read_text(encoding="utf-8")
    assert "engines_destroy" in text
    assert "docker system" not in text
    assert "volume prune" not in text
    assert re.search(r"docker compose -p setu", text)


def test_provision_twice_is_idempotent() -> None:
    first = provision(APP_ROOT)
    assert {item.name for item in first} == SOURCE_IDS
    assert all(item.outcome in {"created", "already_present"} for item in first)
    state = _logical_state()
    assert state["rto"] is True
    assert state["insurance"] is True
    assert state["anpr"] is True
    assert state["theft"] is True
    assert state["distinct_paths"] is True
    assert state["anpr_ino"] != state["theft_ino"]
    assert state["morth"] is not None
    assert '"source": "morth"' in str(state["morth"])

    second = provision(APP_ROOT)
    assert all(item.outcome == "already_present" for item in second)
    assert _logical_state() == state
    summary = format_reports(second)
    assert "five already present" in summary


def test_sqlite_files_are_two_stores() -> None:
    provision(APP_ROOT)
    settings = load_settings(APP_ROOT)
    anpr = settings.anpr_file(APP_ROOT)
    theft = settings.theft_file(APP_ROOT)
    assert anpr.is_file()
    assert theft.is_file()
    assert anpr.resolve() != theft.resolve()
    assert not anpr.samefile(theft)
    assert anpr.name == "anpr.sqlite"
    assert theft.name == "theft.sqlite"


def test_unrelated_databases_survive_logical_drop() -> None:
    """Teardown removes Setu's five stores; a pre-existing database on each engine stays.

    `compose down -v` then destroys the containers themselves (`D-017`). The SQL
    drop is the part that must not be `DROP DATABASE` by pattern.
    """
    provision(APP_ROOT)
    settings = load_settings(APP_ROOT)
    rto_store.create_database(settings, CANARY)
    insurance_store.create_database(settings, CANARY)
    assert rto_store.database_exists(settings, CANARY)
    assert insurance_store.database_exists(settings, CANARY)

    drop_logical_stores(settings, APP_ROOT)

    assert rto_store.database_exists(settings, CANARY)
    assert insurance_store.database_exists(settings, CANARY)
    assert not rto_store.database_exists(settings, settings.rto_database)
    assert not insurance_store.database_exists(settings, settings.insurance_database)
    assert not settings.anpr_file(APP_ROOT).is_file()
    assert not settings.theft_file(APP_ROOT).is_file()
    assert not settings.morth_dir(APP_ROOT).exists()


def test_teardown_twice_and_foreign_docker_resources() -> None:
    provision(APP_ROOT)
    before_names = set(_docker(["ps", "-a", "--format", "{{.Names}}"]).split())
    before_volumes = set(_docker(["volume", "ls", "-q"]).split())
    owned_names = set(_docker([
        "ps", "-a", "--filter", "label=com.docker.compose.project=setu", "--format", "{{.Names}}",
    ]).split())
    foreign_names = before_names - owned_names
    foreign_volumes = {name for name in before_volumes if not name.startswith("setu_")}
    subprocess.run(
        ["docker", "volume", "create", CANARY_VOLUME],
        check=False,
        capture_output=True,
        text=True,
    )
    try:
        teardown(APP_ROOT)
        teardown(APP_ROOT)
        after_names = set(_docker(["ps", "-a", "--format", "{{.Names}}"]).split())
        after_volumes = set(_docker(["volume", "ls", "-q"]).split())
        assert foreign_names <= after_names
        assert foreign_volumes <= after_volumes
        assert CANARY_VOLUME in after_volumes
        assert "setu_pgdata" not in after_volumes
        assert "setu_mariadata" not in after_volumes
        running_owned = _docker([
            "ps", "--filter", "label=com.docker.compose.project=setu", "--format", "{{.Names}}",
        ]).split()
        assert not running_owned
    finally:
        subprocess.run(
            ["docker", "volume", "rm", CANARY_VOLUME],
            check=False,
            capture_output=True,
            text=True,
        )


def test_reset_twice_spares_correspondences_and_matview() -> None:
    corr = APP_ROOT / "var" / "correspondences" / "human-decision.txt"
    review = APP_ROOT / "var" / "review" / "queue.json"
    matview = APP_ROOT / "var" / "matview.json"
    corr.parent.mkdir(parents=True, exist_ok=True)
    review.parent.mkdir(parents=True, exist_ok=True)
    previous_matview = matview.read_bytes() if matview.is_file() else None
    previous_review = review.read_bytes() if review.is_file() else None
    corr.write_text("keep-me", encoding="utf-8")
    review.write_text('{"items": []}\n', encoding="utf-8")
    matview.write_bytes(b"not-a-source-store")
    try:
        first = reset(APP_ROOT)
        assert all(item.outcome == "created" for item in first)
        second = reset(APP_ROOT)
        assert all(item.outcome == "created" for item in second)
        assert corr.read_text(encoding="utf-8") == "keep-me"
        assert review.read_text(encoding="utf-8") == '{"items": []}\n'
        assert matview.read_bytes() == b"not-a-source-store"
        assert RESET_DESTROYS.startswith("reset destroys:")
        state = _logical_state()
        assert state["rto"] is True
        assert state["insurance"] is True
        assert state["anpr_ino"] != state["theft_ino"]
    finally:
        if previous_matview is None:
            matview.unlink(missing_ok=True)
        else:
            matview.write_bytes(previous_matview)
        if previous_review is None:
            review.unlink(missing_ok=True)
        else:
            review.write_bytes(previous_review)


def test_module_cli_reports_five_stores() -> None:
    result = subprocess.run(
        ["uv", "run", "python", "-m", "src.sources.provision"],
        cwd=APP_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    out = result.stdout
    for name in ("rto", "insurance", "anpr", "theft", "morth"):
        assert name in out
    assert "five already present" in out or "five stores created" in out
    manifest = APP_ROOT / "var" / "db" / "morth" / "manifest.json"
    body = json.loads(manifest.read_text(encoding="utf-8"))
    assert body["source"] == "morth"
    assert body["engine"] == "filesystem"
