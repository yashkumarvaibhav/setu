"""Live queries require review before dispatch; rejection revokes permission."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from mapping.views import GAV_VIEWS
from match.store import Correspondence, CorrespondenceStore, IncompleteMapping, ReviewState
from mediator.app import create_app
from mediator.evaluate import evaluate_query
from mediator.query import Q2_UNINSURED_SIGHTED


def proposed_store(root: Path) -> CorrespondenceStore:
    rows = {}
    for view in GAV_VIEWS:
        for rule in view.rules:
            key = rule.pairing_key()
            if key is None or not rule.requires_accepted:
                continue
            rows[key] = Correspondence(
                source_id=key[0],
                source_relation=key[1],
                source_attribute=key[2],
                global_relation=key[3],
                global_attribute=key[4],
                lsim=1.0,
                ssim=1.0,
                isim=1.0,
                wsim=1.0,
                matcher_verdict="proposed",
                constraint_reasons=(),
                source_samples=(),
                state=ReviewState.PROPOSED,
                actor=None,
                decided_at=None,
            )
    return CorrespondenceStore(root, _items=rows)


def test_accept_enables_dispatch_and_reject_blocks_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = proposed_store(tmp_path)
    plan = Mock()
    dispatch = Mock()
    monkeypatch.setattr("mediator.evaluate.plan_query", plan)
    monkeypatch.setattr("mediator.evaluate.run_execute", dispatch)
    catalog = Mock()

    def run() -> None:
        evaluate_query(Q2_UNINSURED_SIGHTED, catalog, {}, accepted=store.accepted_set().members)

    with pytest.raises(IncompleteMapping):
        run()
    dispatch.assert_not_called()
    plan.assert_not_called()
    for row in store.all():
        store.accept(row.key, "reviewer")
    run()
    dispatch.assert_called_once()
    key = next(
        row.key
        for row in store.all()
        if row.global_relation == "InsuranceCover" and row.global_attribute == "cover_status"
    )
    store.reject(key, "reviewer")
    with pytest.raises(IncompleteMapping):
        run()
    dispatch.assert_called_once()
    store.accept(key, "reviewer")
    run()
    assert dispatch.call_count == 2


@pytest.mark.parametrize("endpoint", ["/lookup", "/trace"])
def test_live_routes_report_missing_review_before_dispatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    endpoint: str,
) -> None:
    monkeypatch.setattr("mediator.catalog.SourceCatalog.from_app", Mock())
    monkeypatch.setattr("mediator.explain.load_wrapper_descriptors", lambda: {})
    monkeypatch.setattr("mediator.trace.load_wrapper_descriptors", lambda: {})
    dispatch = Mock()
    monkeypatch.setattr("mediator.evaluate.run_execute", dispatch)
    client = TestClient(create_app(tmp_path, autorun=False, require_token=False))
    response = client.get(endpoint, params={"vrn": "ZZ0AAA0001"})
    assert response.status_code == 409
    assert "Mapping review incomplete" in response.json()["detail"]
    assert response.json()["unmapped"]
    dispatch.assert_not_called()


@pytest.mark.parametrize("trace", [False, True])
def test_gui_preserves_mapping_review_error(
    monkeypatch: pytest.MonkeyPatch,
    trace: bool,
) -> None:
    import httpx

    from gui.app import http_lookup, http_trace

    real_client = httpx.Client
    detail = "Mapping review incomplete. Approve InsuranceCover.cover_status."
    monkeypatch.setattr(
        "gui.app.httpx.Client",
        lambda **kwargs: real_client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(409, json={"detail": detail})
            )
        ),
    )
    if trace:
        document = http_trace("Q1", "ZZ0AAA0001", base_url="http://mediator")
        assert document["kind"] == "mapping_review"
        assert document["message"] == detail
        assert document["query"] == {"label": "Q1"}
    else:
        document = http_lookup("ZZ0AAA0001", base_url="http://mediator")
        assert document["kind"] == "mapping_review"
        assert document["message"] == detail
