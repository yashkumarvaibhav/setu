"""The isolation invariant, asserted over the whole tree (`SETU-0011`, `§4`, `§6.3`, `§4.7`).

Each source's own test file already checks that *that* source imports no other. This
file is the one that cannot be satisfied by five files each minding their own business:
it walks every module under `src/` and asserts the three boundaries the project is built
on, so a new package added later is covered the day it appears rather than the day
someone remembers to add a test for it.

1. **No source imports another source.** Five stores designed in isolation.
2. **Only `src/runtime_config.py` reads `.env`.** Credentials have one door. A module
   that parses the env file itself is a second door, and nobody audits the second door.
3. **The mediator holds no database credential.** It reaches every source through that
   source's wrapper API and never opens a connection (`§4.7`). This is the boundary that
   makes "adding a source is a registration, not a code change" true rather than claimed.

An agent that "simplifies" any of these has deleted the assignment, so they fail the
build rather than relying on review.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC = APP_ROOT / "src"
SOURCES = SRC / "sources"

SOURCE_IDS = frozenset({"anpr", "insurance", "rto", "theft", "morth"})
DB_DRIVERS = ("psycopg", "pymysql", "sqlite3", "mariadb", "mysql.connector")
# The parser is the one module allowed to read the credential file. The source
# settings and first-run setup modules may declare the names they validate/write;
# the engine launcher may pass the file path to Compose without reading it.
RUNTIME_CONFIG_MODULE = SRC / "runtime_config.py"
CREDENTIAL_MODULES = {
    RUNTIME_CONFIG_MODULE,
    SOURCES / "settings.py",
    SRC / "manage" / "setup.py",
    SRC / "manage" / "engines.py",
}
# What "reading credentials" actually means here: parsing the file, or naming a
# `SETU_*` key. Two things it deliberately does NOT mean, because a rule that fails
# on them gets turned off rather than obeyed:
#
#   * a bare `os.environ` — `manage/procs.py` copies the whole environment to set
#     PYTHONPATH on a child process, and reads no credential doing it. (An earlier
#     version of this test matched ".env" as a substring, which hit `os.environ`.)
#   * CALLING `load_settings` or `ensure_env_file` — that is the one door being used,
#     which is the point. What is forbidden is a second door: another module doing
#     the parsing itself, or reaching for a `SETU_*` key by name.
ENV_MARKERS = ("parse_env_file", "ENV_FILE", '".env"', "'.env'")
SETU_KEY = re.compile(r"\bSETU_[A-Z][A-Z0-9_]*\b")


def _modules(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.module:
                names.append(f".{node.module}")
            elif node.module:
                names.append(node.module)
    return names


def test_no_source_module_imports_another_source() -> None:
    for source in sorted(SOURCE_IDS):
        others = SOURCE_IDS - {source}
        for path in _modules(SOURCES / source):
            for name in _imports(path):
                for other in others:
                    assert not name.startswith(f"sources.{other}"), (
                        f"{path.relative_to(APP_ROOT)} imports {name} — the five sources "
                        "are isolated (§4, §6.3)"
                    )


def test_no_source_module_imports_the_generator() -> None:
    """Only ANPR's B§2/B§9 creation/startup functions may use independent seed truth."""
    image_owner = SOURCES / "anpr" / "images.py"
    for source in sorted(SOURCE_IDS):
        for path in _modules(SOURCES / source):
            tree = ast.parse(path.read_text())
            allowed: set[int] = set()
            if path == image_owner:
                for node in tree.body:
                    if isinstance(node, ast.FunctionDef) and node.name in {
                        "attach_image", "initialize_images"
                    }:
                        allowed.update(id(child) for child in ast.walk(node))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                    "sources.generator"
                ):
                    assert id(node) in allowed and node.module == "sources.generator.plate_images"
                elif isinstance(node, ast.Import):
                    assert not any(a.name.startswith("sources.generator") for a in node.names)


def test_each_source_uses_only_its_own_engine_driver() -> None:
    """A wrapper pointed at the wrong engine is a silent, hard-to-see failure."""
    allowed = {
        "anpr": {"sqlite3"},
        "theft": {"sqlite3"},
        "insurance": {"pymysql"},
        "rto": {"psycopg"},
        "morth": set(),
    }
    for source, permitted in allowed.items():
        for path in _modules(SOURCES / source):
            for name in _imports(path):
                head = name.split(".")[0]
                if head in DB_DRIVERS or head in {"psycopg", "pymysql"}:
                    assert head in permitted, (
                        f"{path.relative_to(APP_ROOT)} imports {name}, but {source} "
                        f"runs on {permitted or 'the filesystem'}"
                    )


def test_only_settings_reads_the_credential_file() -> None:
    """Credentials have exactly one door (`ARCHITECTURE.md` §6)."""
    offenders: list[str] = []
    for path in _modules(SRC):
        if path in CREDENTIAL_MODULES:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            hit = SETU_KEY.search(stripped) or any(m in stripped for m in ENV_MARKERS)
            if hit:
                offenders.append(f"{path.relative_to(APP_ROOT)}: {stripped[:80]}")
    assert not offenders, (
        "only runtime_config plus the two declared credential consumers may name it; "
        "these also do:\n  " + "\n  ".join(sorted(set(offenders)))
    )


def test_the_mediator_holds_no_database_credential() -> None:
    """`§4.7` — the mediator reaches sources only through their wrapper APIs."""
    mediator = SRC / "mediator"
    if not mediator.is_dir():
        return
    for path in _modules(mediator):
        text = path.read_text(encoding="utf-8")
        for name in _imports(path):
            head = name.split(".")[0]
            assert head not in DB_DRIVERS, (
                f"{path.relative_to(APP_ROOT)} imports the database driver {name} — "
                "the mediator holds zero database credentials (§4.7)"
            )
            assert not name.startswith("sources."), (
                f"{path.relative_to(APP_ROOT)} imports {name} — the mediator reaches a "
                "source only through its wrapper API (§4.7)"
            )
        assert "DATABASE_URL" not in text, path.relative_to(APP_ROOT)


def test_the_gui_reaches_the_mediator_only_over_http() -> None:
    """ARCHITECTURE.md: the GUI never imports a source, a wrapper, or the mediator."""
    gui = SRC / "gui"
    if not gui.is_dir():
        return
    forbidden_heads = DB_DRIVERS
    for path in _modules(gui):
        for name in _imports(path):
            head = name.split(".")[0]
            assert not name.startswith("sources."), (
                f"{path.relative_to(APP_ROOT)} imports {name}"
            )
            assert not name.startswith("mediator."), (
                f"{path.relative_to(APP_ROOT)} imports {name} — call the mediator over HTTP"
            )
            assert not name.startswith("wrappers."), (
                f"{path.relative_to(APP_ROOT)} imports {name}"
            )
            assert head not in forbidden_heads, (
                f"{path.relative_to(APP_ROOT)} imports the database driver {name}"
            )


def test_the_mediator_never_imports_the_operator_tools() -> None:
    """`bin/setu inspect` opens all five stores; it is the operator's tool, not the mediator's."""
    mediator = SRC / "mediator"
    if not mediator.is_dir():
        return
    for path in _modules(mediator):
        for name in _imports(path):
            assert not name.startswith("manage."), (
                f"{path.relative_to(APP_ROOT)} imports {name} — manage/ holds credentials "
                "for all five stores and the mediator must hold none (§4.7)"
            )
