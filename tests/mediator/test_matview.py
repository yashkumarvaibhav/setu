"""Materialized hot view (`SETU-0044`, `§18`, `C§2.3`, `D-008`, `D-015`).

The load-bearing tests are equality after a mid-stream policy change, counts-only
schema, 360 isolation, and anpr silence not becoming an empty table (`§14.2`).
"""

from __future__ import annotations

import ast
import asyncio
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_failure import fleet_rows_for

import mediator.app as mediator_app
from common.health import HealthResponse, RelationRowCount, ServiceStatus
from common.query import (
    Cell,
    EqualityPredicate,
    MembershipPredicate,
    Predicate,
    QueryRequest,
    QueryResponse,
    RangePredicate,
)
from common.verdict import VehicleVerdict
from common.vocabulary import StorageEngine, WireFormat
from mapping.views import GAV_VIEWS
from match.store import Correspondence, CorrespondenceStore, IncompleteMapping, ReviewState
from mediator.app import create_app
from mediator.catalog import SourceCatalog, SourceRegistration
from mediator.demo import DemoBaseline
from mediator.execute import query_params
from mediator.matview import (
    COLUMNS,
    FORBIDDEN_COLUMNS,
    STORE_RELATIVE,
    MatView,
    MatViewSilence,
)
from mediator.normalize import canon_vrn
from mediator.query import DEFAULT_ASOF, SIGHTING_WINDOW_START
from sources.generator import (
    FIXTURE_CLEAN_INSURED,
    FIXTURE_EXPIRED_LT_30,
    FIXTURE_NEVER_INSURED,
    FIXTURE_STOLEN_UNRECOVERED,
    generate_corpus,
)
from sources.generator.build import Corpus
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.morth import DESCRIPTOR as MORTH
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.serialize import SERIALIZERS, Envelope
from wrappers.theft import DESCRIPTOR as THEFT

APP = Path(__file__).resolve().parents[2]
AT = datetime(2026, 9, 3, 12, 0, tzinfo=UTC)
ENVELOPE = Envelope("test", "1", "2026-09-04T00:00:00Z")
HANG_S = 5.0
BUDGET_MS = 250
DESCRIPTORS = {
    "anpr": ANPR,
    "insurance": INSURANCE,
    "morth": MORTH,
    "rto": RTO,
    "theft": THEFT,
}
_360_PATHS = (
    APP / "src" / "mediator" / "lookup.py",
    APP / "src" / "mediator" / "evaluate.py",
    APP / "src" / "gui" / "vehicle_view.py",
    APP / "src" / "gui" / "app.py",
)


@pytest.fixture(scope="module")
def corpus() -> Corpus:
    return generate_corpus()


def _registrations(*, budget_ms: int = 2000) -> tuple[SourceRegistration, ...]:
    specs = (
        ("anpr", 7101, WireFormat.JSON),
        ("insurance", 7102, WireFormat.XML),
        ("rto", 7103, WireFormat.JSON),
        ("theft", 7104, WireFormat.CSV),
        ("morth", 7105, WireFormat.JSON),
    )
    return tuple(
        SourceRegistration(
            source_id=name,
            base_url=f"http://127.0.0.1:{port}",
            wire_format=wire,
            budget_ms=budget_ms,
        )
        for name, port, wire in specs
    )


def _from_params(params: httpx.QueryParams) -> QueryRequest:
    relation = params["relation"]
    predicates: list[Predicate] = []
    for key, value in params.multi_items():
        if key == "relation":
            continue
        if value.startswith("in:"):
            predicates.append(
                MembershipPredicate(attribute=key, values=tuple(value[3:].split(",")))
            )
        elif value.startswith("range:"):
            predicates.append(_range_predicate(key, value[len("range:") :]))
        else:
            predicates.append(EqualityPredicate(attribute=key, value=value))
    return QueryRequest(relation=relation, predicates=tuple(predicates))


def _range_predicate(attribute: str, body: str) -> RangePredicate:
    include_lower = True
    include_upper = True
    if body.startswith("("):
        include_lower = False
        body = body[1:]
    elif body.startswith("["):
        body = body[1:]
    if body.endswith(")"):
        include_upper = False
        body = body[:-1]
    elif body.endswith("]"):
        body = body[:-1]
    lower, _, upper = body.partition("..")
    return RangePredicate(
        attribute=attribute,
        lower=lower or None,
        upper=upper or None,
        include_lower=include_lower,
        include_upper=include_upper,
    )


