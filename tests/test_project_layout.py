"""The scaffold's own tests, so the verify command means something from commit one.

These are deliberately about invariants rather than trivia. `§4` and `§6.3` make source
isolation a hard invariant, and the cheapest way for it to erode is for a sixth directory
to appear under `src/sources/` — or for one of the five to quietly disappear into another.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
SRC = APP_ROOT / "src"

# §4 — the five autonomous registries. Named, never counted (AGENTS.md).
SOURCE_IDS = frozenset({"anpr", "insurance", "rto", "theft", "morth"})


def test_python_is_3_12() -> None:
    """D-001 pins 3.12; this box's system Python is 3.10, so uv must be supplying it."""
    assert sys.version_info[:2] == (3, 12), f"expected 3.12, running {sys.version}"


def test_the_five_source_packages_exist_and_are_the_only_ones() -> None:
    """§4, §6.3. A sixth store, or a missing one, changes what the project claims."""
    found = {
        d.name
        for d in (SRC / "sources").iterdir()
        if d.is_dir() and d.name not in {"__pycache__", "generator"}
    }
    assert found == SOURCE_IDS


def test_layout_every_later_task_assumes_is_present() -> None:
    for relative in ("common", "wrappers", "mediator", "gui", "gui/static", "gui/templates"):
        assert (SRC / relative).is_dir(), f"missing src/{relative}"


def test_brand_tokens_are_vendored_with_their_fonts() -> None:
    """The GUI styles only through tokens.css, and it is self-hosted (brand-kit/)."""
    tokens = SRC / "gui" / "static" / "tokens.css"
    assert tokens.is_file(), "src/gui/static/tokens.css is missing"

    css = tokens.read_text(encoding="utf-8")
    referenced = re.findall(r'url\("([^"]+\.woff2)"\)', css)
    assert referenced, "tokens.css declares no @font-face src"
    for ref in referenced:
        assert (tokens.parent / ref).is_file(), f"tokens.css points at a missing font: {ref}"
