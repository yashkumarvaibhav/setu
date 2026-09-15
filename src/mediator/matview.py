"""Bounded materialized hot view (`SETU-0044`, `§18`, `C§2.3`, `D-008`, `D-015`).

One derived counts-only table, `uninsured_sighting_daily`, maintained on the
`anpr.read_id` watermark **plus** invalidation when policy/theft/scrappage/rto
inputs change. Rebuild-from-empty is the acceptance criterion.

This is not a sixth source store. The mediator still holds no source credential
and still reaches every registry only through wrapper HTTP (`§4.7`, `D-009`).
The table lives in `var/matview.json` because a database driver in this
package is the credential grep `D-009` / `bin/check` uses to keep source
engines out of the mediator (`D-035`).

The 360 view never reads this table (`§18.3`). Freshness for a decision outranks
dashboard latency (`§3.3`).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

_SRC = Path(__file__).resolve().parents[1]
_APP = Path(__file__).resolve().parents[2]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import httpx  # noqa: E402

from common.descriptor import SourceDescriptor  # noqa: E402
from common.health import HealthResponse  # noqa: E402
from common.query import Cell, QueryRequest, QueryResponse, RangePredicate  # noqa: E402
from common.result import AnsweredEmpty, NoResponse, SourceResult  # noqa: E402
from common.verdict import VehicleVerdict  # noqa: E402
from match.store import AcceptedMember, IncompleteMapping, load_store  # noqa: E402
from mediator.catalog import SourceCatalog  # noqa: E402
from mediator.envelope import mapping_set_version  # noqa: E402
from mediator.evaluate import evaluate_query, require_reviewed_mappings  # noqa: E402
from mediator.execute import dispatch_query  # noqa: E402
from mediator.normalize import canon_vrn  # noqa: E402
from mediator.query import DEFAULT_ASOF, Q1_VEHICLE_360, SIGHTING_WINDOW_START  # noqa: E402
from mediator.reformulate import NeedsIdentityResolution, q1_for_vrn  # noqa: E402

COLUMNS: Final[tuple[str, ...]] = ("day", "camera_id", "verdict", "vehicle_count")
FORBIDDEN_COLUMNS: Final[tuple[str, ...]] = (
    "plate",
    "plate_text",
    "vrn",
    "owner",
    "owner_name",
    "policy",
    "policy_no",
    "vehicle_regn",
)
STORE_RELATIVE: Final[Path] = Path("var") / "matview.json"
MUTATING_SOURCES: Final[tuple[str, ...]] = ("insurance", "theft", "rto", "morth")
SNAPSHOT_SOURCES: Final[tuple[str, ...]] = ("anpr", *MUTATING_SOURCES)

WINDOW_LOWER: Final[str] = f"{SIGHTING_WINDOW_START.isoformat()}T00:00:00Z"
WINDOW_UPPER: Final[str] = f"{DEFAULT_ASOF.isoformat()}T23:59:59Z"


class MatViewSilence(RuntimeError):
    """anpr did not answer. Treating that as zero counts would confuse silence
    with emptiness (`§14.2`) and freeze a lie into the dashboard."""


@dataclass(frozen=True)
class DailyCount:
    """One published row. Counts only — no identity, no PII (`D-008`)."""

    day: date
    camera_id: str
    verdict: str
    vehicle_count: int

    def as_dict(self) -> dict[str, object]:
        return {
            "day": self.day.isoformat(),
            "camera_id": self.camera_id,
            "verdict": self.verdict,
            "vehicle_count": self.vehicle_count,
        }

    def as_tuple(self) -> tuple[str, str, str, int]:
        return (self.day.isoformat(), self.camera_id, self.verdict, self.vehicle_count)


@dataclass(frozen=True)
class MatViewState:
    rows: tuple[DailyCount, ...]
    high_water_mark: int
    high_water_captured_at: str | None
    last_cycle_at: str
    last_mode: str
    mapping_set_version: str
    snapshots: dict[str, Any]
    cycle: int
    day_cycles: dict[str, int]

    @property
    def columns(self) -> tuple[str, ...]:
        return COLUMNS


@dataclass(frozen=True)
class MatViewStatus:
    high_water_mark: int
    high_water_captured_at: str | None
    last_cycle_at: str | None
    last_mode: str | None
    lag_seconds: float | None
    row_count: int
    mapping_set_version: str
    cycle: int

    def as_dict(self) -> dict[str, object]:
        return {
            "high_water_mark": self.high_water_mark,
            "high_water_captured_at": self.high_water_captured_at,
            "last_cycle_at": self.last_cycle_at,
            "last_mode": self.last_mode,
            "lag_seconds": self.lag_seconds,
            "row_count": self.row_count,
            "mapping_set_version": self.mapping_set_version,
            "cycle": self.cycle,
        }


@dataclass(frozen=True)
class _ReviewSnapshot:
    """One immutable accepted-set view held for an entire maintenance cycle."""

    mapping_set_version: str
    accepted: tuple[AcceptedMember, ...] | None


class MatView:
    """Mediator-side derived artifact. Rebuildable; never a source of identity."""

    def __init__(
        self,
        app_root: Path,
        catalog: SourceCatalog,
        descriptors: Mapping[str, SourceDescriptor],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        mapping_version: str | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.app_root = app_root
        self.catalog = catalog
        self.descriptors = descriptors
        self.transport = transport
        self.mapping_version = mapping_version
        self._now = now if now is not None else (lambda: datetime.now(UTC))

    @classmethod
    def from_app(cls, app_root: Path) -> MatView:
        from mediator.explain import load_wrapper_descriptors

        return cls(
            app_root=app_root,
            catalog=SourceCatalog.from_app(app_root),
            descriptors=load_wrapper_descriptors(),
        )

    @property
    def path(self) -> Path:
        return self.app_root / STORE_RELATIVE

    def rows(self) -> tuple[DailyCount, ...]:
        state = self.load()
        return () if state is None else state.rows

    def tuples(self) -> frozenset[tuple[str, str, str, int]]:
        return frozenset(row.as_tuple() for row in self.rows())

    def load(self) -> MatViewState | None:
        return load_state(self.app_root)

    def status(self) -> MatViewStatus:
        return status_of(self.app_root, now=self._now())

    def as_document(self) -> dict[str, object]:
        return document_of(self.app_root, now=self._now())

    def rebuild(self) -> MatViewState:
        """Empty the table and federate the whole Q2 window (`§18.2`)."""
        return self._rebuild(self._review_snapshot())

    def _rebuild(self, review: _ReviewSnapshot) -> MatViewState:
        reads = self._fetch_reads()
        if reads is None:
            raise MatViewSilence(
                "anpr did not answer; refusing to materialize silence as an empty table (§14.2)"
            )
        previous = self.load()
        snapshots = self._merged_snapshots(None if previous is None else previous.snapshots)
        rows, hwm, hwm_at = self._counts_from_reads(reads, review)
        cycle = 1 if previous is None else previous.cycle + 1
        day_cycles = {row.day.isoformat(): cycle for row in rows}
        state = MatViewState(
            rows=rows,
            high_water_mark=hwm,
            high_water_captured_at=hwm_at,
            last_cycle_at=self._now().isoformat(),
            last_mode="rebuild",
            mapping_set_version=review.mapping_set_version,
            snapshots=snapshots,
            cycle=cycle,
            day_cycles=day_cycles,
        )
        self._save(state)
        return state

    def incremental(self) -> MatViewState:
        """Watermark delta, or a rebuild when invalidation says the past changed."""
        review = self._review_snapshot()
        current = self.load()
        if current is None:
            return self._rebuild(review)
        mapping = review.mapping_set_version
        snapshots = self._merged_snapshots(current.snapshots)
        if mapping != current.mapping_set_version or self._invalidated(
            current.snapshots, snapshots
        ):
            return self._rebuild(review)
        delta = self._fetch_reads(after_id=current.high_water_mark)
        if delta is None:
            raise MatViewSilence(
                "anpr did not answer; leaving the hot view and watermark unchanged (§14.2)"
            )
        if not delta:
            state = MatViewState(
                rows=current.rows,
                high_water_mark=current.high_water_mark,
                high_water_captured_at=current.high_water_captured_at,
                last_cycle_at=self._now().isoformat(),
                last_mode="incremental",
                mapping_set_version=mapping,
                snapshots=snapshots,
                cycle=current.cycle + 1,
                day_cycles=dict(current.day_cycles),
            )
            self._save(state)
            return state
        affected = {
            day
            for day in (_day_of(row.get("captured_at")) for row in delta)
            if day is not None
        }
        day_reads: list[Mapping[str, Cell]] = []
        for day in sorted(affected):
            fetched = self._fetch_reads(day=day)
            if fetched is None:
                raise MatViewSilence(
                    "anpr did not answer while recomputing "
                    f"{day.isoformat()}; watermark not advanced (§14.2)"
                )
            day_reads.extend(fetched)
        recomputed, _, _ = self._counts_from_reads(day_reads, review)
        kept = tuple(row for row in current.rows if row.day not in affected)
        merged = _sorted_rows((*kept, *recomputed))
        hwm, hwm_at = current.high_water_mark, current.high_water_captured_at
        for row in delta:
            rid = _read_id(row.get("read_id"))
            if rid is None or rid <= hwm:
                continue
            hwm = rid
            captured = row.get("captured_at")
            hwm_at = None if captured is None else str(captured)
        cycle = current.cycle + 1
        day_cycles = dict(current.day_cycles)
        for day in affected:
            day_cycles[day.isoformat()] = cycle
        state = MatViewState(
            rows=merged,
            high_water_mark=hwm,
            high_water_captured_at=hwm_at,
            last_cycle_at=self._now().isoformat(),
            last_mode="incremental",
            mapping_set_version=mapping,
            snapshots=snapshots,
            cycle=cycle,
            day_cycles=day_cycles,
        )
        self._save(state)
        return state

    def format_status(self) -> str:
        status = self.status()
        hwm = f"read_id={status.high_water_mark}"
        if status.high_water_captured_at:
            hwm += f" captured_at={status.high_water_captured_at}"
        if status.lag_seconds is None:
            lag = "unknown (view has not been built)"
        else:
            lag = f"{int(status.lag_seconds)}s since last cycle"
        return (
            "uninsured_sighting_daily\n"
            f"  rows              {status.row_count}\n"
            f"  high-water mark   {hwm}\n"
            f"  lag               {lag}\n"
            f"  last mode         {status.last_mode or 'none'}\n"
        )

    def _review_snapshot(self) -> _ReviewSnapshot:
        if self.mapping_version is not None:
            return _ReviewSnapshot(self.mapping_version, None)
        accepted = load_store(self.app_root).accepted_set()
        require_reviewed_mappings(Q1_VEHICLE_360, accepted.members)
        return _ReviewSnapshot(accepted.content_hash, accepted.members)

    def _counts_from_reads(
        self,
        reads: Sequence[Mapping[str, Cell]],
        review: _ReviewSnapshot,
    ) -> tuple[tuple[DailyCount, ...], int, str | None]:
        by_vrn: dict[str, list[Mapping[str, Cell]]] = defaultdict(list)
        hwm = 0
        hwm_at: str | None = None
        for row in reads:
            plate = row.get("plate_text")
            if plate is None or str(plate) == "":
                continue
            vrn = canon_vrn(plate)
            if not vrn:
                continue
            by_vrn[vrn].append(row)
            rid = _read_id(row.get("read_id"))
            if rid is not None and rid > hwm:
                hwm = rid
                captured = row.get("captured_at")
                hwm_at = None if captured is None else str(captured)
        verdicts: dict[str, str] = {}
        for vrn in by_vrn:
            verdicts[vrn] = self._verdict_of(vrn, review)
        buckets: dict[tuple[date, str, str], set[str]] = defaultdict(set)
        for vrn, items in by_vrn.items():
            verdict = verdicts[vrn]
            for row in items:
                day = _day_of(row.get("captured_at"))
                camera = row.get("camera_id")
                if day is None or camera is None or str(camera) == "":
                    continue
                buckets[(day, str(camera), verdict)].add(vrn)
        rows = _sorted_rows(
            [
                DailyCount(
                    day=day,
                    camera_id=camera,
                    verdict=verdict,
                    vehicle_count=len(vrns),
                )
                for (day, camera, verdict), vrns in buckets.items()
                if vrns
            ]
        )
        return rows, hwm, hwm_at

    def _verdict_of(self, vrn: str, review: _ReviewSnapshot) -> str:
        try:
            evaluation = evaluate_query(
                q1_for_vrn(vrn),
                self.catalog,
                self.descriptors,
                transport=self.transport,
                mapping_version=review.mapping_set_version,
                accepted=review.accepted,
            )
        except NeedsIdentityResolution:
            return VehicleVerdict.INSUFFICIENT_EVIDENCE.value
        if evaluation.verdict is None:
            return VehicleVerdict.INSUFFICIENT_EVIDENCE.value
        return evaluation.verdict.verdict.value

    def _fetch_reads(
        self, *, after_id: int | None = None, day: date | None = None
    ) -> tuple[Mapping[str, Cell], ...] | None:
        predicates: list[RangePredicate] = []
        if day is not None:
            predicates.append(
                RangePredicate(
                    attribute="captured_at",
                    lower=f"{day.isoformat()}T00:00:00Z",
                    upper=f"{day.isoformat()}T23:59:59Z",
                )
            )
        else:
            predicates.append(
                RangePredicate(
                    attribute="captured_at",
                    lower=WINDOW_LOWER,
                    upper=WINDOW_UPPER,
                )
            )
        if after_id is not None and after_id > 0:
            predicates.append(
                RangePredicate(
                    attribute="read_id",
                    lower=after_id,
                    upper=None,
                    include_lower=False,
                )
            )
        request = QueryRequest(relation="plate_reads", predicates=tuple(predicates))
        result = self._query_anpr(request)
        if isinstance(result, NoResponse):
            return None
        if isinstance(result, AnsweredEmpty):
            return ()
        return result.payload.rows

    def _query_anpr(self, request: QueryRequest) -> SourceResult[QueryResponse]:
        registration = self.catalog.registration("anpr")

        async def _go() -> SourceResult[QueryResponse]:
            async with httpx.AsyncClient(transport=self.transport) as client:
                return await dispatch_query(client, registration, request)

        return asyncio.run(_go())

    def _read_snapshots(self) -> dict[str, Any]:
        """`/health` over the same HTTP path as queries. Silence is skipped, not zeroed."""

        async def _go() -> dict[str, Any]:
            out: dict[str, Any] = {}
            async with httpx.AsyncClient(transport=self.transport) as client:
                for source_id in SNAPSHOT_SOURCES:
                    try:
                        registration = self.catalog.registration(source_id)
                    except KeyError:
                        continue
                    try:
                        async with asyncio.timeout(registration.budget_s):
                            response = await client.get(
                                registration.url("/health"),
                                timeout=registration.budget_s,
                            )
                    except (TimeoutError, httpx.TimeoutException, httpx.HTTPError):
                        continue
                    if response.status_code != 200:
                        continue
                    try:
                        health = HealthResponse.model_validate_json(response.text)
                    except ValueError:
                        continue
                    max_updated = health.max_updated
                    out[source_id] = {
                        "row_counts": [
                            [item.relation, item.row_count] for item in health.row_counts
                        ],
                        "max_updated": (
                            None if max_updated is None else max_updated.isoformat()
                        ),
                    }
            return out

        return asyncio.run(_go())

    def _merged_snapshots(self, previous: Mapping[str, Any] | None) -> dict[str, Any]:
        merged = dict(previous or {})
        merged.update(self._read_snapshots())
        return merged

    @staticmethod
    def _invalidated(previous: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
        for source in MUTATING_SOURCES:
            if source in previous and source in current and previous[source] != current[source]:
                return True
        old_anpr = previous.get("anpr")
        new_anpr = current.get("anpr")
        if isinstance(old_anpr, dict) and isinstance(new_anpr, dict):
            old_counts = {rel: int(n) for rel, n in old_anpr.get("row_counts", [])}
            new_counts = {rel: int(n) for rel, n in new_anpr.get("row_counts", [])}
            for rel, count in old_counts.items():
                if new_counts.get(rel, count) < count:
                    return True
        return False

    def _save(self, state: MatViewState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "table": "uninsured_sighting_daily",
            "columns": list(COLUMNS),
            "rows": [row.as_dict() for row in state.rows],
            "high_water_mark": state.high_water_mark,
            "high_water_captured_at": state.high_water_captured_at,
            "last_cycle_at": state.last_cycle_at,
            "last_mode": state.last_mode,
            "mapping_set_version": state.mapping_set_version,
            "snapshots": state.snapshots,
            "cycle": state.cycle,
            "day_cycles": state.day_cycles,
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, ensure_ascii=True, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)


def load_state(app_root: Path) -> MatViewState | None:
    """Read the counts file. No catalog, no wrapper calls."""
    path = app_root / STORE_RELATIVE
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    if not isinstance(raw, dict):
        return None
    return _state_from_json(raw)


def status_of(app_root: Path, *, now: datetime | None = None) -> MatViewStatus:
    clock = datetime.now(UTC) if now is None else now
    state = load_state(app_root)
    if state is None:
        return MatViewStatus(
            high_water_mark=0,
            high_water_captured_at=None,
            last_cycle_at=None,
            last_mode=None,
            lag_seconds=None,
            row_count=0,
            mapping_set_version=mapping_set_version(app_root),
            cycle=0,
        )
    return MatViewStatus(
        high_water_mark=state.high_water_mark,
        high_water_captured_at=state.high_water_captured_at,
        last_cycle_at=state.last_cycle_at,
        last_mode=state.last_mode,
        lag_seconds=_lag_seconds(state.last_cycle_at, clock),
        row_count=len(state.rows),
        mapping_set_version=state.mapping_set_version,
        cycle=state.cycle,
    )


def refresh_document(app_root: Path, *, rebuild: bool = False) -> dict[str, object]:
    """Run one maintenance cycle and return the resulting counts document."""
    view = MatView.from_app(app_root)
    if rebuild:
        view.rebuild()
    else:
        view.incremental()
    return view.as_document()


def document_of(app_root: Path, *, now: datetime | None = None) -> dict[str, object]:
    state = load_state(app_root)
    rows = [] if state is None else [row.as_dict() for row in state.rows]
    return {
        "table": "uninsured_sighting_daily",
        "columns": list(COLUMNS),
        "rows": rows,
        "status": status_of(app_root, now=now).as_dict(),
    }


def _state_from_json(raw: Mapping[str, Any]) -> MatViewState:
    rows_raw = raw.get("rows", [])
    rows: list[DailyCount] = []
    if isinstance(rows_raw, list):
        for item in rows_raw:
            if not isinstance(item, dict):
                continue
            rows.append(
                DailyCount(
                    day=date.fromisoformat(str(item["day"])),
                    camera_id=str(item["camera_id"]),
                    verdict=str(item["verdict"]),
                    vehicle_count=int(item["vehicle_count"]),
                )
            )
    snapshots = raw.get("snapshots", {})
    day_cycles = raw.get("day_cycles", {})
    return MatViewState(
        rows=_sorted_rows(rows),
        high_water_mark=int(raw.get("high_water_mark", 0)),
        high_water_captured_at=(
            None
            if raw.get("high_water_captured_at") is None
            else str(raw["high_water_captured_at"])
        ),
        last_cycle_at=str(raw.get("last_cycle_at", "")),
        last_mode=str(raw.get("last_mode", "")),
        mapping_set_version=str(raw.get("mapping_set_version", "")),
        snapshots=dict(snapshots) if isinstance(snapshots, dict) else {},
        cycle=int(raw.get("cycle", 0)),
        day_cycles=(
            {str(key): int(value) for key, value in day_cycles.items()}
            if isinstance(day_cycles, dict)
            else {}
        ),
    )


def _sorted_rows(rows: Sequence[DailyCount]) -> tuple[DailyCount, ...]:
    return tuple(
        sorted(rows, key=lambda row: (row.day.isoformat(), row.camera_id, row.verdict))
    )


def _day_of(captured_at: object) -> date | None:
    if captured_at is None or str(captured_at) == "":
        return None
    text = str(captured_at).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        if len(text) >= 10:
            try:
                return date.fromisoformat(text[:10])
            except ValueError:
                return None
        return None


def _read_id(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(str(value))
    except ValueError:
        return None


def _lag_seconds(last_cycle_at: str, now: datetime) -> float | None:
    if not last_cycle_at:
        return None
    text = last_cycle_at.replace("Z", "+00:00")
    try:
        then = datetime.fromisoformat(text)
    except ValueError:
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=UTC)
    return max(0.0, (now - then).total_seconds())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.mediator.matview",
        description=(
            "Rebuild or incrementally maintain uninsured_sighting_daily (`§18`). "
            "Counts only. The 360 view never reads this table."
        ),
    )
    parser.add_argument("--rebuild", action="store_true", help="rebuild from empty")
    parser.add_argument(
        "--incremental",
        action="store_true",
        help="delta on the anpr.read_id watermark, with invalidation",
    )
    parser.add_argument("--status", action="store_true", help="print high-water mark and lag")
    parser.add_argument("--root", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not (args.rebuild or args.incremental or args.status):
        parser.error("one of --rebuild, --incremental, or --status is required")
    root = args.root if args.root is not None else _APP
    view = MatView.from_app(root)
    try:
        if args.rebuild:
            state = view.rebuild()
            sys.stdout.write(
                f"rebuild {len(state.rows)} rows, high-water {state.high_water_mark}\n"
            )
        elif args.incremental:
            state = view.incremental()
            sys.stdout.write(
                f"{state.last_mode} {len(state.rows)} rows, high-water {state.high_water_mark}\n"
            )
        if args.status or args.rebuild or args.incremental:
            sys.stdout.write(view.format_status())
    except (IncompleteMapping, MatViewSilence) as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
