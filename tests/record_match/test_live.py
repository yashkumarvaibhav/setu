"""SETU-0059: first assert noise, exhaustive retrieval and committed current data."""

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from common.records import NativeRecord, ProjectionSnapshot, make_snapshot
from common.vocabulary import WireFormat
from mediator.catalog import SourceCatalog, SourceRegistration
from mediator.record_search import match_vehicles
from record_match.rank import load_config, rank_vehicles
from sources.anpr.store import connect
from wrappers.anpr import AnprSource
from wrappers.framework import create_app

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_TARGET = "ZZ0AAA0001"


def matched_anpr(result):
    if hasattr(result, "model_dump"):
        result = result.model_dump()
    idx = result["candidates"][0]["record_set"]
    ids = [i for g in result["record_sets"][idx]["groups"] for i in g["record_ids"]]
    return [
        result["record_pool"][i]
        for i in ids
        if result["record_pool"][i]["plate"]["record"]["source_id"] == "anpr"
    ]


def rto_snapshot(*plates: str) -> ProjectionSnapshot:
    return make_snapshot(
        "rto",
        [
            (
                "registration",
                {"registration_mark": p},
                {"registration_mark": p, "make": "Synthetic"},
            )
            for p in plates
        ],
    )


@pytest.mark.parametrize(
    "query", ["ZZOAAAOOO1", "ZZ0AAA0001", "Z0AAA0001", "?Z0AAA0001", "zz-0a aa 0001", "ZZ0XAAA0001"]
)
def test_no_prefix_exact_or_length_gate(query: str) -> None:
    result = rank_vehicles(
        query,
        rto_snapshot(FIXTURE_TARGET, "ZZ0AAA0002"),
        make_snapshot("anpr", []),
        load_config(ROOT),
    )
    assert {r.plate.comparison for r in result} >= {FIXTURE_TARGET}
    assert result[0].plate.record.source_id == "rto"
    assert result[0].plate.mapping_rule_id and result[0].plate.transform_chain
    assert result[0].config_version
    assert result[0].context_missing


def test_all_threshold_matches_above_old_eight_and_256_limits() -> None:
    plates = tuple(
        f"ZZ0AAA{i:04d}"
        for i in range(10_000)
        if sum(a != b for a, b in zip(f"{i:04d}", "0001", strict=True)) <= 2
    )[:300]
    result = rank_vehicles(
        FIXTURE_TARGET, rto_snapshot(*plates), make_snapshot("anpr", []), load_config(ROOT)
    )
    assert len(result) > 256
    assert {r.plate.comparison for r in result} == set(plates)
    reversed_result = rank_vehicles(
        FIXTURE_TARGET,
        rto_snapshot(*reversed(plates)),
        make_snapshot("anpr", []),
        load_config(ROOT),
    )
    assert [(r.plate.comparison, r.distance) for r in result] == [
        (r.plate.comparison, r.distance) for r in reversed_result
    ]


