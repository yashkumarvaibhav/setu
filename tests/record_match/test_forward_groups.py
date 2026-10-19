"""SETU-0068 item 6: forward results list registered vehicles before unresolved records.

Live finding: for the noisy read ZZOABA006O the forward view ranked an ANPR read that is
identical to the query, and theft spellings, above the registered vehicle ZZ-0A-BA-0060.
Rank scores stay as they are (they are evidence); only the grouping changes.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_five_search import NOISY, TARGET, snapshots

from common.records import QueryInput
from record_match.five import rank_all
from record_match.rank import load_config

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "src/gui/static/match_results.js"


def test_forward_lists_every_vehicle_before_any_unresolved_record() -> None:
    result = rank_all((QueryInput(text=NOISY),), snapshots(), load_config(ROOT))
    kinds = [c.identity_kind for c in result.candidates]
    assert "unresolved" in kinds and "vehicle" in kinds
    first_unresolved = kinds.index("unresolved")
    assert all(k == "unresolved" for k in kinds[first_unresolved:])
    top = result.candidates[0]
    assert top.identity_kind == "vehicle" and top.plate.comparison == TARGET
    # The identical ANPR read still carries the higher rank score; it is only grouped later.
    identical = next(c for c in result.candidates if c.plate.raw == NOISY)
    assert identical.identity_kind == "unresolved" and identical.rank_score > top.rank_score


def test_each_group_keeps_rank_order_and_reverse_order_is_unchanged() -> None:
    cfg = load_config(ROOT)
    forward = rank_all((QueryInput(text=NOISY),), snapshots(), cfg)
    for kind in ("vehicle", "unresolved"):
        scores = [c.rank_score for c in forward.candidates if c.identity_kind == kind]
        assert scores == sorted(scores, reverse=True)
    reverse = rank_all((QueryInput(text=TARGET),), snapshots(), cfg, reverse=True)
    scores = [c.rank_score for c in reverse.candidates]
    assert scores == sorted(scores, reverse=True)


NODE_PROBE = """
const fs = require('fs');
global.window = {};
global.performance = {now: () => 0};
global.document = {querySelectorAll: () => [], querySelector: () => null};
eval(fs.readFileSync(process.argv[1], 'utf8'));
const result = JSON.parse(fs.readFileSync(0, 'utf8'));
const groups = window.SetuMatches.groups(result);
process.stdout.write(JSON.stringify(groups.map(g => ({
  kind: g.kind, title: g.title, plates: g.candidates.map(c => c.plate.raw)}))));
"""


def _groups(payload: dict[str, object]) -> list[dict[str, object]]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed; the server-side ordering test still applies")
    done = subprocess.run(
        [node, "-e", NODE_PROBE, str(SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
    )
    return list(json.loads(done.stdout))


def _candidate(raw: str, kind: str, score: float) -> dict[str, object]:
    return {"plate": {"raw": raw}, "identity_kind": kind, "rank_score": score}


def test_browser_groups_vehicles_first_even_when_payload_is_rank_ordered() -> None:
    # An older mediator (or any rank-ordered payload) must still render vehicles first.
    payload = {
        "direction": "forward",
        "candidates": [
            _candidate("ZZOABA006O", "unresolved", 0.75),
            _candidate("zzoaba0060", "unresolved", 0.728),
            _candidate("ZZ-0A-BA-0060", "vehicle", 0.705),
            _candidate("ZZ-0A-AA-0060", "vehicle", 0.6),
        ],
    }
    groups = _groups(payload)
    assert [g["kind"] for g in groups] == ["vehicle", "unresolved"]
    assert groups[0]["plates"] == ["ZZ-0A-BA-0060", "ZZ-0A-AA-0060"]
    assert groups[1]["plates"] == ["ZZOABA006O", "zzoaba0060"]
    assert "Registered vehicles" in str(groups[0]["title"])
    assert "Unresolved" in str(groups[1]["title"])


def test_browser_reverse_view_stays_a_single_record_list() -> None:
    payload = {
        "direction": "reverse",
        "candidates": [_candidate("a", "record", 0.9), _candidate("b", "record", 0.8)],
    }
    groups = _groups(payload)
    assert len(groups) == 1 and groups[0]["plates"] == ["a", "b"]


def test_browser_omits_an_empty_group() -> None:
    payload = {"direction": "forward", "candidates": [_candidate("x", "unresolved", 0.7)]}
    assert [g["kind"] for g in _groups(payload)] == ["unresolved"]
