"""Repository guards for secret material (`SETU-0053`, `D-041`)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2]

PRIVATE_KEY = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")
CREDENTIAL_URL = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s/:]+:[^\s/@]+@")
PROVIDER_TOKEN = re.compile(
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    r"|\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"
    r"|\bAIza[0-9A-Za-z_-]{30,}\b"
    r"|\bxox[baprs]-[0-9A-Za-z-]{10,}\b"
)
SETU_LITERAL = re.compile(
    r"(?m)(?:DEFAULT_(?:PASSWORD|SECRET)|SETU_[A-Z0-9_]*PASSWORD|"
    r"GUI_OPERATOR_(?:PASS|PASSWORD_HASH|SECRET)|POSTGRES_PASSWORD|"
    r"MARIADB(?:_ROOT)?_PASSWORD)[ \t]*[\"']?[ \t]*[:=][ \t]*"
    r"(?:[\"'][^\"'\r\n]+[\"']|[A-Za-z0-9][A-Za-z0-9@#%_+./:-]*"
    r"[ \t]*(?:#.*)?$)"
)


def _tracked() -> tuple[Path, ...]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=APP_ROOT,
        check=True,
        capture_output=True,
    )
    return tuple(
        APP_ROOT / raw.decode("utf-8")
        for raw in result.stdout.split(b"\0")
        if raw
    )


def test_no_private_secret_file_is_tracked() -> None:
    prohibited_names = {".env", "id_rsa", "id_ed25519"}
    prohibited_suffixes = {".key", ".pem", ".p12", ".pfx"}
    offenders = [
        path.relative_to(APP_ROOT)
        for path in _tracked()
        if path.name in prohibited_names or path.suffix.casefold() in prohibited_suffixes
    ]
    assert offenders == []


def test_tracked_text_has_no_provider_or_generic_secret() -> None:
    offenders: list[str] = []
    for path in _tracked():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if PRIVATE_KEY.search(text):
            offenders.append(f"{path.relative_to(APP_ROOT)}: private key")
        if CREDENTIAL_URL.search(text):
            offenders.append(f"{path.relative_to(APP_ROOT)}: credential URL")
        if PROVIDER_TOKEN.search(text):
            offenders.append(f"{path.relative_to(APP_ROOT)}: provider token")
        if "tests" not in path.relative_to(APP_ROOT).parts and SETU_LITERAL.search(text):
            offenders.append(f"{path.relative_to(APP_ROOT)}: credential literal")
    assert offenders == []


def test_compose_secrets_have_no_fallback() -> None:
    compose = (APP_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for key in ("SETU_PG_ADMIN_PASSWORD", "SETU_MARIADB_ROOT_PASSWORD"):
        assert f"${{{key}:?Run bin/setu configure}}" in compose
        assert f"${{{key}:-" not in compose


def test_auth_source_has_no_plaintext_password_mode() -> None:
    auth = (APP_ROOT / "src" / "gui" / "auth.py").read_text(encoding="utf-8")
    assert "DEFAULT_PASSWORD" not in auth
    assert "DEFAULT_SECRET" not in auth
    assert '"GUI_OPERATOR_PASS"' not in auth
    assert "GUI_OPERATOR_PASSWORD_HASH" in auth


def test_redacted_history_scanner_is_pinned() -> None:
    scanner = (APP_ROOT / "bin" / "secret-scan").read_text(encoding="utf-8")
    assert "@sha256:" in scanner
    assert "--log-opts=--all" in scanner
    assert "--redact=100" in scanner
    config = (APP_ROOT / ".gitleaks.toml").read_text(encoding="utf-8")
    assert "useDefault = true" in config
    assert "setu-hardcoded-credential" in config
