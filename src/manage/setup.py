"""First-run runtime-secret creation (`SETU-0053`, `D-041`)."""

from __future__ import annotations

import getpass
import os
import re
import secrets
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

from gui.auth import OperatorAuth, hash_password
from manage.errors import ManagerError
from runtime_config import ENV_FILE, RuntimeConfigError, load_runtime_values

DATABASE_SECRET_KEYS: Final[frozenset[str]] = frozenset(
    {
        "SETU_PG_ADMIN_PASSWORD",
        "SETU_MARIADB_ROOT_PASSWORD",
        "SETU_RTO_PASSWORD",
        "SETU_INSURANCE_PASSWORD",
    }
)
GUI_ENV_KEYS: Final[frozenset[str]] = frozenset(
    {
        "GUI_OPERATOR_USER",
        "GUI_OPERATOR_PASSWORD_HASH",
        "GUI_OPERATOR_SECRET",
    }
)
SENSITIVE_ENV_KEYS: Final[frozenset[str]] = (
    DATABASE_SECRET_KEYS | GUI_ENV_KEYS | {"GUI_OPERATOR_PASS"}
)
MIN_OPERATOR_PASSWORD: Final[int] = 14
USERNAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@+-]{2,127}$")

_PUBLIC_VALUES: Final[dict[str, str]] = {
    "SETU_PG_ADMIN_USER": "setu_admin",
    "SETU_PG_ADMIN_DATABASE": "setu_admin",
    "SETU_PG_HOST": "127.0.0.1",
    "SETU_PG_PORT": "7106",
    "SETU_MARIADB_HOST": "127.0.0.1",
    "SETU_MARIADB_PORT": "7107",
    "SETU_RTO_USER": "setu_rto",
    "SETU_RTO_DATABASE": "setu_rto",
    "SETU_INSURANCE_USER": "setu_insurance",
    "SETU_INSURANCE_DATABASE": "setu_insurance",
    "SETU_ANPR_PATH": "var/db/anpr.sqlite",
    "SETU_THEFT_PATH": "var/db/theft.sqlite",
    "SETU_MORTH_PATH": "var/db/morth",
}
_ORDER: Final[tuple[str, ...]] = (
    "SETU_PG_ADMIN_USER",
    "SETU_PG_ADMIN_PASSWORD",
    "SETU_PG_ADMIN_DATABASE",
    "SETU_PG_HOST",
    "SETU_PG_PORT",
    "SETU_MARIADB_ROOT_PASSWORD",
    "SETU_MARIADB_HOST",
    "SETU_MARIADB_PORT",
    "SETU_RTO_USER",
    "SETU_RTO_PASSWORD",
    "SETU_RTO_DATABASE",
    "SETU_INSURANCE_USER",
    "SETU_INSURANCE_PASSWORD",
    "SETU_INSURANCE_DATABASE",
    "SETU_ANPR_PATH",
    "SETU_THEFT_PATH",
    "SETU_MORTH_PATH",
    "GUI_OPERATOR_USER",
    "GUI_OPERATOR_PASSWORD_HASH",
    "GUI_OPERATOR_SECRET",
)


class ConfigurationError(ManagerError):
    """First-run configuration cannot be created or safely consumed."""


def _validated_username(value: str) -> str:
    username = value.strip()
    if not USERNAME_RE.fullmatch(username):
        raise ConfigurationError(
            "operator username must be 3-128 letters, digits, or . _ @ + - characters"
        )
    return username


def _validate_password(username: str, password: str) -> None:
    if len(password) < MIN_OPERATOR_PASSWORD:
        raise ConfigurationError(
            f"operator password must contain at least {MIN_OPERATOR_PASSWORD} characters"
        )
    if password.casefold() == username.casefold():
        raise ConfigurationError("operator password must differ from the username")


def _configuration_values(
    username: str,
    password: str,
    *,
    token_factory: Callable[[int], str] = secrets.token_urlsafe,
) -> dict[str, str]:
    held_user = _validated_username(username)
    _validate_password(held_user, password)
    values = dict(_PUBLIC_VALUES)
    generated = {key: token_factory(32) for key in sorted(DATABASE_SECRET_KEYS)}
    if len(set(generated.values())) != len(generated):
        raise ConfigurationError("secret generator returned duplicate database credentials")
    values.update(generated)
    values.update(
        {
            "GUI_OPERATOR_USER": held_user,
            "GUI_OPERATOR_PASSWORD_HASH": hash_password(password),
            "GUI_OPERATOR_SECRET": token_factory(48),
        }
    )
    return values


def _render(values: Mapping[str, str]) -> str:
    return "\n".join(f"{key}={values[key]}" for key in _ORDER) + "\n"


def write_configuration(app_root: Path, username: str, password: str) -> Path:
    """Atomically create `.env` mode 0600; never replace an owner-controlled file."""
    app_root.mkdir(parents=True, exist_ok=True)
    destination = app_root / ENV_FILE
    if destination.exists():
        raise ConfigurationError(f"{destination} already exists; refusing to overwrite it")
    values = _configuration_values(username, password)
    temporary = app_root / f".{ENV_FILE}.{secrets.token_hex(8)}.tmp"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(_render(values))
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary, destination)
    except FileExistsError as exc:
        raise ConfigurationError(
            f"{destination} already exists; refusing to overwrite it"
        ) from exc
    finally:
        temporary.unlink(missing_ok=True)
    destination.chmod(0o600)
    return destination