def test_direct_sqlite_commit_changes_the_very_next_http_search(anpr: AnprSource) -> None:
    wrapper = TestClient(create_app(anpr, WireFormat.JSON))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "rto":
            return httpx.Response(200, json=rto_snapshot(FIXTURE_TARGET).model_dump(mode="json"))
        if request.url.host == "anpr":
            return httpx.Response(200, json=wrapper.get("/records").json())
        return httpx.Response(
            200, json=make_snapshot(str(request.url.host), []).model_dump(mode="json")
        )

    catalog = SourceCatalog(
        (
            SourceRegistration("rto", "http://rto", WireFormat.JSON),
            SourceRegistration("anpr", "http://anpr", WireFormat.JSON),
            *(
                SourceRegistration(s, "http://" + s, WireFormat.JSON)
                for s in ("insurance", "theft", "morth")
            ),
        ),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    first = match_vehicles(
        anpr._app_root, FIXTURE_TARGET, catalog=catalog, config=load_config(ROOT)
    )
    assert matched_anpr(first)[0]["plate"]["record"]["key"] == {"read_id": 1}
    with connect(anpr.database) as independent_writer:
        independent_writer.execute("UPDATE plate_reads SET plate_text='FARAWAY' WHERE read_id=1")
    second = match_vehicles(
        anpr._app_root, FIXTURE_TARGET, catalog=catalog, config=load_config(ROOT)
    )
    assert not matched_anpr(second)
    assert first.sources[1].snapshot.digest != second.sources[1].snapshot.digest
    assert second.complete


def test_silent_rto_is_incomplete_never_no_match() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "rto":
            raise httpx.ConnectError("offline")
        return httpx.Response(200, json=make_snapshot("anpr", []).model_dump(mode="json"))

    catalog = SourceCatalog(
        (
            SourceRegistration("rto", "http://rto", WireFormat.JSON),
            SourceRegistration("anpr", "http://anpr", WireFormat.JSON),
            *(
                SourceRegistration(s, "http://" + s, WireFormat.JSON)
                for s in ("insurance", "theft", "morth")
            ),
        ),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = match_vehicles(ROOT, FIXTURE_TARGET, catalog=catalog)
    assert not result.complete and result.kind == "incomplete"
    assert result.sources[0].state == "no-response"
    assert result.message == "Results incomplete"


def test_combined_snapshot_cap_plus_one_and_exact_boundary(anpr: AnprSource) -> None:
    # camera + observed + read share the cap; even an answered snapshot may be partial.
    snap = anpr.records(cap=2)
    assert not snap.complete and snap.reason == "row_cap" and snap.rows_returned == 2
    assert anpr.records(cap=3).complete
    assert {r.relation for r in anpr.records().records} == {
        "cameras",
        "observed_vehicle",
        "plate_reads",
    }
    assert all(isinstance(r, NativeRecord) and r.content_hash for r in snap.records)


def test_capped_response_cannot_claim_no_match_or_exhaustiveness() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        source = str(request.url.host)
        snapshot = make_snapshot(source, [("registration", {"id": 1}, {"id": 1})], cap=0)
        return httpx.Response(200, json=snapshot.model_dump(mode="json"))

    catalog = SourceCatalog(
        (
            SourceRegistration("rto", "http://rto", WireFormat.JSON),
            SourceRegistration("anpr", "http://anpr", WireFormat.JSON),
            *(
                SourceRegistration(s, "http://" + s, WireFormat.JSON)
                for s in ("insurance", "theft", "morth")
            ),
        ),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = match_vehicles(ROOT, FIXTURE_TARGET, catalog=catalog)
    assert result.kind == "incomplete" and not result.complete
    assert result.message == "Results incomplete: source row cap exceeded"
    assert not result.candidates


def test_sqlite_snapshot_is_consistent_across_related_tables(
    anpr: AnprSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3
    from collections.abc import Sequence
    from typing import Any

    original = anpr._open

    class InterleavingConnection(sqlite3.Connection):
        def execute(self, sql: str, parameters: Sequence[Any] = ()) -> sqlite3.Cursor:
            cursor = super().execute(sql, parameters)
            if sql.startswith("SELECT") and "FROM cameras" in sql:
                with original() as independent_writer:
                    independent_writer.execute("UPDATE plate_reads SET plate_text='EXTERNAL'")
            return cursor

    monkeypatch.setattr(
        anpr, "_open", lambda: sqlite3.connect(anpr.database, factory=InterleavingConnection)
    )
    # Row factory is required by the projection, as in the normal source connection.
    held_open = anpr._open

    def with_rows() -> sqlite3.Connection:
        conn = held_open()
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(anpr, "_open", with_rows)
    snapshot = anpr.records()
    assert (
        next(r for r in snapshot.records if r.relation == "plate_reads").values["plate_text"]
        == FIXTURE_TARGET
    )
    with original() as current:
        assert current.execute("SELECT plate_text FROM plate_reads").fetchone()[0] == "EXTERNAL"


def test_one_disposable_http_client_per_search_keeps_all_five_reads_fresh(tmp_path, monkeypatch):

    import shutil

    import httpx

    from common.records import make_snapshot
    from mediator import record_search
    from mediator.catalog import SourceCatalog, load_registrations

    root = Path(__file__).resolve().parents[2]
    (tmp_path / "config").mkdir()
    for name in ("services.toml", "record-matcher.toml"):
        shutil.copy(root / "config" / name, tmp_path / "config" / name)
    clients, requests = [], []
    epoch = [1]
    names = {7101: "anpr", 7102: "insurance", 7103: "rto", 7104: "theft", 7105: "morth"}

    def dispatch(req):
        source = names[req.url.port]
        requests.append((epoch[0], source))
        snap = make_snapshot(
            source,
            [
                (
                    "theft_report",
                    {"fir_no": "FRESH"},
                    {"fir_no": "FRESH", "veh_reg_num": f"ZZ0PBA{epoch[0]:04d}"},
                )
            ]
            if source == "theft"
            else [],
        )
        return httpx.Response(200, json=snap.model_dump(mode="json"))

    real = httpx.Client

    def construct():
        held = real(transport=httpx.MockTransport(dispatch))
        clients.append(held)
        return held

    monkeypatch.setattr(record_search.httpx, "Client", construct)
    catalog = SourceCatalog(load_registrations(tmp_path))
    a = record_search.match_vehicles(tmp_path, "ZZ0PBA0001", catalog=catalog)
    epoch[0] = 2
    b = record_search.match_vehicles(tmp_path, "ZZ0PBA0002", catalog=catalog)
    assert a.complete and b.complete
    assert len(clients) == 2 and all(c.is_closed for c in clients)
    assert {s for e, s in requests if e == 1} == set(names.values())
    assert {s for e, s in requests if e == 2} == set(names.values())
    assert len(requests) == 10
    assert a.scoring["plate_corpus_digest"] != b.scoring["plate_corpus_digest"]