def _cell(value: object) -> Cell:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _merge(
    *maps: Mapping[tuple[str, str], tuple[dict[str, Cell], ...]],
) -> dict[tuple[str, str], tuple[dict[str, Cell], ...]]:
    out: dict[tuple[str, str], tuple[dict[str, Cell], ...]] = {}
    for item in maps:
        for key, rows in item.items():
            out[key] = out.get(key, ()) + rows
    return out


class HotFleet:
    """Wrapper fleet that filters predicates and answers `/health` (`§18.2`)."""

    def __init__(
        self,
        catalog: SourceCatalog,
        rows: dict[tuple[str, str], tuple[dict[str, Cell], ...]],
        *,
        hang: frozenset[str] | None = None,
        max_updated: Mapping[str, datetime] | None = None,
    ) -> None:
        self.catalog = catalog
        self.by_port = {
            int(item.base_url.rsplit(":", 1)[1]): item for item in catalog.registrations
        }
        self.rows = dict(rows)
        self.hang = hang or frozenset()
        self.max_updated = dict(max_updated or {})
        self.seen: list[tuple[str, str, QueryRequest | None]] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        port = request.url.port
        if port is None or port not in self.by_port:
            return httpx.Response(404, text="unknown port")
        registration = self.by_port[port]
        source_id = registration.source_id
        path = request.url.path.rstrip("/") or "/"
        if path == "/health":
            self.seen.append((source_id, "health", None))
            payload = HealthResponse(
                source_id=source_id,
                status=ServiceStatus.HEALTHY,
                engine=StorageEngine.SQLITE,
                database="fake",
                schema_version=f"{source_id}-1",
                row_counts=self._counts(source_id),
                server_time=AT,
                max_updated=self.max_updated.get(source_id),
            )
            return httpx.Response(
                200,
                content=payload.model_dump_json(),
                headers={"content-type": "application/json"},
            )
        parsed = _from_params(request.url.params)
        self.seen.append((source_id, parsed.relation, parsed))
        if source_id in self.hang:
            await asyncio.sleep(HANG_S)
        matched = tuple(
            row
            for row in self.rows.get((source_id, parsed.relation), ())
            if self._holds(row, parsed)
        )
        payload = QueryResponse(
            relation=parsed.relation,
            rows=tuple(dict(row) for row in matched),
            matched_row_count=len(matched),
        )
        body = SERIALIZERS[registration.wire_format].render(ENVELOPE, payload)
        headers = {
            "X-Setu-Matched-Rows": str(payload.matched_row_count),
            "X-Setu-Truncated": "false",
        }
        return httpx.Response(200, text=body, headers=headers)

    def _counts(self, source_id: str) -> tuple[RelationRowCount, ...]:
        return tuple(
            RelationRowCount(relation=rel, row_count=len(rows))
            for (sid, rel), rows in sorted(self.rows.items())
            if sid == source_id
        )

    def _holds(self, row: Mapping[str, Cell], request: QueryRequest) -> bool:
        return all(self._pred(row, pred) for pred in request.predicates)

    def _pred(self, row: Mapping[str, Cell], pred: Predicate) -> bool:
        value = row.get(pred.attribute)
        if isinstance(pred, EqualityPredicate):
            return self._equal(value, pred.value)
        if isinstance(pred, MembershipPredicate):
            return any(self._equal(value, item) for item in pred.values)
        assert isinstance(pred, RangePredicate)
        if value is None:
            return False
        if pred.lower is not None:
            left, bound = self._pair(value, pred.lower)
            if pred.include_lower:
                if left < bound:
                    return False
            elif left <= bound:
                return False
        if pred.upper is not None:
            left, bound = self._pair(value, pred.upper)
            if pred.include_upper:
                if left > bound:
                    return False
            elif left >= bound:
                return False
        return True

    @staticmethod
    def _equal(value: object, wanted: object) -> bool:
        if value is None:
            return False
        if value == wanted:
            return True
        return str(value) == str(wanted)

    @staticmethod
    def _pair(value: object, bound: object) -> tuple[float | str, float | str]:
        try:
            return float(str(value)), float(str(bound))
        except ValueError:
            return str(value), str(bound)


