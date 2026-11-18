"""Single-operator gate for the GUI (`SETU-0051`, `D-040`).

Part A still has one role. This module only decides whether that operator is
signed in. It adds no second identity, no registration, and no runtime
dependency: the cookie is HMAC-SHA256 over stdlib.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass

COOKIE_NAME = "setu_operator"
SESSION_MAX_AGE = 12 * 60 * 60
# Where a sign-in with no (or an unsafe) destination lands: the overview, so a new
# operator sees what the tool is for before choosing a screen.
DEFAULT_DESTINATION = "/home"
PASSWORD_SCHEME = "pbkdf2_sha256"
PASSWORD_ITERATIONS = 600_000

_PUBLIC_EXACT = frozenset({"/", "/login", "/logout", "/health"})
_PUBLIC_PREFIX = ("/static/",)


class AuthConfigurationError(ValueError):
    """The operator gate has no safe runtime configuration."""


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def secrets_match(offered: str, expected: str) -> bool:
    """Length-independent comparison so a short username cannot raise."""
    return hmac.compare_digest(_digest(offered), _digest(expected))


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    held_salt = secrets.token_bytes(16) if salt is None else salt
    derived = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        held_salt,
        PASSWORD_ITERATIONS,
    )
    return (
        f"{PASSWORD_SCHEME}:{PASSWORD_ITERATIONS}"
        f":{held_salt.hex()}:{derived.hex()}"
    )


def _password_hash_parts(encoded: str) -> tuple[int, bytes, bytes]:
    try:
        scheme, iterations_raw, salt_raw, digest_raw = encoded.split(":", 3)
        iterations = int(iterations_raw)
        salt = bytes.fromhex(salt_raw)
        digest = bytes.fromhex(digest_raw)
    except (TypeError, ValueError) as exc:
        raise AuthConfigurationError("GUI_OPERATOR_PASSWORD_HASH is malformed") from exc
    if scheme != PASSWORD_SCHEME or iterations != PASSWORD_ITERATIONS:
        raise AuthConfigurationError("GUI_OPERATOR_PASSWORD_HASH uses an unsupported scheme")
    if len(salt) != 16 or len(digest) != 32:
        raise AuthConfigurationError("GUI_OPERATOR_PASSWORD_HASH is malformed")
    return iterations, salt, digest


def password_matches(offered: str, encoded: str) -> bool:
    iterations, salt, expected = _password_hash_parts(encoded)
    actual = hashlib.pbkdf2_hmac(
        "sha256",
        offered.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(actual, expected)


def safe_next(raw: str) -> str:
    candidate = raw.strip() or DEFAULT_DESTINATION
    if not candidate.startswith("/") or candidate.startswith("//"):
        return DEFAULT_DESTINATION
    if "\\" in candidate:
        return DEFAULT_DESTINATION
    return candidate


def is_public_path(path: str) -> bool:
    if path in _PUBLIC_EXACT:
        return True
    return path.startswith(_PUBLIC_PREFIX)


@dataclass(frozen=True)
class OperatorAuth:
    username: str
    password_hash: str
    secret: str
    require_login: bool

    @classmethod
    def from_env(cls, *, require_login: bool = True) -> OperatorAuth:
        return cls.from_mapping(os.environ, require_login=require_login)

    @classmethod
    def from_mapping(
        cls,
        values: Mapping[str, str],
        *,
        require_login: bool = True,
    ) -> OperatorAuth:
        required = (
            "GUI_OPERATOR_USER",
            "GUI_OPERATOR_PASSWORD_HASH",
            "GUI_OPERATOR_SECRET",
        )
        missing = [name for name in required if not values.get(name, "").strip()]
        if missing:
            raise AuthConfigurationError(
                "missing operator configuration: "
                + ", ".join(missing)
                + "; run bin/setu configure"
            )
        username = values["GUI_OPERATOR_USER"].strip()
        password_hash = values["GUI_OPERATOR_PASSWORD_HASH"].strip()
        secret = values["GUI_OPERATOR_SECRET"].strip()
        _password_hash_parts(password_hash)
        if len(secret) < 32:
            raise AuthConfigurationError(
                "GUI_OPERATOR_SECRET must contain at least 32 characters"
            )
        return cls(
            username=username,
            password_hash=password_hash,
            secret=secret,
            require_login=require_login,
        )

    @classmethod
    def disabled(cls) -> OperatorAuth:
        return cls(username="", password_hash="", secret="", require_login=False)

    def accepted(self, username: str, password: str) -> bool:
        if not self.require_login:
            return False
        user_ok = secrets_match(username.strip(), self.username)
        pass_ok = password_matches(password, self.password_hash)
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
