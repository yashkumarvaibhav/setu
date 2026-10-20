"""`docs/` is the Part A report (`SETU-0046`). A TA grades files, not chat.

Every pin here is something a stale report would get wrong: the rubric first
line, the roster spelling, the matcher numbers, the screenshot pair, and the
coordination files that must never be copied into the submitted tree.
"""

from __future__ import annotations

import re
from pathlib import Path

from match.config import default_config
from match.global_schema import GLOBAL_RELATIONS, MEDIATED_SCHEMA
from match.gold import GOLD_SET
from match.offline import FIVE_DESCRIPTORS, offline_profiles
from match.wsim import metrics_against_gold, run_matcher
from mediator.normalize import canon_vrn
from sources.generator.catalog import (
    CAMERAS,
    MORTH_CASES,
    SEED,
    TARGET_POLICIES,
    TARGET_READS,
    THEFT_REPORTS,
)

APP_ROOT = Path(__file__).resolve().parents[2]
DOCS = APP_ROOT / "docs"
README = DOCS / "README.md"
APP_README = APP_ROOT / "README.md"
SCREENSHOTS = DOCS / "screenshots"
FIGURES = DOCS / "figures"
COORD_SUBMISSION = APP_ROOT.parent / "SUBMISSION.md"

# Copied from SUBMISSION.md — the single roster. A name spelled two ways
# across eight files is an avoidable way to look careless.
ROSTER: tuple[tuple[str, str, str], ...] = (
    ("Yash Kumar Vaibhav", "MT25091", "Team lead"),
    ("Harsha Verma", "MT25024", "Member"),
    ("Priyanshu", "MT25077", "Member"),
    ("Pinaksh Kumar Jha", "MT25075", "Member"),
)

FIRST_LINES = {
    "01-scope.md": "**Rubric item 1 — define the scope of work.**",
    "02-innovation.md": "**Rubric item 2 — new / innovative aspects.**",
    "03-schemas.md": "**Rubric item 3 — the schemas of the data sources.**",
    "04-data.md": "**Rubric item 4 — populating the data sources.**",
    "05-matching-mapping.md": "**Rubric item 5 — schema matching / mapping algorithm.**",
    "06-federation.md": "**Rubric item 6 — SQL decomposition and federation.**",
    "07-communication.md": (
        "**Rubric item 7 — establishing the communication between the data sources.**"
    ),
    "08-gui-demo.md": "**Rubric item 8 — query-result integration and GUI.**",
}

SCREENS = ("s1-search", "s2-360", "s3-trace", "s4-review", "s5-dashboard")
THEMES = ("light", "dark")

FORBIDDEN_NAMES = frozenset(
    {
        "AGENTS.md",
        "CLAUDE.md",
        "START.md",
        "PROMPTS.md",
        "SUBMISSION.md",
        "setu_design.md",
        "ARCHITECTURE.md",
        "UIUX.md",
        "TRACEABILITY.md",
        "TASKS.tsv",
        "DECISIONS.md",
        "OWNER.md",
    }
)

_ROSTER_ROW = re.compile(r"^\| ([^|]+) \| (MT\d+) \| ([^|]+) \|\s*$")


def _roster_files() -> tuple[Path, ...]:
    numbered = tuple(DOCS / name for name in FIRST_LINES)
    return (*numbered, README, APP_README)


def _parse_roster_table(text: str) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    for line in text.splitlines():
        match = _ROSTER_ROW.match(line)
        if match is None:
            continue
        rows.append(
            (match.group(1).strip(), match.group(2).strip(), match.group(3).strip())
        )
    return rows


def test_eight_documents_exist_and_state_their_rubric_item_first() -> None:
    """A TA grading item 5 should not have to search for where matching is described."""
    for name, first in FIRST_LINES.items():
        path = DOCS / name
        assert path.is_file(), name
        assert path.read_text(encoding="utf-8").splitlines()[0] == first, name


def test_readme_maps_all_eight_rubric_items_to_files() -> None:
    text = README.read_text(encoding="utf-8")
    for index, name in enumerate(FIRST_LINES, start=1):
        assert name in text, name
        assert f"| {index} |" in text, index


def test_roster_matches_submission_and_is_spelled_the_same_everywhere() -> None:
    if COORD_SUBMISSION.is_file():
        submitted = tuple(_parse_roster_table(COORD_SUBMISSION.read_text(encoding="utf-8")))
        assert submitted == ROSTER

    for path in _roster_files():
        text = path.read_text(encoding="utf-8")
        found = _parse_roster_table(text)
        assert found, f"{path.relative_to(APP_ROOT)} has no roster table"
        assert tuple(found) == ROSTER, path.name
        for name, roll, _role in ROSTER:
            assert name in text, f"{path.name} missing {name}"
            assert roll in text, f"{path.name} missing {roll}"


def test_no_coordination_file_is_copied_into_docs() -> None:
    names = {path.name for path in DOCS.rglob("*") if path.is_file()}
    leaked = names & FORBIDDEN_NAMES
    assert not leaked, leaked
    assert not (DOCS / "part-b" / "laptops").exists(), "Personal setup cards belong outside app"
    handoffs = {name for name in names if name.upper().endswith("HANDOFF.MD")}
    assert not handoffs, f"Session handoffs belong outside app: {handoffs}"
    for path in DOCS.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        assert "Co-Authored-By" not in text
        assert "Generated with" not in text