def _view(
    tmp_path: Path,
    corpus: Corpus,
    fixtures: Sequence[str],
    *,
    hang: frozenset[str] | None = None,
    budget_ms: int = 2000,
    mapping_version: str | None = "test-set",
    now: datetime | None = None,
) -> tuple[MatView, HotFleet]:
    rows = _merge(*(fleet_rows_for(corpus, vrn) for vrn in fixtures))
    catalog = SourceCatalog(registrations=_registrations(budget_ms=budget_ms))
    fleet = HotFleet(
        catalog,
        rows,
        hang=hang,
        max_updated={
            "insurance": AT,
            "theft": AT,
            "rto": AT,
            "morth": AT,
            "anpr": AT,
        },
    )
    transport = httpx.MockTransport(fleet.handle)
    clock = now if now is not None else AT
    view = MatView(
        tmp_path,
        catalog,
        DESCRIPTORS,
        transport=transport,
        mapping_version=mapping_version,
        now=lambda: clock,
    )
    return view, fleet


def _proposed_store(root: Path) -> CorrespondenceStore:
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


def _day_of(captured_at: object) -> date:
    text = str(captured_at).replace("Z", "+00:00")
    return datetime.fromisoformat(text).date()


def _unused_day(corpus: Corpus, vrn: str) -> date:
    used = {
        _day_of(row["captured_at"])
        for row in corpus.plate_reads
        if canon_vrn(row["plate_text"]) == vrn
    }
    cursor = SIGHTING_WINDOW_START
    while cursor <= DEFAULT_ASOF:
        if cursor not in used:
            return cursor
        cursor += timedelta(days=1)
    raise AssertionError(f"no unused sighting day for {vrn}")


def _add_read(
    fleet: HotFleet,
    corpus: Corpus,
    vrn: str,
    *,
    day: date,
    camera_id: str = "CAM-ZZ-01",
) -> int:
    existing = fleet.rows.get(("anpr", "plate_reads"), ())
    max_id = max((int(str(row["read_id"])) for row in existing), default=0)
    sample = next(
        row for row in corpus.plate_reads if canon_vrn(row["plate_text"]) == vrn
    )
    new_id = max_id + 1
    read = {
        **dict(sample),
        "read_id": new_id,
        "camera_id": camera_id,
        "captured_at": f"{day.isoformat()}T12:00:00Z",
        "image_ref": f"blob:zz:{new_id:06d}",
    }
    fleet.rows[("anpr", "plate_reads")] = (*existing, read)
    observed = fleet.rows.get(("anpr", "observed_vehicle"), ())
    obs_sample = next(
        row
        for row in corpus.observed_vehicle
        if int(str(row["read_id"])) == int(str(sample["read_id"]))
    )
    fleet.rows[("anpr", "observed_vehicle")] = (
        *observed,
        {**dict(obs_sample), "read_id": new_id},
    )
    return new_id


class TestCountsOnly:
    def test_published_columns_are_counts_only(self) -> None:
        assert COLUMNS == ("day", "camera_id", "verdict", "vehicle_count")
        for name in FORBIDDEN_COLUMNS:
            assert name not in COLUMNS

    def test_persisted_rows_have_no_plate_owner_or_policy(
        self, corpus: Corpus, tmp_path: Path
    ) -> None:
        view, _fleet = _view(tmp_path, corpus, (FIXTURE_NEVER_INSURED,))
        view.rebuild()
        raw = json.loads((tmp_path / STORE_RELATIVE).read_text(encoding="utf-8"))
        assert raw["columns"] == list(COLUMNS)
        for row in raw["rows"]:
            assert set(row) <= set(COLUMNS)
            for forbidden in FORBIDDEN_COLUMNS:
                assert forbidden not in row


class TestWireRange:
    def test_watermark_range_is_exclusive(self) -> None:
        request = QueryRequest(
            relation="plate_reads",
            predicates=(
                RangePredicate(
                    attribute="read_id",
                    lower=12,
                    upper=None,
                    include_lower=False,
                ),
            ),
        )
        assert query_params(request)["read_id"] == "range:(12..]"


