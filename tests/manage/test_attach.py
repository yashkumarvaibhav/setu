"""Runtime source attachment on the main host (`D-048`, `SETU-0058`).

The demo starts with nothing attached, so these tests care most about what the main
host does *before* a source exists and what it refuses to accept as one.
"""

import shutil
from pathlib import Path

import httpx
import pytest

from common.health import HealthResponse, ServiceStatus
from common.vocabulary import StorageEngine
from manage.attach import (
    attach,
    attached_addresses,
    detach,
    read_local,
    unattached_url,
)
from manage.container import prepare
from manage.errors import ManagerError
from manage.setup import _configuration_values

APP = Path(__file__).resolve().parents[2]


def main_root(tmp_path: Path) -> Path:
    (tmp_path / "config").mkdir()
    shutil.copy(APP / "config/services.toml", tmp_path / "config/services.toml")
    prepare(tmp_path, "main", _configuration_values("demo-operator", "a-long-demo-passphrase"))
    return tmp_path


def health_document(source_id: str, engine: StorageEngine = StorageEngine.MARIADB) -> bytes:
    return HealthResponse(
        source_id=source_id,
        status=ServiceStatus.HEALTHY,
        engine=engine,
        database=f"setu_{source_id}",
        schema_version="1",
        server_time="2026-09-17T09:00:00Z",
    ).model_dump_json().encode()


def answering(source_id: str) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/health"
        return httpx.Response(200, content=health_document(source_id))

    return httpx.Client(transport=httpx.MockTransport(handler))


# ── the empty main host ──────────────────────────────────────────────────────


def test_main_starts_with_every_source_unattached(tmp_path: Path) -> None:
    """The GUI must come up with nobody answering, which is the whole demo opening."""
    root = main_root(tmp_path)
    assert attached_addresses(root) == {}
    services = read_local(root)
    for source in ("anpr", "insurance", "rto", "theft", "morth"):
        assert services[source]["base_url"] == unattached_url(source)
        # Not local: the main container's healthcheck must not wait on a source.
        assert services[source]["local"] is False


def test_main_keeps_its_own_gui_binding_when_a_source_attaches(tmp_path: Path) -> None:
    root = main_root(tmp_path)
    before = read_local(root)["gui"]
    with answering("insurance") as client:
        attach(root, "insurance", "10.20.30.12", client=client)
    assert read_local(root)["gui"] == before


# ── what attach refuses ──────────────────────────────────────────────────────


def test_unknown_registry_name_is_refused(tmp_path: Path) -> None:
    root = main_root(tmp_path)
    with pytest.raises(ManagerError, match="insurance"):
        attach(root, "insurances", "10.20.30.12")


def test_loopback_is_refused(tmp_path: Path) -> None:
    """A demo that silently attaches to localhost proves nothing about federation."""
    root = main_root(tmp_path)
    with pytest.raises(ManagerError, match="private"):
        attach(root, "insurance", "127.0.0.1")


def test_public_address_is_refused(tmp_path: Path) -> None:
    root = main_root(tmp_path)
    with pytest.raises(ManagerError, match="private"):
        attach(root, "insurance", "8.8.8.8")


def test_a_wrapper_that_is_a_different_registry_is_refused(tmp_path: Path) -> None:
    """Two laptops swapping IPs must not silently produce a plausible wrong answer."""
    root = main_root(tmp_path)
    with answering("rto") as client, pytest.raises(ManagerError, match="rto"):
        attach(root, "insurance", "10.20.30.12", client=client)
    assert attached_addresses(root) == {}


def test_a_dead_address_is_refused_and_changes_nothing(tmp_path: Path) -> None:
    root = main_root(tmp_path)

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with (
        httpx.Client(transport=httpx.MockTransport(refuse)) as client,
        pytest.raises(ManagerError, match="no wrapper answered"),
    ):
        attach(root, "insurance", "10.20.30.12", client=client)
    assert attached_addresses(root) == {}
    assert read_local(root)["insurance"]["base_url"] == unattached_url("insurance")


