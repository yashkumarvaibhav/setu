"""Five real wrapper applications over the generated corpus, with no engine and no port.

The Part C pipeline spans all five registries, two of which (`rto` on PostgreSQL, `insurance`
on MariaDB) need a running engine to host. What is under test here is not an engine but the
*contract*: the real descriptors, the real `GET /context` route and wire format, the real
context specs and the real mediator, talking over HTTP-shaped calls. So each source is a
:class:`CorpusSource` — rows held in memory, served through the genuine
`wrappers.framework.create_app` — and the catalog's HTTP client is routed to those apps
in-process.

`CorpusSource.query` implements the `§10.4` predicate vocabulary (equality, membership,
range) with the same bounds the real wrappers apply, so the generic context engine walks it
exactly as it walks a database.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi.testclient import TestClient

from common.context import ContextRequest, ContextResponse, ContextSpec
from common.descriptor import SourceDescriptor
from common.health import HealthResponse, ServiceStatus
from common.profile import SourceProfile
from common.query import (
    CandidateRequest,
    CandidateResponse,
    Cell,
    EqualityPredicate,
    MembershipPredicate,
    QueryRequest,
    QueryResponse,
    RangePredicate,
)
from common.vocabulary import StorageEngine, WireFormat
from mediator.catalog import SourceCatalog, SourceRegistration
from sources.generator.build import Corpus
from wrappers import anpr, insurance, morth, rto, theft
from wrappers.context import discover
from wrappers.framework import create_app
from wrappers.source import OperationNotSupported

PORTS = {"anpr": 7101, "insurance": 7102, "rto": 7103, "theft": 7104, "morth": 7105}
WIRES = {
    "anpr": WireFormat.JSON,
    "insurance": WireFormat.XML,
    "rto": WireFormat.JSON,
    "theft": WireFormat.CSV,
    "morth": WireFormat.JSON,
}
ENGINES = {
    "anpr": StorageEngine.SQLITE,
    "insurance": StorageEngine.MARIADB,
    "rto": StorageEngine.POSTGRESQL,
    "theft": StorageEngine.SQLITE,
    "morth": StorageEngine.FILESYSTEM_JSON,
}


def _cell(value: object) -> Cell:
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return str(value)


def _flat(relation: str, row: Mapping[str, Any]) -> dict[str, Cell]:
    flat: dict[str, Cell] = {}
    for key, value in row.items():
        if isinstance(value, dict):
            if key == "reported_by":
                flat["reported_by_first_name"] = _cell(value.get("first_name"))
                flat["reported_by_last_name"] = _cell(value.get("last_name"))
            continue
        flat[key] = _cell(value)
    return flat


def tables_for(corpus: Corpus) -> dict[str, dict[str, list[dict[str, Cell]]]]:
    ctx = corpus.context
    raw: dict[str, dict[str, Sequence[Mapping[str, Any]]]] = {
        "anpr": {
            "cameras": corpus.cameras,
            "plate_reads": corpus.plate_reads,
            "observed_vehicle": corpus.observed_vehicle,
            "speed_violation": ctx.speed_violation,
            "violation_notice": ctx.violation_notice,
        },
        "insurance": {
            "insurer": corpus.insurers,
            "policy": corpus.policies,
            "claim": corpus.claims,
            "surveyor": ctx.surveyor,
            "claim_assessment": ctx.claim_assessment,
        },
        "rto": {
            "owner": corpus.owners,
            "registration": corpus.registrations,
            "fitness": corpus.fitness,
            "hypothecation": corpus.hypothecation,
            "ownership_transfer": ctx.ownership_transfer,
        },
        "theft": {
            "theft_report": corpus.theft_reports,
            "scrappage": corpus.scrappage,
            "theft_investigation": ctx.theft_investigation,
            "recovery_event": ctx.recovery_event,
            "scrap_inspection": ctx.scrap_inspection,
        },
        "morth": {
            "enforcement_case": corpus.enforcement_cases,
            "challan": corpus.challans,
            "officer": ctx.officer,
            "case_action": ctx.case_action,
            "challan_payment": ctx.challan_payment,
        },
    }
    return {
        source: {relation: [_flat(relation, row) for row in rows] for relation, rows in rel.items()}
        for source, rel in raw.items()
    }


class CorpusSource:
    """A `WrapperSource` over in-memory rows, in the source's own plate spelling."""

    def __init__(
        self,
        descriptor: SourceDescriptor,
        spec: ContextSpec,
        tables: dict[str, list[dict[str, Cell]]],
    ) -> None:
        self._descriptor = descriptor
        self._spec = spec
        self.tables = tables
        self.down = False

    @property
    def source_id(self) -> str:
        # Not the real id: `create_app` mounts the native editor, image and OCR routes of a
        # real source by id and asserts its class. The descriptor still says who this is.
        return f"{self._descriptor.source_id}-corpus"

    def descriptor(self) -> SourceDescriptor:
        return self._descriptor

    def profile(self) -> SourceProfile:
        raise NotImplementedError

    def candidates(self, request: CandidateRequest) -> CandidateResponse:
        raise OperationNotSupported("not part of the context tests")

    def health(self) -> HealthResponse:
        return HealthResponse(
            source_id=self._descriptor.source_id,
            status=ServiceStatus.HEALTHY,
            engine=ENGINES[self.source_id],
            database="in-memory corpus",
            schema_version=self._descriptor.schema_version,
            server_time=datetime.now(UTC),
        )

    def query(self, request: QueryRequest) -> QueryResponse:
        from wrappers.source import SourceUnavailable, UnknownRelation

        if self.down:
            raise SourceUnavailable(f"{self._descriptor.source_id}: store unreachable (test)")
        rows = self.tables.get(request.relation)
        if rows is None:
            raise UnknownRelation(
                f"{self._descriptor.source_id} has no relation {request.relation!r}"
            )
        names = [a.name for a in self._descriptor.relation(request.relation).attributes]
        matched = [row for row in rows if _holds(row, request)]
        projected = tuple({name: row.get(name) for name in names} for row in matched)
        return QueryResponse(
            relation=request.relation, rows=projected, matched_row_count=len(projected)
        )

    def context(self, request: ContextRequest) -> ContextResponse:
        return discover(self, self._spec, request)