def test_screenshots_exist_for_every_screen_in_both_themes() -> None:
    for screen in SCREENS:
        for theme in THEMES:
            path = SCREENSHOTS / f"{screen}-{theme}.png"
            assert path.is_file(), path.name
            assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", path.name
            assert f"{screen}-{theme}.png" in (DOCS / "08-gui-demo.md").read_text(
                encoding="utf-8"
            )


def test_matcher_numbers_in_the_reports_match_the_running_matcher() -> None:
    """Regenerate precision/recall and diff them into 05 and 08."""
    result = run_matcher(
        FIVE_DESCRIPTORS,
        MEDIATED_SCHEMA,
        profiles=offline_profiles(),
        config=default_config(APP_ROOT),
        normalize=canon_vrn,
    )
    metrics = metrics_against_gold(result)
    precision = f"{metrics.precision:.3f}"
    recall = f"{metrics.recall:.3f}"
    mapping = (DOCS / "05-matching-mapping.md").read_text(encoding="utf-8")
    demo = (DOCS / "08-gui-demo.md").read_text(encoding="utf-8")
    innovation = (DOCS / "02-innovation.md").read_text(encoding="utf-8")
    assert f"precision  {precision}" in mapping
    assert f"recall     {recall}" in mapping
    assert precision in demo
    assert recall in demo
    assert precision in innovation
    assert recall in innovation
    assert metrics.labelled == len(GOLD_SET) == 60
    config = default_config(APP_ROOT)
    for line in (
        f"w_L = {config.w_L:.2f}",
        f"w_S = {config.w_S:.2f}",
        f"w_I = {config.w_I:.2f}",
    ):
        assert line in mapping


def test_seed_counts_in_the_data_report_match_the_generator() -> None:
    """04 is the seed. Live morth may hold one extra STP case; that is not the corpus."""
    text = (DOCS / "04-data.md").read_text(encoding="utf-8")
    assert f"`{SEED}`" in text
    assert f"`plate_reads` {TARGET_READS}" in text
    assert f"`cameras` {CAMERAS}" in text
    assert f"`policy` {TARGET_POLICIES}" in text
    assert f"`theft_report` {THEFT_REPORTS}" in text
    assert f"`enforcement_case` {MORTH_CASES}" in text


def test_scope_states_non_goals_as_choices_and_does_not_claim_five_engines() -> None:
    text = (DOCS / "01-scope.md").read_text(encoding="utf-8")
    assert "Not a data warehouse" in text
    assert "Not an OCR system" in text
    assert "Not a prediction system" in text
    assert "Not a real government integration" in text
    assert "No LLM" in text
    assert "four" in text.lower()
    assert "fifth engine" in text
    assert "INSUFFICIENT_EVIDENCE" in text
    assert "C§1.3" in text
    assert "C§12" in text


def test_innovation_has_seven_checkable_claims_each_with_a_demo_step() -> None:
    text = (DOCS / "02-innovation.md").read_text(encoding="utf-8")
    for claim in range(1, 8):
        assert f"### Claim {claim}" in text, claim
    for section in ("§14.2", "§15", "§13.3", "§8.3", "§16", "§10.2", "§18"):
        assert section in text, section
    for step in range(1, 11):
        if step in {2, 4, 5, 6, 7, 9, 10}:
            assert f"demo step {step}" in text.lower() or f"Demo step {step}" in text


def test_gui_demo_names_the_ten_demo_steps_and_the_named_fixtures() -> None:
    text = (DOCS / "08-gui-demo.md").read_text(encoding="utf-8")
    for step in range(1, 11):
        assert f"### Step {step}" in text, step
    for plate in (
        "ZZ0AAA0001",
        "ZZ0AAA0004",
        "ZZ0AAA0009",
        "ZZ0AAA0010",
    ):
        assert plate in text, plate
    assert "INSUFFICIENT_EVIDENCE" in text
    assert "bin/setu stop insurance" in text
    assert "http://127.0.0.1:7200" in text
    readme = APP_README.read_text(encoding="utf-8")
    assert "bin/setu configure" in readme
    assert "bin/setu start" in readme
    assert "bin/setu inspect" in readme
    assert "bin/setu seed" in readme
    configure_at = readme.find("bin/setu configure")
    provision_at = readme.find("bin/setu provision")
    seed_at = readme.find("bin/setu seed")
    up_at = readme.find("bin/setu up")
    assert 0 <= configure_at < provision_at < seed_at < up_at


def test_architecture_and_global_schema_diagrams_are_present_and_generated() -> None:
    from manage.global_diagram import render_global

    architecture = (FIGURES / "architecture.md").read_text(encoding="utf-8")
    global_text = (FIGURES / "global-schema.md").read_text(encoding="utf-8")
    assert "```mermaid" in architecture
    assert "7100" in architecture and "7200" in architecture
    assert "NO DB CREDENTIALS" in architecture
    assert "SQLite" in architecture and "MariaDB" in architecture
    assert "PostgreSQL" in architecture
    assert global_text == render_global()
    for relation in GLOBAL_RELATIONS:
        assert relation in global_text, relation
    assert "||--" not in global_text.split("```mermaid", 1)[1]
    assert "verdict" not in global_text.split("```mermaid", 1)[1].lower()
