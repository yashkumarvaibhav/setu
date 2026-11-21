"""The mediator's source catalog (`SETU-0018`, `§4.7`, `§10.3`, `§16`, `D-009`).

`F08`'s box beside the execution engine. It holds what the mediator knows about the five
sources: where they are, what they say they are, whether they are answering, and what
changed since last time.

**Adding a source is a registration, not a code change** (`§4.7`). Nothing in this module
names a source. The registrations come from `config/services.toml` — the same file the
service manager reads, because a second copy of the port list is a second copy that
drifts. It is parsed here rather than imported from `manage.config` on purpose: `manage/`
holds credentials for all five stores, and the mediator must be unable to reach one even
by accident (`D-009`). Two readers of one file is fine; two files would not be.

**A source that does not answer is not a source that answered nothing** (`§16.1`,
`§14.2`). Every fetch returns the `common.result` tri-state, and the per-source budget is
enforced here: on expiry the source is `NO_RESPONSE` with reason `TIMEOUT` and the query
continues. There is no retry loop — `§16.1` forbids one, because a retry that stalls the
response is a worse answer than a partial one — and there is no fallback to a cached
descriptor presented as live.

The cache is explicit about that last point. `descriptor_of()` serves the cached copy and
says when it was fetched; a refresh that fails leaves the previous copy in place **and
marks the source unavailable**, so nothing downstream can read a stale descriptor as
evidence that the source is fine.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx

from common.context import ContextResponse
from common.descriptor import SourceDescriptor
from common.health import HealthResponse
from common.profile import SourceProfile
from common.result import (
    Answered,
    AnsweredEmpty,
    FailureReason,
    NoResponse,
    SourceResult,
)
from common.service_config import service_config, service_url
from common.source_access import KEY_HEADER, stored_key
from common.vocabulary import WireFormat

from .wire import WireError, parse_descriptor, payload_of

REGISTRY_RELATIVE = Path("config") / "services.toml"
CONTEXT_MIN_WAIT_S = 8.0
WRAPPER_KIND = "wrapper"
DEFAULT_BUDGET_MS = 2000


@dataclass(frozen=True)
class SourceRegistration:
    """Everything the mediator is told about a source before it speaks to one.

    Deliberately small: an address, a format and a budget. Anything more — a relation
    list, a plate format — would be schema knowledge held outside `/descriptor`, and
    `§16.3` can only detect drift in facts the source itself reports.
    """

    source_id: str
    base_url: str
    wire_format: WireFormat
    budget_ms: int = DEFAULT_BUDGET_MS

    @property
    def budget_s(self) -> float:
        return self.budget_ms / 1000.0

    def url(self, path: str) -> str:
        return f"{self.base_url.rstrip('/')}{path}"


def load_registrations(app_root: Path) -> tuple[SourceRegistration, ...]:
    """Read the wrapper entries out of `config/services.toml`.

    Every service whose ``kind`` is ``wrapper`` becomes a registration. A sixth source
    added to that file is registered without a line changing here — which is what
    `§4.7`'s autonomy claim means in practice.
    """
    path = app_root / REGISTRY_RELATIVE
    if not path.is_file():
        raise FileNotFoundError(f"no service registry at {path}")
    raw = service_config(path)
    bind = raw.get("bind", "127.0.0.1")
    services = raw.get("services")
    if not isinstance(services, dict):
        raise ValueError(f"{path}: 'services' must be a table")
    out: list[SourceRegistration] = []
    for name, body in sorted(services.items()):
        if not isinstance(body, dict) or body.get("kind") != WRAPPER_KIND:
            continue
        wire = body.get("wire")
        port = body.get("port")
        if not isinstance(wire, str) or not isinstance(port, int):
            raise ValueError(f"{path}: wrapper {name!r} must declare wire and port")
        out.append(
            SourceRegistration(
                source_id=name,
                base_url=service_url(body, bind),
                wire_format=WireFormat(wire),
                budget_ms=int(body.get("budget_ms", DEFAULT_BUDGET_MS)),
            )
        )
    return tuple(out)


@dataclass
class CachedDescriptor:
    """A descriptor and when it was last confirmed live."""

    descriptor: SourceDescriptor
    fetched_at: datetime
    stale: bool = False
    """Set when a later refresh failed. The copy is still served — a planner with a
    slightly old descriptor beats one with none — but nothing may read it as evidence
    that the source is answering (`§16.1`)."""


@dataclass
class SourceCatalog:
    """The five descriptors, their liveness, and what changed."""

    registrations: tuple[SourceRegistration, ...]
    client: httpx.Client | None = None
    cache: dict[str, CachedDescriptor] = field(default_factory=dict)
    app_root: Path | None = None
    """Where main keeps attached source write keys (capabilities, never DB credentials)."""

    @classmethod
    def from_app(cls, app_root: Path, client: httpx.Client | None = None) -> SourceCatalog:
        return cls(registrations=load_registrations(app_root), client=client, app_root=app_root)

    @property
    def source_ids(self) -> tuple[str, ...]:
        return tuple(r.source_id for r in self.registrations)

    def registration(self, source_id: str) -> SourceRegistration:
        for registration in self.registrations:
            if registration.source_id == source_id:
                return registration
        raise KeyError(f"no source registered as {source_id!r}; known: {self.source_ids}")

    # ── fetching ────────────────────────────────────────────────────────────────

    def fetch_descriptor(self, source_id: str) -> SourceResult[SourceDescriptor]:
        """One descriptor, within that source's budget, as the tri-state.

        `AnsweredEmpty` is impossible here and its absence is deliberate: a wrapper that
        is up always has a descriptor, so "answered with nothing" would be a wrapper
        contradicting itself. It arrives as `PROTOCOL` instead.
        """
        registration = self.registration(source_id)
        started = time.monotonic()
        try:
            response = self._get(registration, "/descriptor")
        except httpx.TimeoutException as exc:
            return self._no_response(registration, started, FailureReason.TIMEOUT, exc)
        except httpx.HTTPError as exc:
            return self._no_response(registration, started, FailureReason.TRANSPORT, exc)
        if response.status_code != 200:
            return self._no_response(
                registration,
                started,
                FailureReason.SOURCE_ERROR,
                RuntimeError(f"HTTP {response.status_code}"),
            )
        try:
            descriptor = parse_descriptor(response.text, registration.wire_format)
            if descriptor.source_id != source_id:
                raise WireError(
                    f"descriptor source id {descriptor.source_id!r} does not match {source_id!r}"
                )
        except WireError as exc:
            # What schema drift looks like from the caller's side before `§16.3` has a
            # descriptor to diff (`common.result.FailureReason.PROTOCOL`).
            return self._no_response(registration, started, FailureReason.PROTOCOL, exc)
        now = datetime.now(UTC)
        self.cache[source_id] = CachedDescriptor(descriptor=descriptor, fetched_at=now)
        return Answered(
            source_id=source_id,
            retrieved_at=now,
            latency_ms=(time.monotonic() - started) * 1000.0,
            payload=descriptor,
        )

    def refresh(self) -> dict[str, SourceResult[SourceDescriptor]]:
        """Fetch every registered source. One failing never stops the others."""
        results: dict[str, SourceResult[SourceDescriptor]] = {}
        for registration in self.registrations:
            result = self.fetch_descriptor(registration.source_id)
            if isinstance(result, NoResponse):
                cached = self.cache.get(registration.source_id)
                if cached is not None:
                    cached.stale = True
            results[registration.source_id] = result
        return results

    def descriptor_of(self, source_id: str) -> CachedDescriptor | None:
        """The cached descriptor, or `None` — never a fabricated one."""
        return self.cache.get(source_id)

    def fetch_health(self, source_id: str) -> SourceResult[HealthResponse]:
        """`/health` is JSON on every wrapper (`D-024`), so this needs no format branch."""
        registration = self.registration(source_id)
        started = time.monotonic()
        try:
            response = self._get(registration, "/health")
        except httpx.TimeoutException as exc:
            return self._no_response(registration, started, FailureReason.TIMEOUT, exc)
        except httpx.HTTPError as exc:
            return self._no_response(registration, started, FailureReason.TRANSPORT, exc)
        if response.status_code != 200:
            return self._no_response(
                registration,
                started,
                FailureReason.SOURCE_ERROR,
                RuntimeError(f"HTTP {response.status_code}"),
            )
        try:
            health = HealthResponse.model_validate_json(response.text)
        except ValueError as exc:
            return self._no_response(registration, started, FailureReason.PROTOCOL, exc)
        return Answered(
            source_id=source_id,
            retrieved_at=datetime.now(UTC),
            latency_ms=(time.monotonic() - started) * 1000.0,
            payload=health,
        )

    def fetch_profile(self, source_id: str) -> SourceResult[SourceProfile]:
        """`GET /profile` — the instance evidence `§8.3`'s `Isim` is computed from.

        Best-effort by design at the caller's level, but tri-state here: a source that
        did not answer must be distinguishable from one whose profile is genuinely
        empty, because `Isim` scoring a missing profile as a blank one would report
        confident dissimilarity it never measured.
        """
        registration = self.registration(source_id)
        started = time.monotonic()
        try:
            response = self._get(registration, "/profile")
        except httpx.TimeoutException as exc:
            return self._no_response(registration, started, FailureReason.TIMEOUT, exc)
        except httpx.HTTPError as exc:
            return self._no_response(registration, started, FailureReason.TRANSPORT, exc)
        if response.status_code != 200:
            return self._no_response(
                registration,
                started,
                FailureReason.SOURCE_ERROR,
                RuntimeError(f"HTTP {response.status_code}"),
            )
        if registration.wire_format is WireFormat.CSV:
            # A CSV profile is a flat projection and does not round-trip to a
            # SourceProfile. Reported as NOT_SUPPORTED rather than parsed badly: the
            # matcher degrades to name and structure for this source, and says so.
            return NoResponse(
                source_id=source_id,
                retrieved_at=datetime.now(UTC),
                latency_ms=(time.monotonic() - started) * 1000.0,
                reason=FailureReason.NOT_SUPPORTED,
                detail="a CSV profile is a flat projection and does not parse back to a "
                "SourceProfile; Isim runs without an instance signal for this source",
            )
        try:
            profile = SourceProfile.model_validate(
                payload_of(response.text, registration.wire_format)
            )
        except (WireError, ValueError) as exc:
            return self._no_response(registration, started, FailureReason.PROTOCOL, exc)
        return Answered(
            source_id=source_id,
            retrieved_at=datetime.now(UTC),
            latency_ms=(time.monotonic() - started) * 1000.0,
            payload=profile,
        )

    def fetch_context(
        self,
        source_id: str,
        keys: Sequence[str],
        terms: Sequence[str],
        *,
        hops: int = 3,
        cap: int = 60,
        floor: float = 0.3,
    ) -> SourceResult[ContextResponse]:
        """`GET /context` — one source's own PK/FK neighbourhood of the query (Part C).

        A complete search with no seeds is `AnsweredEmpty`. A truncated search
        preserves its `Answered` payload and coverage details, even with zero seeds.
        Failures return `NoResponse` with their reason. There is no retry (`§16.1`).
        """
        registration = self.registration(source_id)
        started = time.monotonic()
        params: list[tuple[str, str]] = [("key", key) for key in keys]
        params += [("term", term) for term in terms]
        params += [("hops", str(hops)), ("cap", str(cap)), ("floor", str(floor))]
        try:
            # A neighbourhood walk is many sequential queries, not one: it gets a longer wait
            # than the 2s a single /query is held to, or a healthy registry would read as silent.
            response = self._get(
                registration,
                "/context",
                params,
                timeout=max(registration.budget_s, CONTEXT_MIN_WAIT_S),
            )
        except httpx.TimeoutException as exc:
            return self._no_response(registration, started, FailureReason.TIMEOUT, exc)
        except httpx.HTTPError as exc:
            return self._no_response(registration, started, FailureReason.TRANSPORT, exc)
        if response.status_code in {404, 405, 501}:
            return self._no_response(
                registration,
                started,
                FailureReason.NOT_SUPPORTED,
                RuntimeError("this wrapper does not serve /context (it predates Part C)"),
            )
        if response.status_code != 200:
            return self._no_response(
                registration,
                started,
                FailureReason.SOURCE_ERROR,
                RuntimeError(f"HTTP {response.status_code}: {response.text[:120]}"),
            )
        try:
            context = ContextResponse.model_validate_json(response.text)
            if context.source_id != source_id:
                raise ValueError(
                    f"context source id {context.source_id!r} does not match {source_id!r}"
                )
        except ValueError as exc:
            return self._no_response(registration, started, FailureReason.PROTOCOL, exc)
        retrieved = datetime.now(UTC)
        latency = (time.monotonic() - started) * 1000.0
        if context.seed_count == 0 and not context.truncated:
            return AnsweredEmpty(
                source_id=source_id, retrieved_at=retrieved, latency_ms=latency
            )
        return Answered(
            source_id=source_id, retrieved_at=retrieved, latency_ms=latency, payload=context
        )

    def health_view(self) -> dict[str, SourceResult[HealthResponse]]:
        """One view for `bin/setu status` and the `§19.2` source strip."""
        return {r.source_id: self.fetch_health(r.source_id) for r in self.registrations}

    # ── internals ───────────────────────────────────────────────────────────────

    def post_json(
        self, source_id: str, path: str, body: Mapping[str, object]
    ) -> SourceResult[dict[str, object]]:
        """POST JSON to a wrapper, as the tri-state.

        200/201 is a filed (or already-filed) case. 503 is the store not
        answering — `NO_RESPONSE`, never an empty case (`§14.2`, `§17`). A
        400 is a bad request the caller must not treat as success.
        """
        registration = self.registration(source_id)
        started = time.monotonic()
        try:
            response = self._post(registration, path, body)
        except httpx.TimeoutException as exc:
            return self._no_response(registration, started, FailureReason.TIMEOUT, exc)
        except httpx.HTTPError as exc:
            return self._no_response(registration, started, FailureReason.TRANSPORT, exc)
        if response.status_code in {200, 201}:
            try:
                payload = response.json()
            except ValueError as exc:
                return self._no_response(registration, started, FailureReason.PROTOCOL, exc)
            if not isinstance(payload, dict):
                return self._no_response(
                    registration,
                    started,
                    FailureReason.PROTOCOL,
                    RuntimeError("POST response is not a JSON object"),
                )
            return Answered(
                source_id=source_id,
                retrieved_at=datetime.now(UTC),
                latency_ms=(time.monotonic() - started) * 1000.0,
                payload=payload,
            )
        reason = (
            FailureReason.SOURCE_ERROR
            if response.status_code >= 500
            else FailureReason.PROTOCOL
        )
        detail = response.text.strip().replace("\n", " ")[:200] or f"HTTP {response.status_code}"
        return self._no_response(
            registration,
            started,
            reason,
            RuntimeError(f"HTTP {response.status_code}: {detail}"),
        )

    def _get(
        self,
        registration: SourceRegistration,
        path: str,
        params: Sequence[tuple[str, str]] | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        url = registration.url(path)
        wait = registration.budget_s if timeout is None else timeout
        # `params` is passed only when given, so a test double with the original two-argument
        # `get(url, timeout=...)` signature keeps working for every pre-Part-C operation.
        extra: dict[str, Sequence[tuple[str, str]]] = {} if params is None else {"params": params}
        if self.client is not None:
            return self.client.get(url, timeout=wait, **extra)  # type: ignore[arg-type]
        return httpx.get(url, timeout=wait, **extra)  # type: ignore[arg-type]

    def _post(
        self, registration: SourceRegistration, path: str, body: Mapping[str, object]
    ) -> httpx.Response:
        url = registration.url(path)
        payload = dict(body)
        headers: dict[str, str] = {}
        if self.app_root is not None:
            # `POST /case` takes the same source-scoped key as the MoRTH editor. Without
            # an attached key the wrapper answers 401 and nothing is filed (`§14.2`).
            key = stored_key(self.app_root, registration.source_id, registration.base_url)
            if key is not None:
                headers[KEY_HEADER] = key
        if self.client is not None:
            return self.client.post(
                url, json=payload, headers=headers, timeout=registration.budget_s
            )
        return httpx.post(url, json=payload, headers=headers, timeout=registration.budget_s)

    def _no_response(
        self,
        registration: SourceRegistration,
        started: float,
        reason: FailureReason,
        exc: BaseException,
    ) -> NoResponse:
        detail = f"{type(exc).__name__}: {exc}".split("\n")[0][:200]
        if reason is FailureReason.TIMEOUT:
            detail = f"budget {registration.budget_ms}ms expired — {detail}"
        return NoResponse(
            source_id=registration.source_id,
            retrieved_at=datetime.now(UTC),
            latency_ms=(time.monotonic() - started) * 1000.0,
            reason=reason,
            detail=detail,
        )


def format_sources(
    catalog: SourceCatalog,
    results: Mapping[str, SourceResult[HealthResponse]],
) -> str:
    """The catalog's own view of the five sources (`§19.2`'s source strip in text).

    Deliberately not the same thing as `bin/setu status`, which reports on **processes**
    — pid, port, up or down — and is the operator's view. This is the **mediator's** view:
    what each source says it is, and whether it is answering the mediator. A source can be
    a healthy process the mediator cannot parse (`PROTOCOL`), and only one of these two
    views can say so.
    """
    lines = [
        f"{'SOURCE':<11}{'WIRE':<6}{'OUTCOME':<14}{'ENGINE':<17}{'LATENCY':>9}  DETAIL",
    ]
    for registration in catalog.registrations:
        result = results.get(registration.source_id)
        wire = registration.wire_format.value
        if result is None:
            lines.append(f"{registration.source_id:<11}{wire:<6}{'not probed':<14}")
            continue
        latency = f"{result.latency_ms:.0f}ms"
        match result:
            case Answered(payload=health):
                lines.append(
                    f"{registration.source_id:<11}{wire:<6}{health.status.value:<14}"
                    f"{health.engine.value:<17}{latency:>9}  {health.database}"
                )
            case AnsweredEmpty():
                lines.append(
                    f"{registration.source_id:<11}{wire:<6}{'ANSWERED_EMPTY':<14}"
                    f"{'-':<17}{latency:>9}"
                )
            case NoResponse(reason=reason, detail=detail):
                lines.append(
                    f"{registration.source_id:<11}{wire:<6}{'NO_RESPONSE':<14}"
                    f"{'-':<17}{latency:>9}  {reason.value}: {detail}"
                )
    answered, silent = answered_sources(results)
    lines.append("")
    lines.append(f"answered: {len(answered)}/{len(catalog.registrations)}")
    if silent:
        lines.append(
            f"did NOT answer: {', '.join(silent)} — this is not the same as holding "
            f"no record (§14.2), and any verdict needing one of these is "
            f"INSUFFICIENT_EVIDENCE"
        )
    return "\n".join(lines) + "\n"


def answered_sources[PayloadT](
    results: Mapping[str, SourceResult[PayloadT]],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Split a result set into (answered, did not answer).

    Returned as two lists rather than one filtered list, because `§15` requires the
    response to name the sources that failed as well as the ones that answered, and
    `§16.2` needs the missing ones named on screen. A caller that only kept the
    successes could not do either.
    """
    answered: list[str] = []
    silent: list[str] = []
    for source_id, result in results.items():
        if isinstance(result, Answered | AnsweredEmpty):
            answered.append(source_id)
        else:
            silent.append(source_id)
    return tuple(answered), tuple(silent)


def unavailable_detail[PayloadT](
    results: Iterable[SourceResult[PayloadT]],
) -> dict[str, str]:
    """Per-source reason for every source that did not answer (`§16.1`, `§16.2`).

    "Unavailable" with no reason is the kind of non-answer that makes an operator
    distrust the whole screen, so the reason travels with the failure.
    """
    return {
        result.source_id: f"{result.reason.value}: {result.detail}"
        for result in results
        if isinstance(result, NoResponse)
    }
