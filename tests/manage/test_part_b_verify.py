"""The shipped probe operates on exactly one owned source and restores its baseline."""

import shutil
from pathlib import Path

import pytest

from manage.errors import ManagerError
from manage.setup import write_configuration

APP = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("source", ["theft", "morth"])
def test_source_local_direct_matrix_restores_baseline(tmp_path, source):
    from manage.container import initialize_source, prepare
    from manage.part_b_verify import mutations

    (tmp_path / "config").mkdir()
    shutil.copy(APP / "config/services.toml", tmp_path / "config/services.toml")
    prepare(tmp_path, source)
    initialize_source(tmp_path, source)
    result = mutations(tmp_path, source, "direct")
    assert result["baseline_restored"]
    assert [r["action"] for r in result["operations"]] == ["insert", "modify", "delete"]
    assert all(r["passed"] for r in result["operations"])


def test_probe_refuses_remote_source_before_opening_a_store(tmp_path):
    from manage.part_b_verify import mutations

    (tmp_path / "config").mkdir()
    shutil.copy(APP / "config/services.toml", tmp_path / "config/services.toml")
    write_configuration(tmp_path, "operator", "long-synthetic-password")
    (tmp_path / "config/services.local.toml").write_text(
        '[services.theft]\nlocal = false\nbase_url = "http://10.0.0.2:7104"\n'
    )
    with pytest.raises(ManagerError, match="owned"):
        mutations(tmp_path, "theft", "direct")
    assert not (tmp_path / "var/db/theft.sqlite").exists()
