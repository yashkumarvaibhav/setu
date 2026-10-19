"""Source-owned insert-only upgrades on native and portable installs."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from manage.cli import build_parser
from manage.errors import ManagerError


def test_native_demo_data_command_has_one_owned_source():
    args = build_parser().parse_args(["demo-data", "theft"])
    assert args.command == "demo-data" and args.source == "theft"


def test_upgrade_refuses_remote_or_running_source_before_writing(tmp_path, monkeypatch):
    import shutil

    from manage.config import default_registry
    from manage.local_stores import demo_data

    app = Path(__file__).resolve().parents[2]
    (tmp_path / "config").mkdir()
    shutil.copy(app / "config/services.toml", tmp_path / "config/services.toml")
    (tmp_path / "config/services.local.toml").write_text(
        '[services.rto]\nlocal = false\nbase_url = "http://10.0.0.2:7103"\n'
    )
    install = Mock()
    monkeypatch.setattr("sources.demo.install_demo", install)
    registry = default_registry(tmp_path)
    with pytest.raises(ManagerError, match="owned"):
        demo_data(tmp_path, registry, "rto")
    run = tmp_path / "var/run"
    run.mkdir(parents=True)
    (run / "theft.pid").write_text("1234")
    monkeypatch.setattr("manage.procs.pid_alive", lambda pid: True)
    with pytest.raises(ManagerError, match="stop"):
        demo_data(tmp_path, registry, "theft")
    install.assert_not_called()
    monkeypatch.setattr("manage.procs.pid_alive", lambda pid: False)
    install.return_value = 3
    assert demo_data(tmp_path, registry, "theft") == 3
    install.assert_called_once_with(tmp_path, "theft")


def test_cold_anpr_asset_generation_gets_four_minutes_before_health_failures_count():
    """Compose --wait must not fail a healthy cold image while it renders source assets."""
    import json
    import subprocess

    app = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [
            "docker",
            "compose",
            "--profile",
            "anpr",
            "-f",
            str(app / "compose.demo.yaml"),
            "config",
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    config = json.loads(result.stdout)
    assert config["services"]["anpr"]["healthcheck"]["start_period"] == "4m0s"
    assert config["services"]["anpr"]["healthcheck"]["test"][0] == "CMD"


def test_native_cli_upgrades_a_populated_owned_store_without_a_host_sql_client(tmp_path, capsys):
    import shutil

    from manage.cli import main
    from manage.setup import write_configuration
    from sources.generator import emit_corpus
    from sources.theft.load import load_app
    from sources.theft.store import connect

    app = Path(__file__).resolve().parents[2]
    (tmp_path / "config").mkdir()
    shutil.copy(app / "config/services.toml", tmp_path / "config/services.toml")
    write_configuration(tmp_path, "native-operator", "synthetic-native-password")
    emit_corpus(tmp_path / "var/corpus")
    load_app(tmp_path)
    db = tmp_path / "var/db/theft.sqlite"
    with connect(db) as conn:
        original = [tuple(row) for row in conn.execute("SELECT * FROM theft_report")]
    assert main(["--root", str(tmp_path), "demo-data", "theft"]) == 0
    capsys.readouterr()
    assert main(["--root", str(tmp_path), "demo-data", "theft"]) == 0
    assert "inserted 0 demo rows" in capsys.readouterr().out
    with connect(db) as conn:
        current = [tuple(row) for row in conn.execute("SELECT * FROM theft_report")]
    assert all(row in current for row in original)
    assert not (tmp_path / "var/db/anpr.sqlite").exists()
    assert not (tmp_path / "var/db/morth").exists()