class TestRebuild:
    def test_never_insured_materializes_as_uninsured(
        self, corpus: Corpus, tmp_path: Path
    ) -> None:
        view, _fleet = _view(tmp_path, corpus, (FIXTURE_NEVER_INSURED,))
        state = view.rebuild()
        assert {row.verdict for row in state.rows} == {VehicleVerdict.UNINSURED.value}
        assert sum(row.vehicle_count for row in state.rows) >= 1
        assert state.high_water_mark > 0

    def test_stolen_unrecovered_is_stolen_or_scrapped(
        self, corpus: Corpus, tmp_path: Path
    ) -> None:
        view, _fleet = _view(tmp_path, corpus, (FIXTURE_STOLEN_UNRECOVERED,))
        state = view.rebuild()
        assert {row.verdict for row in state.rows} == {
            VehicleVerdict.STOLEN_OR_SCRAPPED.value
        }

    def test_answered_empty_anpr_is_an_empty_table(
        self, corpus: Corpus, tmp_path: Path
    ) -> None:
        view, fleet = _view(tmp_path, corpus, (FIXTURE_NEVER_INSURED,))
        fleet.rows[("anpr", "plate_reads")] = ()
        fleet.rows[("anpr", "observed_vehicle")] = ()
        state = view.rebuild()
        assert state.rows == ()
        assert state.high_water_mark == 0

    def test_ocr_damaged_plate_is_insufficient_not_a_crash(
        self, corpus: Corpus, tmp_path: Path
    ) -> None:
        view, fleet = _view(tmp_path, corpus, (FIXTURE_NEVER_INSURED,))
        day = _unused_day(corpus, FIXTURE_NEVER_INSURED)
        _add_read(fleet, corpus, FIXTURE_NEVER_INSURED, day=day)
        reads = list(fleet.rows[("anpr", "plate_reads")])
        damaged = dict(reads[-1])
        damaged["plate_text"] = "ZZ 0A AA O008"
        fleet.rows[("anpr", "plate_reads")] = (*reads[:-1], damaged)
        state = view.rebuild()
        verdicts = {row.verdict for row in state.rows}
        assert VehicleVerdict.UNINSURED.value in verdicts
        assert VehicleVerdict.INSUFFICIENT_EVIDENCE.value in verdicts


class TestIncrementalEquality:
    def test_append_then_incremental_matches_rebuild(
        self, corpus: Corpus, tmp_path: Path
    ) -> None:
        view, fleet = _view(
            tmp_path, corpus, (FIXTURE_NEVER_INSURED, FIXTURE_CLEAN_INSURED)
        )
        view.rebuild()
        day = _unused_day(corpus, FIXTURE_NEVER_INSURED)
        _add_read(fleet, corpus, FIXTURE_NEVER_INSURED, day=day)
        view.incremental()
        after_inc = view.tuples()
        view.rebuild()
        assert view.tuples() == after_inc

    def test_new_sightings_update_only_affected_days(
        self, corpus: Corpus, tmp_path: Path
    ) -> None:
        view, fleet = _view(tmp_path, corpus, (FIXTURE_NEVER_INSURED,))
        view.rebuild()
        day = _unused_day(corpus, FIXTURE_NEVER_INSURED)
        before = {row for row in view.tuples() if row[0] != day.isoformat()}
        _add_read(fleet, corpus, FIXTURE_NEVER_INSURED, day=day)
        view.incremental()
        after_other = {row for row in view.tuples() if row[0] != day.isoformat()}
        assert after_other == before
        assert any(row[0] == day.isoformat() for row in view.tuples())


