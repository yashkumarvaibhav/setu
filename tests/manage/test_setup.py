"""First-run secret configuration and process isolation (`SETU-0053`, `D-041`)."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from gui.auth import OperatorAuth
from manage.config import ServiceSpec
from manage.procs import start_process
from manage.setup import (
    DATABASE_SECRET_KEYS,
    GUI_ENV_KEYS,
    ConfigurationError,
    operator_environment,
    require_configuration,
    write_configuration,
)
from runtime_config import parse_env_file
from sources.settings import load_settings


def _password() -> str:
    return "A" * 20 + "!9"


def test_configuration_is_private_unique_and_keeps_no_plaintext_password(
    tmp_path: Path,
) -> None:
    password = _password()
    path = write_configuration(tmp_path, "course-operator", password)

    assert path == tmp_path / ".env"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    text = path.read_text(encoding="utf-8")
    assert password not in text

    values = parse_env_file(text)
    assert set(DATABASE_SECRET_KEYS | GUI_ENV_KEYS) <= values.keys()
    generated = [values[key] for key in DATABASE_SECRET_KEYS]
    assert all(len(value) >= 32 for value in generated)
    assert len(set(generated)) == len(generated)

    source_settings = load_settings(tmp_path)
    assert source_settings.pg_admin_password == values["SETU_PG_ADMIN_PASSWORD"]
    gui = OperatorAuth.from_mapping(operator_environment(tmp_path))
    assert gui.accepted("course-operator", password)
    assert not gui.accepted("course-operator", password + "x")


def test_configuration_refuses_to_overwrite_existing_file(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("owner-controlled\n", encoding="utf-8")
    before = path.read_bytes()

    with pytest.raises(ConfigurationError, match="already exists"):
        write_configuration(tmp_path, "course-operator", _password())

    assert path.read_bytes() == before


def test_missing_configuration_fails_closed_with_action(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="run bin/setu configure"):
        require_configuration(tmp_path)


def test_configuration_rejects_short_password_without_creating_file(
    tmp_path: Path,
) -> None:
    with pytest.raises(ConfigurationError, match="at least"):
        write_configuration(tmp_path, "course-operator", "too-short")
    assert not (tmp_path / ".env").exists()


def test_operator_environment_contains_no_database_credential(tmp_path: Path) -> None:
    write_configuration(tmp_path, "course-operator", _password())
    values = operator_environment(tmp_path)
    assert set(values) == GUI_ENV_KEYS
    assert not set(values) & DATABASE_SECRET_KEYS
    assert "GUI_OPERATOR_PASS" not in values


def test_configuration_file_with_group_access_is_rejected(tmp_path: Path) -> None:
    path = write_configuration(tmp_path, "course-operator", _password())
    path.chmod(0o640)

    with pytest.raises(ConfigurationError, match="chmod 600"):
        operator_environment(tmp_path)


def test_parent_secret_environment_is_not_needed_after_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_configuration(tmp_path, "course-operator", _password())
    for key in DATABASE_SECRET_KEYS | GUI_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    values = operator_environment(tmp_path)
    assert set(values) == GUI_ENV_KEYS
    assert all(values.values())
    assert os.environ.keys().isdisjoint(DATABASE_SECRET_KEYS | GUI_ENV_KEYS)


def test_child_environment_scrubs_parent_secrets_before_gui_injection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, str] = {}

    class FakeProcess:
        pid = 424242

    def fake_popen(*_args: object, **kwargs: object) -> FakeProcess:
        captured.update(kwargs["env"])  # type: ignore[arg-type]
        return FakeProcess()

    monkeypatch.setattr("manage.procs.holder_on", lambda _port: None)
    monkeypatch.setattr("manage.procs.subprocess.Popen", fake_popen)
    for key in DATABASE_SECRET_KEYS | GUI_ENV_KEYS | {"GUI_OPERATOR_PASS"}:
        monkeypatch.setenv(key, "parent-value")
    injected = {
        "GUI_OPERATOR_USER": "course-operator",
        "GUI_OPERATOR_PASSWORD_HASH": "runtime-verifier",
        "GUI_OPERATOR_SECRET": "runtime-signer",
    }
    spec = ServiceSpec(name="gui", port=62001, kind="gui", command=("ignored",))

    start_process(
        tmp_path,
        spec,
        ["ignored"],
        bind="127.0.0.1",
        environment=injected,
        scrub_keys=DATABASE_SECRET_KEYS | GUI_ENV_KEYS | {"GUI_OPERATOR_PASS"},
    )

    assert all(key not in captured for key in DATABASE_SECRET_KEYS)
    assert "GUI_OPERATOR_PASS" not in captured
    assert {key: captured[key] for key in GUI_ENV_KEYS} == injected
