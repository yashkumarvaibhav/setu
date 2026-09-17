"""Dashboard maintenance uses the mediator API, never a direct store connection."""

from pathlib import Path

import httpx

from common.apitoken import HEADER, TokenUnavailable, api_token
from manage.errors import ManagerError


def rebuild_counts(root: Path, base_url: str) -> str:
    try:
        with httpx.Client(timeout=600.0) as client:
            response = client.post(
                f"{base_url}/matview/refresh",
                json={"mode": "rebuild"},
                headers={HEADER: api_token(root)},
            )
            response.raise_for_status()
    except (httpx.HTTPError, TokenUnavailable) as exc:
        raise ManagerError(f"counts rebuild failed; check mediator/source health: {exc}") from exc
    return response.text
