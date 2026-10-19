"""SETU-0068 /match/evidence: the two-minute justification of the matching method.

The page renders docs/part-b/match-evidence.json, a summary published from the raw
benchmark results. Request code never reads benchmarks/ (labels stay offline).
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gui.app import create_app

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/part-b/match-evidence.json"
sys.path.insert(0, str(ROOT / "tools"))


@pytest.fixture(scope="module")
def evidence() -> dict:
    return json.loads(EVIDENCE.read_text())


@pytest.fixture(scope="module")
def page() -> str:
    response = TestClient(create_app(require_login=False)).get("/match/evidence")
    assert response.status_code == 200, response.text
    return response.text


def test_published_summary_is_regenerated_exactly_from_raw_results(evidence: dict) -> None:
    from matchbench import publish

    assert publish.build(ROOT / "benchmarks/part-b/match-v1") == evidence


def test_summary_carries_no_entity_labels_or_split_membership(evidence: dict) -> None:
    text = json.dumps(evidence)
    assert not re.search(r"vehicle-\d{3}|FIXTURE_B|\"split\":", text)


def test_headline_table_leads_with_every_method_and_the_three_measures(
    page: str, evidence: dict
) -> None:
    table = page[page.index('id="headline"') :]
    table = table[: table.index("</table>")]
    for row in evidence["headline"]:
        assert row["label"] in table
    for heading in ("Top-1", "Recall@3", "Forward F1", "Reverse F1"):
        assert heading in table
    # The headline precedes the explanation.
    assert page.index('id="headline"') < page.index('id="why"')


def test_chosen_method_why_and_honest_tie(page: str, evidence: dict) -> None:
    chosen = evidence["chosen"]
    why = page[page.index('id="why"') :]
    assert chosen["label"] in why and str(chosen["threshold"]) in why
    assert "validation" in why.lower() and "test" in why.lower()
    if evidence["separation"]["not_separable_from"]:
        assert "cannot separate" in page
    assert f"{evidence['counts']['test_entities']} vehicles" in page
    assert re.search(r"\[0\.\d{2}, [01]\.\d{2}\]", page), "confidence intervals are shown"


def test_every_losing_measure_has_a_corpus_backed_failure_note(page: str, evidence: dict) -> None:
    section = page[page.index('id="failures"') :]
    for note in evidence["failures"]:
        assert note["label"] in section
        assert note["example"]["query"] in section


def test_ablations_dense_query_and_links(page: str, evidence: dict) -> None:
    for anchor in ("context", "blocking", "ocr", "dense", "slices"):
        assert f'id="{anchor}"' in page
    assert f"{evidence['dense']['frozen']['evidence_links']:,}" in page
    assert 'href="/match/evidence.json"' in page
    assert "benchmarks/part-b/match-v1/test.json" in page
    assert "uv run python tools/match_benchmark.py reproduce" in page


def test_machine_readable_summary_is_served(evidence: dict) -> None:
    response = TestClient(create_app(require_login=False)).get("/match/evidence.json")
    assert response.status_code == 200
    assert response.json() == evidence


def test_missing_summary_is_an_explicit_state(tmp_path: Path) -> None:
    (tmp_path / "docs/part-b").mkdir(parents=True)
    shutil.copytree(ROOT / "config", tmp_path / "config")
    client = TestClient(create_app(require_login=False, app_root=tmp_path))
    response = client.get("/match/evidence")
    assert response.status_code == 503
    assert "Benchmark evidence is not published" in response.text
    assert client.get("/match/evidence.json").status_code == 503


def test_evidence_page_requires_the_operator_session() -> None:
    from gui.auth import OperatorAuth, hash_password

    gate = OperatorAuth(
        "test-operator",
        hash_password("synthetic-test-password"),
        "synthetic-operator-test-secret-only-123456789",
        True,
    )
    client = TestClient(create_app(operator_auth=gate), follow_redirects=False)
    response = client.get("/match/evidence")
    assert response.status_code in (303, 307) and "/login" in response.headers["location"]
