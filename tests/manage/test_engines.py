"""Compose project `setu` is the only Docker this manager may touch (`D-017`).

SETU-0003's acceptance is that no command in `bin/setu` can affect a container
outside that project. The tests below are the machine-checkable form of that:
the helper refuses an un-scoped argv at runtime, and a grep over the package
fails if a future change introduces one.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from manage.engines import (
    COMPOSE_PROJECT,
    ENGINE_PORTS,
    ENGINE_SERVICES,
    _run,
    compose_argv,
    engines_status,
    engines_stop,
    engines_up,
)
from manage.errors import EngineError
from sources.settings import load_settings

APP_ROOT = Path(__file__).resolve().parents[2]
MANAGE_SRC = APP_ROOT / "src" / "manage"

# Phrases that would reach a container we do not own. Comments in this package
# must not contain them either — that is cheaper than a comment-aware scanner.
# Volume destruction is SETU-0004 teardown, and only via engines_destroy.
UNSCOPED = (
    r"docker\s+stop\b",
    r"docker\s+rm\b",
    r"docker\s+kill\b",
    r"docker\s+system\b",
    r"docker\s+volume\s+prune",
    r"docker\s+container\b",
)


def _package_text() -> str:
    chunks = [path.read_text(encoding="utf-8") for path in sorted(MANAGE_SRC.rglob("*.py"))]
    launcher = APP_ROOT / "bin" / "setu"
    if launcher.is_file():
        chunks.append(launcher.read_text(encoding="utf-8"))
    return "\n".join(chunks)


def test_compose_argv_is_always_project_setu() -> None:
    argv = compose_argv(APP_ROOT, "ps")
    assert argv[:4] == ["docker", "compose", "-p", "setu"]
    assert COMPOSE_PROJECT == "setu"
    assert argv[4:6] == ["-f", str(APP_ROOT / "docker-compose.yml")]
    assert argv[6:8] == ["--env-file", str(APP_ROOT / ".env")]


def test_run_refuses_an_unscoped_argv() -> None:
    with pytest.raises(RuntimeError, match="un-scoped"):
        _run(["docker", "stop", "vajrakavach-postgres"])
    with pytest.raises(RuntimeError, match="un-scoped"):
        _run(["docker", "compose", "-p", "sentinel", "stop"])


def test_source_has_no_unscoped_docker_invocations() -> None:
    text = _package_text()
    for pattern in UNSCOPED:
        hit = re.search(pattern, text)
        assert hit is None, f"un-scoped docker invocation: {hit.group(0)!r}"
    engines_src = (MANAGE_SRC / "engines.py").read_text(encoding="utf-8")
    assert "def engines_destroy" in engines_src
    assert 'compose_argv(app_root, "down", "-v"' in engines_src
    manager_src = (MANAGE_SRC / "manager.py").read_text(encoding="utf-8")
    assert "engines_destroy" not in manager_src
    assert not re.search(r'compose_argv\([^)]*[\'"]down[\'"]', manager_src)


def test_compose_file_binds_loopback_and_named_setu_volumes() -> None:
    text = (APP_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "127.0.0.1:7106:5432" in text
    assert "127.0.0.1:7107:3306" in text
    assert "name: setu_pgdata" in text
    assert "name: setu_mariadata" in text
    assert "postgres:16-alpine" in text
    assert "mariadb:11" in text
    assert "restart: unless-stopped" in text


def test_engines_up_wait_stop_and_volume_survives() -> None:
    """`down` is stop, not teardown: a row written before stop is still there after up."""
    engines_up(APP_ROOT, timeout_s=120.0)
    try:
        settings = load_settings(APP_ROOT)
        statuses = {item.name: item for item in engines_status(APP_ROOT)}
        assert set(statuses) == set(ENGINE_SERVICES)
        for name in ENGINE_SERVICES:
            assert statuses[name].running
            assert statuses[name].health == "healthy"
            assert statuses[name].port == ENGINE_PORTS[name]

        marker_sql = (
            "CREATE TABLE IF NOT EXISTS setu_manager_probe (k text primary key, v text);"
            "INSERT INTO setu_manager_probe VALUES ('survived', 'yes') "
            "ON CONFLICT (k) DO UPDATE SET v = EXCLUDED.v;"
        )
        _run(
            compose_argv(
                APP_ROOT,
                "exec",
                "-T",
                "postgres",
                "psql",
                "-U",
                settings.pg_admin_user,
                "-d",
                settings.pg_admin_database,
                "-v",
                "ON_ERROR_STOP=1",
                "-c",
                marker_sql,
            ),
            timeout_s=30.0,
        )

        engines_stop(APP_ROOT)
        stopped = {item.name: item for item in engines_status(APP_ROOT)}
        assert all(not item.running for item in stopped.values())

        engines_up(APP_ROOT, timeout_s=120.0)
        probe = _run(
            compose_argv(
                APP_ROOT,
                "exec",
                "-T",
                "postgres",
                "psql",
                "-U",
                settings.pg_admin_user,
                "-d",
                settings.pg_admin_database,
                "-tA",
                "-c",
                "SELECT v FROM setu_manager_probe WHERE k = 'survived';",
            ),
            timeout_s=30.0,
        )
        assert probe.stdout.strip() == "yes"
    finally:
        # A verification run must not leave the operator's engine containers down.
        engines_up(APP_ROOT, timeout_s=120.0)


def test_missing_compose_file_is_an_engine_error(tmp_path: Path) -> None:
    with pytest.raises(EngineError, match="missing"):
        engines_up(tmp_path, timeout_s=1.0)