def configure_interactive(
    app_root: Path,
    *,
    input_fn: Callable[[str], str] = input,
    password_fn: Callable[[str], str] = getpass.getpass,
) -> Path:
    username = input_fn("Operator username: ")
    password = password_fn("Operator password (14+ characters): ")
    confirmation = password_fn("Confirm operator password: ")
    if password != confirmation:
        raise ConfigurationError("operator passwords did not match")
    return write_configuration(app_root, username, password)


def operator_environment(app_root: Path) -> dict[str, str]:
    try:
        values = load_runtime_values(app_root, GUI_ENV_KEYS)
        OperatorAuth.from_mapping(values)
    except (RuntimeConfigError, ValueError) as exc:
        raise ConfigurationError(str(exc)) from exc
    return values


def require_configuration(app_root: Path) -> None:
    try:
        from sources.settings import SettingsError, load_settings

        load_settings(app_root)
        operator_environment(app_root)
    except (RuntimeConfigError, SettingsError, ValueError) as exc:
        raise ConfigurationError(str(exc)) from exc


def role_configuration(role: str, environ: Mapping[str, str]) -> dict[str, str]:
    """Main receives no database credentials; a source gets only its own real ones."""
    if role == "main":
        missing = [key for key in GUI_ENV_KEYS if not environ.get(key)]
        if missing:
            raise ConfigurationError("run the Docker configure command before starting main")
        return {key: environ[key] for key in sorted(GUI_ENV_KEYS)}
    if role not in {"anpr", "theft", "insurance", "rto", "morth"}:
        raise ConfigurationError("choose main/anpr/theft/insurance/rto/morth")
    # Settings currently validates four independent secrets even for a file store.
    # Unused ones are freshly generated placeholders, never another source's credentials.
    values = _configuration_values("container-source", secrets.token_urlsafe(24))
    for key in GUI_ENV_KEYS:
        values.pop(key)
    prefixes = {"insurance": ("SETU_MARIADB_", "SETU_INSURANCE_"),
                "rto": ("SETU_PG_", "SETU_RTO_")}.get(role, ())
    for key, value in environ.items():
        if prefixes and key.startswith(prefixes):
            values[key] = value
    return values


def write_container_configuration(root: Path, role: str, environ: Mapping[str, str]) -> None:
    values = role_configuration(role, environ)
    target = root / ENV_FILE
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as output:
        output.write("\n".join(f"{key}={value}" for key, value in values.items()) + "\n")
    target.chmod(0o600)


def _publish_runtime_env(path: Path, output: Path) -> None:
    from runtime_config import parse_env_file

    values = parse_env_file(path.read_text())
    # Preserve literal values when Compose processes its env file.
    path.write_text("\n".join(f"{key}='{value}'" for key, value in values.items()) + "\n")
    path.rename(output / "runtime.env")


def configure_container_interactive(output: Path) -> None:
    if (output / "runtime.env").exists():
        raise ConfigurationError("runtime.env already exists; keep existing credentials")
    _publish_runtime_env(configure_interactive(output), output)


def configure_container_generated(output: Path, username: str = "admin") -> str:
    """Create `runtime.env` without a prompt; return the generated passphrase to show once.

    For unattended setup scripts. The file holds only the passphrase's hash, so the value
    returned here is the sole copy of the passphrase: the caller prints it and stores nothing.
    """
    if (output / "runtime.env").exists():
        raise ConfigurationError("runtime.env already exists; keep existing credentials")
    password = secrets.token_urlsafe(18)
    _publish_runtime_env(write_configuration(output, username, password), output)
    return password


SECRETS_RELATIVE = Path("var") / "secrets"
ENGINE_SECRETS: Final[dict[str, tuple[str, ...]]] = {
    "insurance": ("SETU_MARIADB_ROOT_PASSWORD", "SETU_INSURANCE_PASSWORD"),
    "rto": ("SETU_PG_ADMIN_PASSWORD", "SETU_RTO_PASSWORD"),
}


def ensure_engine_secrets(root: Path, role: str) -> dict[str, str]:
    """Generate this laptop's own database passwords, once, into its own volume.

    `D-048` removes the host-side env file, and the alternative — a password written into
    the compose file — would be a bundled credential shared by every checkout of the
    repository. These never leave the laptop that generated them, and the engine container
    reads the same files rather than being handed a copy.

    This lives here rather than beside the container code because credentials have exactly
    one door (`ARCHITECTURE.md` §6): naming a `SETU_*` key anywhere else is a test failure,
    and that guard is worth more than the convenience of keeping it next to its caller.
    """
    directory = root / SECRETS_RELATIVE
    values: dict[str, str] = {}
    for key in ENGINE_SECRETS.get(role, ()):
        path = directory / key
        if not path.exists():
            directory.mkdir(parents=True, exist_ok=True)
            path.write_text(secrets.token_urlsafe(24))
            path.chmod(0o600)
        values[key] = path.read_text().strip()
    return values
