"""Single-operator gate for the GUI (`SETU-0051`, `D-040`).

Part A still has one role. This module only decides whether that operator is
signed in. It adds no second identity, no registration, and no runtime
dependency: the cookie is HMAC-SHA256 over stdlib.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from dataclasses import dataclass

COOKIE_NAME = "setu_operator"
SESSION_MAX_AGE = 12 * 60 * 60
DEFAULT_USERNAME = "admin-setu@iiaproject"
DEFAULT_PASSWORD = ""
DEFAULT_SECRET = ""

_PUBLIC_EXACT = frozenset({"/", "/login", "/logout", "/health"})
_PUBLIC_PREFIX = ("/static/",)


def _env(name: str, fallback: str) -> str:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return fallback
    return value


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def secrets_match(offered: str, expected: str) -> bool:
    """Length-independent comparison so a short username cannot raise."""
    return hmac.compare_digest(_digest(offered), _digest(expected))


def safe_next(raw: str) -> str:
    candidate = raw.strip() or "/search"
    if not candidate.startswith("/") or candidate.startswith("//"):
        return "/search"
    if "\\" in candidate:
        return "/search"
    return candidate


def is_public_path(path: str) -> bool:
    if path in _PUBLIC_EXACT:
        return True
    return path.startswith(_PUBLIC_PREFIX)


@dataclass(frozen=True)
class OperatorAuth:
    username: str
    password: str
    secret: str
    require_login: bool

    @classmethod
    def from_env(cls, *, require_login: bool = True) -> OperatorAuth:
        return cls(
            username=_env("GUI_OPERATOR_USER", DEFAULT_USERNAME),
            password=_env("GUI_OPERATOR_PASS", DEFAULT_PASSWORD),
            secret=_env("GUI_OPERATOR_SECRET", DEFAULT_SECRET),
            require_login=require_login,
        )

    def accepted(self, username: str, password: str) -> bool:
        user_ok = secrets_match(username.strip(), self.username)
        pass_ok = secrets_match(password, self.password)
        return user_ok and pass_ok

    def issue(self, username: str, *, now: int | None = None) -> str:
        issued = str(int(time.time() if now is None else now))
        payload = f"{username}|{issued}"
        signature = hmac.new(
            self.secret.encode("utf-8"),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return f"{payload}|{signature}"

    def read(self, token: str | None, *, now: int | None = None) -> str | None:
        if not token:
            return None
        parts = token.split("|")
        if len(parts) != 3:
            return None
        username, issued, signature = parts
        payload = f"{username}|{issued}"
        expected = hmac.new(
            self.secret.encode("utf-8"),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, signature):
            return None
        try:
            age = int(time.time() if now is None else now) - int(issued)
        except ValueError:
            return None
        if age < 0 or age > SESSION_MAX_AGE:
            return None
        return username
