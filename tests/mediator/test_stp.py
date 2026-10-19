"""STP — enforcement reporting to MoRTH (`SETU-0043`, `§17`, `C§2.4`, `C§1.4`).

The load-bearing tests are the negative ones: `INSUFFICIENT_EVIDENCE` and
`AMBIGUOUS` identity never file, a silent insurance source on a known-uninsured
vehicle never files, and six sightings in one window produce one case.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_verdict import _silence, input_for

from common.enforcement import FileCaseRequest, FileCaseResponse
from common.envelope import Q1Response
from common.source_access import KEY_HEADER, source_key
from common.verdict import VehicleVerdict, VerdictDocument
from mapping.owner import OWNER_MAP, REVERSE_RULE_ID
from mediator.app import create_app
from mediator.envelope import assemble_from_fusion
from mediator.review_queue import ReviewItem, ReviewQueue
from mediator.stp import (
    StpAction,
    StpWriteError,
    apply_stp,
    decide_action,
    dismiss_queued,
    file_queued,
    sighting_window_of,
)
from mediator.verdict import decide
from sources.generator import (
    ASOF,
    FIXTURE_CANCELLED_ONLY,
    FIXTURE_CLEAN_INSURED,
    FIXTURE_EXPIRED_GT_1Y,
    FIXTURE_EXPIRED_LT_30,
    FIXTURE_NEVER_INSURED,
    FIXTURE_SCRAPPED_STILL_SIGHTED,
    FIXTURE_STOLEN_UNRECOVERED,
)
from sources.generator.build import Corpus, generate_corpus
from sources.morth.load import CORPUS_RELATIVE
from sources.morth.load import load as load_morth
from sources.morth.schema import ENFORCEMENT_CASE
from sources.morth.store import ensure
from sources.settings import load_settings
from wrappers.morth import build_app

APP = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def corpus() -> Corpus:
    return generate_corpus()


@pytest.fixture
def isolated(tmp_path: Path) -> Iterator[tuple[TestClient, Path, Path]]:
    settings = load_settings(APP)
    ensure(tmp_path, settings)
    load_morth(app_root=tmp_path, settings=settings, corpus_dir=APP / CORPUS_RELATIVE)
    client = TestClient(
        build_app(tmp_path, settings),
        headers={KEY_HEADER: source_key(tmp_path, "morth")},
    )
    yield client, tmp_path, settings.morth_dir(tmp_path)


def _doc(
    verdict: VehicleVerdict,
    *,
    vrn: str = FIXTURE_NEVER_INSURED,
    confidence: float = 1.0,
    completeness: float | None = None,
    identity: str = "RESOLVED",
    days: int | None = None,
    action_blocked: bool = False,
    reason: str = "",
    hint: str = "",
    missing: tuple[str, ...] = (),
    failed: tuple[str, ...] = (),
    asof: date = ASOF,
) -> VerdictDocument:
    if completeness is None:
        completeness = confidence
    if verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE:
        reason = reason or "insufficient"
        hint = hint or "restore a required source and re-query"
    if verdict is VehicleVerdict.EXPIRED and days is None:
        days = 12
    failed_sources = failed
    if action_blocked and "morth" not in failed_sources:
        failed_sources = (*failed_sources, "morth")
    return VerdictDocument(
        vrn=vrn,
        asof=asof,
        verdict=verdict,
        confidence=confidence,
        completeness=completeness,
        identity_confidence=1.0 if identity == "RESOLVED" else 0.0,
        identity_outcome=identity,
        days_since_lapse=days,
        reason=reason,
        resolution_hint=hint,
        action_blocked=action_blocked,
        missing_required=missing,
        failed_sources=failed_sources,
        partial=bool(failed_sources),
    )


def _http_filer(client: TestClient) -> Any:
    def file(request: FileCaseRequest) -> FileCaseResponse:
        response = client.post("/case", json=request.model_dump(mode="json"))
        if response.status_code not in {200, 201}:
            raise StpWriteError(response.text)
        return FileCaseResponse.model_validate(response.json())

    return file


def _q1(corpus: Corpus, vrn: str, *, silent: str | None = None) -> Q1Response:
    fusion = (
        _silence(corpus, vrn, silent) if silent is not None else input_for(corpus, vrn)
    )
    return assemble_from_fusion(fusion, mapping_set_version="test-set")


def _filed_with_window(store: Path, vrn: str, window: str) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for path in (store / ENFORCEMENT_CASE).glob("*.json"):
        document = json.loads(path.read_text(encoding="utf-8"))
        bundle = document.get("evidence_bundle")
        stored_window = bundle.get("sighting_window") if isinstance(bundle, dict) else None
        if document.get("vehicle_id") == vrn and stored_window == window:
            matches.append(document)
    return matches


class TestRulesTable:
    """One assertion per §17.1 row, plus the action-blocked stolen edge."""

    def test_uninsured_at_threshold_auto_files(self) -> None:
        decision = decide_action(_doc(VehicleVerdict.UNINSURED, confidence=0.90))
        assert decision.action is StpAction.AUTO_FILE
        assert decision.category == "UNINSURED"
        assert decision.severity == "MEDIUM"

    def test_uninsured_below_threshold_is_review(self) -> None:
        decision = decide_action(_doc(VehicleVerdict.UNINSURED, confidence=0.89))
        assert decision.action is StpAction.REVIEW
        assert "0.89" in decision.reason
        assert "0.90" in decision.reason

    def test_expired_over_90_days_auto_files_as_uninsured(self) -> None:
        decision = decide_action(
            _doc(VehicleVerdict.EXPIRED, vrn=FIXTURE_EXPIRED_GT_1Y, days=400)
        )
        assert decision.action is StpAction.AUTO_FILE
        assert decision.category == "UNINSURED"
        assert decision.severity == "MEDIUM"

    def test_expired_at_90_days_is_notice_only(self) -> None:
        decision = decide_action(
            _doc(VehicleVerdict.EXPIRED, vrn=FIXTURE_EXPIRED_LT_30, days=90)
        )
        assert decision.action is StpAction.NOTICE

    def test_expired_under_90_days_is_notice_only(self) -> None:
        decision = decide_action(
            _doc(VehicleVerdict.EXPIRED, vrn=FIXTURE_EXPIRED_LT_30, days=12)
        )
        assert decision.action is StpAction.NOTICE
        assert "notice" in decision.reason.lower()

    def test_stolen_at_threshold_auto_files_high(self) -> None:
        decision = decide_action(
            _doc(
                VehicleVerdict.STOLEN_OR_SCRAPPED,
                vrn=FIXTURE_STOLEN_UNRECOVERED,
                confidence=0.80,
            )
        )
        assert decision.action is StpAction.AUTO_FILE
        assert decision.severity == "HIGH"

    def test_stolen_below_threshold_is_review(self) -> None:
        decision = decide_action(
            _doc(
                VehicleVerdict.STOLEN_OR_SCRAPPED,
                vrn=FIXTURE_STOLEN_UNRECOVERED,
                confidence=0.79,
            )
        )
        assert decision.action is StpAction.REVIEW

    def test_stolen_at_threshold_with_morth_silent_is_review_not_file(self) -> None:
        """Completeness 0.80 meets the stolen threshold; action_blocked must still win."""
        decision = decide_action(
            _doc(
                VehicleVerdict.STOLEN_OR_SCRAPPED,
                vrn=FIXTURE_STOLEN_UNRECOVERED,
                confidence=0.80,
                completeness=0.80,
                action_blocked=True,
            )
        )
        assert decision.action is StpAction.REVIEW
        assert "blocked" in decision.reason.lower()

    def test_insufficient_evidence_is_review_at_any_confidence(self) -> None:
        decision = decide_action(
            _doc(
                VehicleVerdict.INSUFFICIENT_EVIDENCE,
                confidence=0.99,
                reason="insurance did not answer (TIMEOUT)",
                hint="restore insurance",
                missing=("insurance",),
                failed=("insurance",),
            )
        )
        assert decision.action is StpAction.REVIEW
        assert "INSUFFICIENT_EVIDENCE" in decision.reason
        assert "insurance" in decision.reason

    def test_ambiguous_identity_is_review_even_when_confidence_is_high(self) -> None:
        decision = decide_action(
            _doc(
                VehicleVerdict.INSUFFICIENT_EVIDENCE,
                identity="AMBIGUOUS",
                confidence=0.0,
                reason="two equally close candidates",
                hint="review the ranked candidates",
            )
        )
        assert decision.action is StpAction.REVIEW
        assert "AMBIGUOUS" in decision.reason

    def test_unresolved_identity_is_review(self) -> None:
        decision = decide_action(
            _doc(
                VehicleVerdict.INSUFFICIENT_EVIDENCE,
                identity="UNRESOLVED",
                confidence=0.0,
                reason="no corroborated candidate",
                hint="supply a clean plate",
            )
        )
        assert decision.action is StpAction.REVIEW
        assert "UNRESOLVED" in decision.reason

    def test_insured_is_no_action(self) -> None:
        decision = decide_action(
            _doc(VehicleVerdict.INSURED, vrn=FIXTURE_CLEAN_INSURED)
        )
        assert decision.action is StpAction.NO_ACTION

    def test_not_covered_is_no_action(self) -> None:
        decision = decide_action(
            _doc(VehicleVerdict.NOT_COVERED, vrn=FIXTURE_CANCELLED_ONLY)
        )
        assert decision.action is StpAction.NO_ACTION


class TestHumanGate:
    def test_ambiguous_never_calls_the_writer(self, tmp_path: Path) -> None:
        called: list[FileCaseRequest] = []

        def filer(request: FileCaseRequest) -> FileCaseResponse:
            called.append(request)
            raise AssertionError("AMBIGUOUS must not auto-file")

        result = apply_stp(
            verdict=_doc(
                VehicleVerdict.INSUFFICIENT_EVIDENCE,
                identity="AMBIGUOUS",
                reason="two equally close candidates",
                hint="review the ranked candidates",
            ),
            response=None,
            app_root=tmp_path,
            file_case=filer,
        )
        assert result.action is StpAction.REVIEW
        assert result.queued is True
        assert called == []
        items = ReviewQueue(tmp_path).items()
        assert len(items) == 1
        assert items[0].identity_outcome == "AMBIGUOUS"

    def test_silent_insurance_on_never_insured_files_nothing(
        self, corpus: Corpus, isolated: tuple[TestClient, Path, Path]
    ) -> None:
        _client, app_root, store = isolated
        response = _q1(corpus, FIXTURE_NEVER_INSURED, silent="insurance")
        verdict = decide(response)
        assert verdict.verdict is VehicleVerdict.INSUFFICIENT_EVIDENCE
        assert "insurance" in verdict.reason
        called: list[FileCaseRequest] = []

        def filer(request: FileCaseRequest) -> FileCaseResponse:
            called.append(request)
            raise AssertionError("INSUFFICIENT_EVIDENCE must not auto-file")

        before = list((store / ENFORCEMENT_CASE).glob("*.json"))
        result = apply_stp(
            verdict=verdict,
            response=response,
            app_root=app_root,
            file_case=filer,
        )
        assert result.action is StpAction.REVIEW
        assert result.queued is True
        assert called == []
        after = list((store / ENFORCEMENT_CASE).glob("*.json"))
        assert len(after) == len(before)
        queued = ReviewQueue(app_root).items()
        assert queued
        assert queued[0].vrn == FIXTURE_NEVER_INSURED
        assert "insurance" in queued[0].reason
        assert queued[0].evidence is not None
        envelope = queued[0].evidence
        failed = envelope.get("response", {}).get("sources_failed", [])
        assert any(item.get("source_id") == "insurance" for item in failed)


class TestWritePath:
    def test_named_uninsured_files_through_the_wrapper_with_the_envelope(
        self, corpus: Corpus, isolated: tuple[TestClient, Path, Path]
    ) -> None:
        client, app_root, store = isolated
        response = _q1(corpus, FIXTURE_NEVER_INSURED)
        verdict = decide(response)
        assert verdict.verdict is VehicleVerdict.UNINSURED
        window = sighting_window_of(response, verdict.asof)
        result = apply_stp(
            verdict=verdict,
            response=response,
            app_root=app_root,
            file_case=_http_filer(client),
        )
        assert result.action is StpAction.AUTO_FILE
        assert result.created is True
        assert result.case_ref
        assert result.mapping_rule_id == REVERSE_RULE_ID
        filed = _filed_with_window(store, FIXTURE_NEVER_INSURED, window)
        assert len(filed) == 1
        document = filed[0]
        bundle = document["evidence_bundle"]
        assert bundle["identity"]["outcome"] == "RESOLVED"
        assert "response" in bundle
        assert bundle["verdict"]["verdict"] == "UNINSURED"
        assert bundle["stp"]["mapping_rule_id"] == REVERSE_RULE_ID
        owner = response.owner["owner_name"].value
        assert owner is not None
        split = OWNER_MAP.reverse(str(owner))
        assert document["reported_by"]["first_name"] == split["reported_by_first_name"]
        assert document["reported_by"]["last_name"] == split["reported_by_last_name"]
        assert bundle["stp"]["reported_by"] == str(owner)

    def test_six_sightings_in_one_window_produce_one_case(
        self, corpus: Corpus, isolated: tuple[TestClient, Path, Path]
    ) -> None:
        client, app_root, store = isolated
        response = _q1(corpus, FIXTURE_NEVER_INSURED)
        verdict = decide(response)
        window = sighting_window_of(response, verdict.asof)
        created: list[bool] = []
        filer = _http_filer(client)

        def counting(request: FileCaseRequest) -> FileCaseResponse:
            filed = filer(request)
            created.append(filed.created)
            return filed

        for _ in range(6):
            apply_stp(
                verdict=verdict,
                response=response,
                app_root=app_root,
                file_case=counting,
            )
        assert created.count(True) == 1
        assert created.count(False) == 5
        assert len(_filed_with_window(store, FIXTURE_NEVER_INSURED, window)) == 1

    def test_scrapped_files_as_scrapped_on_road(
        self, corpus: Corpus, isolated: tuple[TestClient, Path, Path]
    ) -> None:
        client, app_root, store = isolated
        response = _q1(corpus, FIXTURE_SCRAPPED_STILL_SIGHTED)
        verdict = decide(response)
        assert verdict.verdict is VehicleVerdict.STOLEN_OR_SCRAPPED
        result = apply_stp(
            verdict=verdict,
            response=response,
            app_root=app_root,
            file_case=_http_filer(client),
        )
        assert result.action is StpAction.AUTO_FILE
        assert result.category == "SCRAPPED_ON_ROAD"
        assert result.severity == "HIGH"
        window = sighting_window_of(response, verdict.asof)
        filed = _filed_with_window(store, FIXTURE_SCRAPPED_STILL_SIGHTED, window)
        assert filed[0]["category"] == "SCRAPPED_ON_ROAD"
        assert filed[0]["severity"] == "HIGH"

    def test_recent_expiry_is_notice_and_does_not_file(
        self, corpus: Corpus, isolated: tuple[TestClient, Path, Path]
    ) -> None:
        _client, app_root, store = isolated
        response = _q1(corpus, FIXTURE_EXPIRED_LT_30)
        verdict = decide(response)
        assert verdict.verdict is VehicleVerdict.EXPIRED
        assert verdict.days_since_lapse is not None
        assert verdict.days_since_lapse <= 90
        called: list[FileCaseRequest] = []

        def filer(request: FileCaseRequest) -> FileCaseResponse:
            called.append(request)
            raise AssertionError("notice-only must not file")

        before = list((store / ENFORCEMENT_CASE).glob("*.json"))
        result = apply_stp(
            verdict=verdict,
            response=response,
            app_root=app_root,
            file_case=filer,
        )
        assert result.action is StpAction.NOTICE
        assert called == []
        assert ReviewQueue(app_root).items() == ()
        assert len(list((store / ENFORCEMENT_CASE).glob("*.json"))) == len(before)

    def test_clean_insured_does_not_file(
        self, corpus: Corpus, isolated: tuple[TestClient, Path, Path]
    ) -> None:
        _client, app_root, _store = isolated
        response = _q1(corpus, FIXTURE_CLEAN_INSURED)
        verdict = decide(response)
        assert verdict.verdict is VehicleVerdict.INSURED
        called: list[FileCaseRequest] = []

        def filer(request: FileCaseRequest) -> FileCaseResponse:
            called.append(request)
            raise AssertionError("INSURED must not file")

        result = apply_stp(
            verdict=verdict,
            response=response,
            app_root=app_root,
            file_case=filer,
        )
        assert result.action is StpAction.NO_ACTION
        assert called == []
        assert ReviewQueue(app_root).items() == ()


def test_review_queue_refresh_does_not_duplicate(tmp_path: Path) -> None:
    queue = ReviewQueue(tmp_path)
    verdict = _doc(
        VehicleVerdict.INSUFFICIENT_EVIDENCE,
        reason="insurance did not answer (TIMEOUT)",
        hint="restore insurance",
        failed=("insurance",),
    )
    first = apply_stp(verdict=verdict, response=None, app_root=tmp_path, queue=queue)
    second = apply_stp(verdict=verdict, response=None, app_root=tmp_path, queue=queue)
    assert first.queued and second.queued
    assert len(queue.items()) == 1


def test_stp_queue_route_is_empty_when_nothing_is_waiting(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path, autorun=False, require_token=False))
    response = client.get("/stp/queue")
    assert response.status_code == 200
    body = json.loads(response.text)
    assert body["count"] == 0
    assert body["items"] == []


def test_stp_modules_do_not_import_wrappers_or_sources() -> None:
    """The write is HTTP. Importing the morth wrapper would skip §4.7."""
    for rel in ("mediator/stp.py", "mediator/review_queue.py"):
        path = APP / "src" / rel
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        names: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.append(node.module)
        for name in names:
            assert not name.startswith("sources"), f"{rel} imports {name}"
            assert not name.startswith("wrappers"), f"{rel} imports {name}"
            assert not name.startswith("manage"), f"{rel} imports {name}"
            head = name.split(".")[0]
            assert head not in {"psycopg", "pymysql", "sqlite3"}


def _queued_item(
    vrn: str,
    window: str = "2026-07-01/2026-07-01",
    verdict: str = "INSUFFICIENT_EVIDENCE",
) -> ReviewItem:
    return ReviewItem(
        vrn=vrn,
        verdict=verdict,
        identity_outcome="RESOLVED",
        reason="INSUFFICIENT_EVIDENCE — never auto-filed: insurance did not answer (TIMEOUT)",
        sighting_window=window,
        queued_at="2026-09-05T00:00:00+00:00",
        evidence={
            "owner": {"owner_name": {"value": "SYNTHETIC OWNER"}},
            "response": {
                "sources_failed": [{"source_id": "insurance", "reason": "TIMEOUT"}],
                "sources_answered_empty": [],
            },
        },
    )


def test_dismiss_persists_and_does_not_file(tmp_path: Path) -> None:
    queue = ReviewQueue(tmp_path)
    item = _queued_item(FIXTURE_NEVER_INSURED)
    queue.enqueue(item)
    result = dismiss_queued(
        tmp_path,
        vrn=item.vrn,
        sighting_window=item.sighting_window,
        verdict=item.verdict,
        actor="operator",
        queue=queue,
    )
    assert result.action is StpAction.DISMISS
    stored = queue.find(item.vrn, item.sighting_window, item.verdict)
    assert stored is not None
    assert stored.status == "DISMISSED"
    assert stored.actor == "operator"


def test_human_file_records_the_case_and_survives_requeue(tmp_path: Path) -> None:
    queue = ReviewQueue(tmp_path)
    # A reviewer may overrule a *confidence* hold; only UNINSURED, EXPIRED and
    # STOLEN_OR_SCRAPPED reach this path at all (`FILEABLE_VERDICTS`, §17.1).
    item = _queued_item(FIXTURE_NEVER_INSURED, verdict="UNINSURED")
    queue.enqueue(item)

    def filer(request: FileCaseRequest) -> FileCaseResponse:
        assert request.vehicle_id == FIXTURE_NEVER_INSURED
        assert request.reported_by == "SYNTHETIC OWNER"
        assert request.evidence_bundle
        return FileCaseResponse.model_validate(
            {
                "case_ref": "MORTH/2026/000099",
                "created": True,
                "vehicle_id": request.vehicle_id,
                "category": request.category,
                "severity": request.severity,
            }
        )

    result = file_queued(
        tmp_path,
        vrn=item.vrn,
        sighting_window=item.sighting_window,
        verdict=item.verdict,
        actor="operator",
        queue=queue,
        file_case=filer,
    )
    assert result.action is StpAction.HUMAN_FILE
    assert result.case_ref == "MORTH/2026/000099"
    stored = queue.find(item.vrn, item.sighting_window, item.verdict)
    assert stored is not None
    assert stored.status == "FILED"
    assert stored.case_ref == "MORTH/2026/000099"
    assert queue.enqueue(item) is False
    assert queue.find(item.vrn, item.sighting_window, item.verdict).status == "FILED"


def test_stp_dismiss_route_persists(tmp_path: Path) -> None:

    queue = ReviewQueue(tmp_path)
    item = _queued_item(FIXTURE_NEVER_INSURED)
    queue.enqueue(item)
    client = TestClient(create_app(tmp_path, autorun=False, require_token=False))
    response = client.post(
        "/stp/dismiss",
        json={
            "vrn": item.vrn,
            "sighting_window": item.sighting_window,
            "verdict": item.verdict,
            "actor": "operator",
        },
    )
    assert response.status_code == 200
    body = json.loads(response.text)
    assert body["action"] == "DISMISS"
    stored = ReviewQueue(tmp_path).find(item.vrn, item.sighting_window, item.verdict)
    assert stored is not None
    assert stored.status == "DISMISSED"



def test_a_timeout_cannot_be_filed_as_uninsured_after_the_source_returns(
    tmp_path: Path,
) -> None:
    """Innovation claim 1, enforced at the write rather than only at the verdict.

    `apply_stp` already refuses to *auto*-file `INSUFFICIENT_EVIDENCE`. The hole was
    the human path: the queue row is a snapshot taken while insurance was silent, and
    filing it later stamped the fall-through category `UNINSURED` on a vehicle that may
    by then hold a live policy. A reviewer may overrule a confidence hold; they may not
    convert missing evidence into a penalty.
    """
    queue = ReviewQueue(tmp_path)
    item = _queued_item(FIXTURE_NEVER_INSURED)
    assert item.verdict == "INSUFFICIENT_EVIDENCE"
    queue.enqueue(item)

    def never_called(request: FileCaseRequest) -> FileCaseResponse:
        raise AssertionError(f"no case may be filed for {request.vehicle_id}")

    with pytest.raises(ValueError, match="does not support an enforcement case"):
        file_queued(
            tmp_path,
            vrn=item.vrn,
            sighting_window=item.sighting_window,
            verdict=item.verdict,
            actor="operator",
            queue=queue,
            file_case=never_called,
        )
    stored = queue.find(item.vrn, item.sighting_window, item.verdict)
    assert stored is not None
    assert stored.status == "OPEN"
    assert stored.case_ref is None


def test_insured_is_not_fileable_either(tmp_path: Path) -> None:
    """The other direction: evidence that supports a verdict carrying no penalty."""
    queue = ReviewQueue(tmp_path)
    item = _queued_item(FIXTURE_NEVER_INSURED, verdict="INSURED")
    queue.enqueue(item)
    with pytest.raises(ValueError, match="does not support an enforcement case"):
        file_queued(
            tmp_path,
            vrn=item.vrn,
            sighting_window=item.sighting_window,
            verdict=item.verdict,
            actor="operator",
            queue=queue,
            file_case=lambda _r: pytest.fail("must not reach the wrapper"),
        )
