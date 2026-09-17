"""State-changing mediator routes are operator-only (`common.apitoken`).

The GUI's login gated the GUI. The mediator is a separate process on its own port,
and every write — filing a MoRTH case, accepting a correspondence — was reachable
without any credential at all. Reads stay open on purpose: they are loopback-only
and they are the demonstration.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from common.apitoken import HEADER, PURPOSE, derive_token
from mediator.app import create_app

SECRET = "x" * 48


def _configured(tmp_path: Path) -> Path:
    env = tmp_path / ".env"
    env.write_text(f"GUI_OPERATOR_SECRET={SECRET}\n", encoding="utf-8")
    env.chmod(0o600)
    return tmp_path


def test_a_write_without_the_header_is_refused(tmp_path: Path) -> None:
    client = TestClient(create_app(_configured(tmp_path), autorun=False))
    response = client.post(
        "/stp/dismiss",
        json={"vrn": "ZZ0AAA0004", "sighting_window": "2026-07-01/2026-07-01"},
    )
    assert response.status_code == 401
    assert HEADER in json.loads(response.text)["detail"]


def test_a_write_with_the_wrong_header_is_refused(tmp_path: Path) -> None:
    client = TestClient(create_app(_configured(tmp_path), autorun=False))
    response = client.post(
        "/stp/dismiss",
        json={"vrn": "ZZ0AAA0004", "sighting_window": "2026-07-01/2026-07-01"},
        headers={HEADER: derive_token("a different secret entirely")},
    )
    assert response.status_code == 401


def test_reads_are_deliberately_left_open(tmp_path: Path) -> None:
    """Loopback reads are the trace and review screens. Gating them gains nothing."""
    client = TestClient(create_app(_configured(tmp_path), autorun=False))
    assert client.get("/health").status_code == 200
    assert client.get("/stp/queue").status_code == 200


def test_the_token_is_derived_not_the_cookie_secret_itself(tmp_path: Path) -> None:
    """Key separation: holding the API token must not hand over the signing key."""
    token = derive_token(SECRET)
    assert token != SECRET
    assert SECRET not in token
    assert token == derive_token(SECRET)
    assert token != derive_token(SECRET + "!")


def test_the_purpose_label_domain_separates(tmp_path: Path) -> None:
    import hmac
    from hashlib import sha256

    expected = hmac.new(SECRET.encode(), PURPOSE, sha256).hexdigest()
    assert derive_token(SECRET) == expected


def test_missing_configuration_fails_closed(tmp_path: Path) -> None:
    """Losing the credential file must never grant permission to change state."""
    client = TestClient(create_app(tmp_path, autorun=False))
    response = client.post(
        "/stp/dismiss",
        json={"vrn": "ZZ0AAA0004", "sighting_window": "2026-07-01/2026-07-01"},
    )
    assert response.status_code == 503


def test_require_token_true_fails_closed_without_a_secret(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path, autorun=False, require_token=True))
    response = client.post(
        "/stp/dismiss",
        json={"vrn": "ZZ0AAA0004", "sighting_window": "2026-07-01/2026-07-01"},
    )
    assert response.status_code == 503


@pytest.mark.parametrize("path", ["/match/accept", "/match/reject", "/match/edit"])
def test_every_review_write_is_gated(tmp_path: Path, path: str) -> None:
    client = TestClient(create_app(_configured(tmp_path), autorun=False))
    response = client.post(
        path,
        json={
            "source_id": "rto",
            "source_relation": "owner",
            "source_attribute": "city",
            "global_relation": "Owner",
            "global_attribute": "address",
        },
    )
    assert response.status_code == 401


def test_configuration_loss_does_not_disable_authorization(tmp_path: Path) -> None:
    root = _configured(tmp_path)
    client = TestClient(create_app(root, autorun=False))
    (root / ".env").unlink()
    response = client.post("/match/run")
    assert response.status_code == 503


def test_non_ascii_token_is_refused_without_server_error() -> None:
    from common.apitoken import matches

    assert not matches("\u2603", derive_token(SECRET))
