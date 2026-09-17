"""Shared secret for the mediator's state-changing routes (`D-040`, `D-041`).

The GUI is behind an operator login, but the mediator is a separate process on its
own port and had no gate of its own. Everything on the box could therefore file a
MoRTH enforcement case with one unauthenticated `POST`, which makes the login a
front door beside an open window.

Reads stay open: they are loopback-only and the trace, queue and match screens are
the demonstration. Writes — filing a case, accepting a correspondence — require this
token.

**No new configuration key.** The token is *derived* from `GUI_OPERATOR_SECRET`,
which every configured install already has, so an install that already ran
`bin/setu configure` gains the gate without reconfiguring and without a second
secret to keep in step. It is derived rather than reused: HMAC under a fixed,
purpose-naming label gives key separation, so holding the API token tells you
nothing about the cookie-signing key and a change to either would not be mistaken
for the other.
"""

from __future__ import annotations

import hmac
from hashlib import sha256
from pathlib import Path
from typing import Final

from runtime_config import RuntimeConfigError, load_runtime_values

HEADER: Final[str] = "X-Setu-Token"
SECRET_KEY: Final[str] = "GUI_OPERATOR_SECRET"
PURPOSE: Final[bytes] = b"setu-mediator-api-v1"
"""Domain-separation label. Changing it invalidates every issued token by design."""


class TokenUnavailable(RuntimeError):
    """The install has no operator secret, so no API token can be derived."""


def derive_token(secret: str) -> str:
    """HMAC-SHA256 of the purpose label under the operator secret, hex-encoded."""
    return hmac.new(secret.encode("utf-8"), PURPOSE, sha256).hexdigest()


def api_token(app_root: Path) -> str:
    """Read `GUI_OPERATOR_SECRET` from the private `.env` and derive the token."""
    try:
        values = load_runtime_values(app_root, {SECRET_KEY})
    except RuntimeConfigError as exc:
        raise TokenUnavailable(str(exc)) from exc
    secret = values.get(SECRET_KEY, "").strip()
    if not secret:
        raise TokenUnavailable(
            f"{SECRET_KEY} is missing from .env; run bin/setu configure"
        )
    return derive_token(secret)


def matches(presented: str | None, expected: str) -> bool:
    """Constant-time comparison. A missing header is a mismatch, not an error."""
    if not presented:
        return False
    return hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8"))