def test_a_wrapper_serving_something_else_entirely_is_refused(tmp_path: Path) -> None:
    root = main_root(tmp_path)

    def nonsense(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>router login</html>")

    with (
        httpx.Client(transport=httpx.MockTransport(nonsense)) as client,
        pytest.raises(ManagerError, match="health document"),
    ):
        attach(root, "insurance", "10.20.30.12", client=client)


# ── what attach changes ──────────────────────────────────────────────────────


def test_attach_records_only_that_registry(tmp_path: Path) -> None:
    root = main_root(tmp_path)
    with answering("insurance") as client:
        health = attach(root, "insurance", "10.20.30.12", client=client)
    assert health.engine is StorageEngine.MARIADB
    assert attached_addresses(root) == {"insurance": "10.20.30.12"}
    services = read_local(root)
    assert services["insurance"]["base_url"] == "http://10.20.30.12:7102"
    for still_waiting in ("anpr", "rto", "theft", "morth"):
        assert services[still_waiting]["base_url"] == unattached_url(still_waiting)


def test_attaching_the_same_registry_again_moves_it(tmp_path: Path) -> None:
    """A laptop dies mid-demo and someone else takes the role (`D-046`)."""
    root = main_root(tmp_path)
    with answering("insurance") as client:
        attach(root, "insurance", "10.20.30.12", client=client)
        attach(root, "insurance", "10.20.30.14", client=client)
    assert attached_addresses(root) == {"insurance": "10.20.30.14"}


def test_detach_returns_a_registry_to_unattached(tmp_path: Path) -> None:
    root = main_root(tmp_path)
    with answering("insurance") as client:
        attach(root, "insurance", "10.20.30.12", client=client)
    detach(root, "insurance")
    assert attached_addresses(root) == {}
    assert read_local(root)["insurance"]["base_url"] == unattached_url("insurance")


def test_the_written_file_is_still_a_valid_service_registry(tmp_path: Path) -> None:
    """`connect` must never write something the mediator then refuses to load."""
    from manage.config import default_registry

    root = main_root(tmp_path)
    with answering("insurance") as client:
        attach(root, "insurance", "10.20.30.12", client=client)
    registry = default_registry(root)
    insurance = next(s for s in registry.services if s.name == "insurance")
    assert insurance.base_url == "http://10.20.30.12:7102"
    assert insurance.local is False


def test_restarting_main_keeps_the_registries_already_attached(tmp_path: Path) -> None:
    """Re-running `connect` five times after every restart would make the demo unusable."""
    root = main_root(tmp_path)
    with answering("insurance") as client:
        attach(root, "insurance", "10.20.30.12", client=client)
    prepare(root, "main", _configuration_values("demo-operator", "a-long-demo-passphrase"))
    assert attached_addresses(root) == {"insurance": "10.20.30.12"}


def test_a_source_container_is_told_nothing_about_its_peers(tmp_path: Path) -> None:
    """A source laptop must start alone, before anyone else on the team is ready."""
    (tmp_path / "config").mkdir()
    shutil.copy(APP / "config/services.toml", tmp_path / "config/services.toml")
    prepare(tmp_path, "insurance", {})
    assert attached_addresses(tmp_path) == {}
    services = read_local(tmp_path)
    assert services["insurance"] == {"local": True, "host": "0.0.0.0", "budget_ms": 5000}
    assert services["mediator"]["enabled"] is False
    assert services["gui"]["enabled"] is False
    for peer in ("anpr", "rto", "theft", "morth"):
        # Not local, so this container's healthcheck never waits on someone else's laptop.
        assert services[peer]["local"] is False
        assert services[peer]["base_url"] == unattached_url(peer)


def test_recreated_main_restores_addresses_from_its_persisted_volume(tmp_path: Path) -> None:
    root = main_root(tmp_path)
    with answering("anpr") as client:
        attach(root, "anpr", "10.20.30.11", client=client)
    # Compose down/up recreates config from the image, while var/ is the retained volume.
    (root / "config/services.local.toml").unlink()
    prepare(root, "main", _configuration_values("demo-operator", "a-long-demo-passphrase"))
    assert attached_addresses(root) == {"anpr": "10.20.30.11"}