class TestInvalidation:
    def test_in_place_policy_renewal_matches_rebuild(
        self, corpus: Corpus, tmp_path: Path
    ) -> None:
        """D-015: a policy change behind the watermark must still land."""
        view, fleet = _view(tmp_path, corpus, (FIXTURE_EXPIRED_LT_30,))
        view.rebuild()
        assert {row.verdict for row in view.rows()} == {VehicleVerdict.EXPIRED.value}
        before = view.tuples()
        policies = list(fleet.rows[("insurance", "policy")])
        assert policies, "FIXTURE_EXPIRED_LT_30 must have a policy"
        renewed = dict(policies[0])
        renewed["pol_status"] = "A"
        renewed["end_dt"] = "31-12-2027"
        fleet.rows[("insurance", "policy")] = (renewed, *policies[1:])
        fleet.max_updated["insurance"] = datetime(2026, 9, 5, tzinfo=UTC)
        view.incremental()
        after_inc = view.tuples()
        view.rebuild()
        assert view.tuples() == after_inc
        assert after_inc != before
        assert {row[2] for row in after_inc} == {VehicleVerdict.INSURED.value}

    def test_mapping_set_change_forces_a_full_rebuild(
        self, corpus: Corpus, tmp_path: Path
    ) -> None:
        view, _fleet = _view(
            tmp_path, corpus, (FIXTURE_NEVER_INSURED,), mapping_version="gav:one"
        )
        view.rebuild()
        first_cycle = view.load().cycle
        view.mapping_version = "gav:two"
        view.incremental()
        state = view.load()
        assert state.mapping_set_version == "gav:two"
        assert state.cycle > first_cycle
        assert state.last_mode == "rebuild"


class TestMappingReview:
    def test_reject_blocks_without_dispatch_or_overwriting_last_good_state(
        self, corpus: Corpus, tmp_path: Path
    ) -> None:
        store = _proposed_store(tmp_path)
        view, fleet = _view(
            tmp_path,
            corpus,
            (FIXTURE_NEVER_INSURED,),
            mapping_version=None,
        )

        with pytest.raises(IncompleteMapping):
            view.rebuild()
        assert fleet.seen == []

        for row in store.all():
            store.accept(row.key, "reviewer")
        first = view.rebuild()
        assert first.mapping_set_version == store.accepted_set().content_hash
        before = (tmp_path / STORE_RELATIVE).read_bytes()
        before_hwm = first.high_water_mark

        key = next(
            row.key
            for row in store.all()
            if row.global_relation == "Vehicle" and row.global_attribute == "make"
        )
        store.reject(key, "reviewer")
        fleet.seen.clear()
        with pytest.raises(IncompleteMapping):
            view.incremental()
        assert fleet.seen == []
        assert (tmp_path / STORE_RELATIVE).read_bytes() == before
        assert view.load().high_water_mark == before_hwm

        store.accept(key, "reviewer")
        restored = view.incremental()
        assert fleet.seen
        assert restored.mapping_set_version == store.accepted_set().content_hash


class TestStatus:
    def test_status_names_the_high_water_mark_and_lag(
        self, corpus: Corpus, tmp_path: Path
    ) -> None:
        now = datetime(2026, 9, 3, 18, 0, tzinfo=UTC)
        view, _fleet = _view(tmp_path, corpus, (FIXTURE_NEVER_INSURED,), now=now)
        view.rebuild()
        status = view.status()
        assert status.high_water_mark > 0
        assert status.high_water_captured_at is not None
        assert status.lag_seconds is not None
        assert status.lag_seconds >= 0
        assert status.row_count == len(view.rows())
        rendered = view.format_status()
        assert "high-water" in rendered
        assert "lag" in rendered
        assert str(status.high_water_mark) in rendered


class TestSilence:
    def test_anpr_timeout_does_not_become_an_empty_table(
        self, corpus: Corpus, tmp_path: Path
    ) -> None:
        live, _fleet = _view(tmp_path, corpus, (FIXTURE_NEVER_INSURED,))
        live.rebuild()
        before = live.tuples()
        hwm = live.load().high_water_mark
        silent, _hanging = _view(
            tmp_path,
            corpus,
            (FIXTURE_NEVER_INSURED,),
            hang=frozenset({"anpr"}),
            budget_ms=BUDGET_MS,
        )
        with pytest.raises(MatViewSilence):
            silent.incremental()
        assert live.tuples() == before
        assert live.load().high_water_mark == hwm
        assert (tmp_path / STORE_RELATIVE).is_file()


class TestIsolation:
    def test_360_modules_do_not_import_the_matview(self) -> None:
        for path in _360_PATHS:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            names: list[str] = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names.append(node.module)
            for name in names:
                assert "matview" not in name, f"{path.name} imports {name}"
            text = path.read_text(encoding="utf-8")
            assert "uninsured_sighting_daily" not in text
            assert "matview.json" not in text

    def test_matview_module_holds_no_database_driver(self) -> None:
        path = APP / "src" / "mediator" / "matview.py"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        names: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.append(node.module)
        for name in names:
            assert not name.startswith("sources")
            assert not name.startswith("wrappers")
            assert not name.startswith("manage")
            head = name.split(".")[0]
            assert head not in {"psycopg", "pymysql", "sqlite3", "mariadb"}
            assert "DATABASE_URL" not in path.read_text(encoding="utf-8")