def _holds(row: Mapping[str, Cell], request: QueryRequest) -> bool:
    for predicate in request.predicates:
        value = row.get(predicate.attribute)
        if isinstance(predicate, EqualityPredicate):
            if str(value) != str(predicate.value):
                return False
        elif isinstance(predicate, MembershipPredicate):
            if str(value) not in {str(v) for v in predicate.values}:
                return False
        elif isinstance(predicate, RangePredicate):
            text = str(value)
            if predicate.lower is not None and text < str(predicate.lower):
                return False
            if predicate.upper is not None and text > str(predicate.upper):
                return False
    return True


class Fleet:
    """Five wrapper apps, a catalog whose HTTP client reaches them, and a stop switch."""

    def __init__(self, corpus: Corpus) -> None:
        tables = tables_for(corpus)
        descriptors = {
            "anpr": (anpr.DESCRIPTOR, anpr.CONTEXT_SPEC),
            "insurance": (insurance.DESCRIPTOR, insurance.CONTEXT_SPEC),
            "rto": (rto.DESCRIPTOR, rto.CONTEXT_SPEC),
            "theft": (theft.DESCRIPTOR, theft.CONTEXT_SPEC),
            "morth": (morth.DESCRIPTOR, morth.CONTEXT_SPEC),
        }
        self.sources = {
            name: CorpusSource(descriptor, spec, tables[name])
            for name, (descriptor, spec) in descriptors.items()
        }
        self.apps = {
            name: TestClient(create_app(source, WIRES[name]))
            for name, source in self.sources.items()
        }
        self.locks = {name: threading.Lock() for name in self.sources}
        self.by_port = {port: name for name, port in PORTS.items()}
        self.calls: list[tuple[str, str, list[tuple[str, str]]]] = []
        self.silent: set[str] = set()
        self.client = httpx.Client(transport=httpx.MockTransport(self._handle))
        self.catalog = SourceCatalog(
            registrations=tuple(
                SourceRegistration(
                    source_id=name,
                    base_url=f"http://127.0.0.1:{PORTS[name]}",
                    wire_format=WIRES[name],
                    budget_ms=2000,
                )
                for name in PORTS
            ),
            client=self.client,
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        name = self.by_port.get(request.url.port or 0)
        if name is None:
            return httpx.Response(404, text="unknown port")
        params = list(request.url.params.multi_items())
        self.calls.append((name, request.url.path, params))
        if name in self.silent:
            raise httpx.ConnectError("connection refused (test: source stopped)")
        with self.locks[name]:
            answer = self.apps[name].get(request.url.path, params=params)
        headers = {
            key: value
            for key, value in answer.headers.items()
            if key.lower() not in {"content-encoding", "content-length", "transfer-encoding"}
        }
        return httpx.Response(answer.status_code, content=answer.content, headers=headers)

    def stop(self, source_id: str) -> None:
        """The wrapper is unreachable: a transport failure, not an empty answer."""
        self.silent.add(source_id)

    def start(self, source_id: str) -> None:
        self.silent.discard(source_id)

    def context_calls(
        self, source_id: str | None = None
    ) -> list[tuple[str, list[tuple[str, str]]]]:
        return [
            (name, params)
            for name, path, params in self.calls
            if path == "/context" and (source_id is None or name == source_id)
        ]