class TestHttp:
    def test_empty_matview_route_is_counts_only_not_a_360(self, tmp_path: Path) -> None:
        client = TestClient(create_app(tmp_path, autorun=False, require_token=False))
        response = client.get("/matview")
        assert response.status_code == 200
        body = json.loads(response.text)
        assert body["table"] == "uninsured_sighting_daily"
        assert body["columns"] == list(COLUMNS)
        assert body["rows"] == []
        status = json.loads(client.get("/matview/status").text)
        assert status["high_water_mark"] == 0
        assert "vrn" not in body
        assert "q1" not in body

    def test_corrupt_store_is_unread_not_a_500(self, tmp_path: Path) -> None:
        path = tmp_path / STORE_RELATIVE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not-a-source-store")
        client = TestClient(create_app(tmp_path, autorun=False, require_token=False))
        body = json.loads(client.get("/matview").text)
        assert body["rows"] == []
        assert json.loads(client.get("/matview/status").text)["high_water_mark"] == 0

    @pytest.mark.parametrize(
        ("mode", "rebuild"),
        (("incremental", False), ("rebuild", True)),
    )
    def test_refresh_route_runs_the_requested_maintenance_mode(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        mode: str,
        rebuild: bool,
    ) -> None:
        calls: list[tuple[Path, bool]] = []

        def refresh(root: Path, *, rebuild: bool = False) -> dict[str, object]:
            calls.append((root, rebuild))
            return {"table": "uninsured_sighting_daily", "rows": [], "status": {"cycle": 7}}

        monkeypatch.setattr(mediator_app, "refresh_document", refresh, raising=False)
        response = TestClient(create_app(tmp_path, autorun=False, require_token=False)).post(
            "/matview/refresh", json={"mode": mode}
        )
        assert response.status_code == 200
        assert response.json()["status"]["cycle"] == 7
        assert calls == [(tmp_path, rebuild)]

    def test_demo_rebuild_restores_mapping_baseline_before_counts(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []

        def baseline(root: Path, store: object) -> DemoBaseline:
            assert root == tmp_path
            assert store is not None
            calls.append("baseline")
            return DemoBaseline(accepted_count=52, mapping_set_version="demo-v1")

        def refresh(root: Path, *, rebuild: bool = False) -> dict[str, object]:
            assert root == tmp_path
            assert rebuild is True
            calls.append("rebuild")
            return {"table": "uninsured_sighting_daily", "rows": [], "status": {"cycle": 7}}

        monkeypatch.setattr(mediator_app, "restore_demo_mapping_baseline", baseline)
        monkeypatch.setattr(mediator_app, "refresh_document", refresh)
        response = TestClient(create_app(tmp_path, autorun=False, require_token=False)).post(
            "/matview/refresh", json={"mode": "demo-rebuild"}
        )

        assert response.status_code == 200
        assert calls == ["baseline", "rebuild"]
        assert response.json()["demo_baseline"] == {
            "accepted_count": 52,
            "mapping_set_version": "demo-v1",
        }

    def test_refresh_route_keeps_source_silence_distinct_from_zero(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def silent(_root: Path, *, rebuild: bool = False) -> dict[str, object]:
            del rebuild
            raise MatViewSilence("anpr did not answer")

        monkeypatch.setattr(mediator_app, "refresh_document", silent, raising=False)
        response = TestClient(create_app(tmp_path, autorun=False, require_token=False)).post(
            "/matview/refresh", json={"mode": "incremental"}
        )
        assert response.status_code == 503
        assert "did not answer" in response.json()["detail"]
        assert response.json().get("rows") is None

    def test_refresh_route_rejects_an_unknown_mode(self, tmp_path: Path) -> None:
        response = TestClient(create_app(tmp_path, autorun=False, require_token=False)).post(
            "/matview/refresh", json={"mode": "seed"}
        )
        assert response.status_code == 422
