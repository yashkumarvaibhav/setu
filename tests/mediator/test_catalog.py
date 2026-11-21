"""The mediator's source catalog (`SETU-0018`, `§4.7`, `§10.3`, `§16`, `D-009`).

Three claims carry this task, and each is asserted against something that would
otherwise pass review.

**A source that did not answer is not a source that answered nothing** (`§16.1`,
`§14.2`). Tested against a real socket that accepts and never replies, so the budget is
the thing being measured rather than a mock's opinion of it.

**Adding a source is a registration, not a code change** (`§4.7`). Tested by registering
a sixth source in a copied config and requiring the catalog to pick it up with no code
touched.

**Drift names the rules it broke** (`§16.3`). A diff that reports a dropped column and
leaves someone to work out which rule read it has not done what `§16.3` promises.
"""

from __future__ import annotations

import socket
import threading
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from common.context import ContextResponse
from common.descriptor import SourceDescriptor
from common.result import Answered, AnsweredEmpty, FailureReason, NoResponse
from common.vocabulary import AttributeType, DateFormat, PlateFormat, WireFormat
from mediator.catalog import (
    DEFAULT_BUDGET_MS,
    SourceCatalog,
    SourceRegistration,
    answered_sources,
    load_registrations,
    unavailable_detail,
)
from mediator.drift import (
    ChangeKind,
    MappingRule,
    broken_rules,
    diff,
    report,
)
from wrappers.anpr import DESCRIPTOR as ANPR
from wrappers.insurance import DESCRIPTOR as INSURANCE
from wrappers.rto import DESCRIPTOR as RTO
from wrappers.serialize import SERIALIZERS, Envelope
from wrappers.theft import DESCRIPTOR as THEFT

APP_ROOT = Path(__file__).resolve().parents[2]
FIVE = ("anpr", "insurance", "morth", "rto", "theft")
ENVELOPE = Envelope("test", "1", "2026-09-04T00:00:00Z")


# ── registration comes from config, not from code ───────────────────────────────


def test_the_five_sources_are_registered_from_the_service_registry() -> None:
    registrations = load_registrations(APP_ROOT)
    assert {r.source_id for r in registrations} == set(FIVE)
    by_id = {r.source_id: r for r in registrations}
    assert by_id["insurance"].wire_format is WireFormat.XML
    assert by_id["theft"].wire_format is WireFormat.CSV
    assert by_id["anpr"].wire_format is WireFormat.JSON
    assert by_id["rto"].base_url.endswith(":7103")
    assert all(r.budget_ms > 0 for r in registrations)


def test_the_mediator_and_the_gui_are_not_sources() -> None:
    """Only `kind = "wrapper"` entries are sources. The mediator is not one of its own."""
    ids = {r.source_id for r in load_registrations(APP_ROOT)}
    assert "mediator" not in ids
    assert "gui" not in ids


def test_a_sixth_source_needs_no_change_to_catalog_code(tmp_path: Path) -> None:
    """`§4.7` — "adding a source is a registration, not a code change", as an assertion."""
    config = tmp_path / "config"
    config.mkdir()
    original = (APP_ROOT / "config" / "services.toml").read_text(encoding="utf-8")
    (config / "services.toml").write_text(
        original
        + """
[services.warehouse]
port = 7199
kind = "wrapper"
wire = "JSON"
engine = "SQLITE"
budget_ms = 1500
health_path = "/health"
""",
        encoding="utf-8",
    )
    registrations = load_registrations(tmp_path)
    assert {r.source_id for r in registrations} == set(FIVE) | {"warehouse"}
    sixth = next(r for r in registrations if r.source_id == "warehouse")
    assert sixth.base_url.endswith(":7199")
    assert sixth.budget_ms == 1500
    catalog = SourceCatalog.from_app(tmp_path)
    assert "warehouse" in catalog.source_ids


def test_a_registration_without_a_budget_falls_back_rather_than_crashing(
    tmp_path: Path,
) -> None:
    config = tmp_path / "config"
    config.mkdir()
    (config / "services.toml").write_text(
        'bind = "127.0.0.1"\n\n[services.solo]\nport = 7150\nkind = "wrapper"\nwire = "JSON"\n',
        encoding="utf-8",
    )
    only = load_registrations(tmp_path)[0]
    assert only.budget_ms == DEFAULT_BUDGET_MS


# ── §16.1: silence is not emptiness ─────────────────────────────────────────────


@pytest.fixture
def black_hole() -> Iterator[int]:
    """A socket that accepts a connection and never answers.

    A real listener rather than a mock, because the property under test is that the
    budget expires — and a mock that raises `Timeout` on demand proves the handler, not
    the budget.
    """
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    port = int(server.getsockname()[1])
    held: list[socket.socket] = []
    stop = threading.Event()

    def accept_forever() -> None:
        server.settimeout(0.2)
        while not stop.is_set():
            try:
                connection, _ = server.accept()
            except (TimeoutError, OSError):
                continue
            held.append(connection)

    thread = threading.Thread(target=accept_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        stop.set()
        thread.join(timeout=2)
        for connection in held:
            connection.close()
        server.close()


def test_a_source_that_never_answers_is_no_response_within_its_budget(
    black_hole: int,
) -> None:
    """`§16.1` — bounded, not waited on. And `NO_RESPONSE`, never an empty answer."""
    import time

    catalog = SourceCatalog(
        registrations=(
            SourceRegistration(
                source_id="stalled",
                base_url=f"http://127.0.0.1:{black_hole}",
                wire_format=WireFormat.JSON,
                budget_ms=300,
            ),
        )
    )
    started = time.monotonic()
    result = catalog.fetch_descriptor("stalled")
    elapsed_ms = (time.monotonic() - started) * 1000.0

    assert isinstance(result, NoResponse)
    assert result.reason is FailureReason.TIMEOUT
    assert "300ms" in result.detail
    assert not isinstance(result, AnsweredEmpty)
    # Bounded: generous headroom for a loaded CI box, but nowhere near "waited on".
    assert elapsed_ms < 3000, f"budget of 300ms took {elapsed_ms:.0f}ms"
    # And nothing was cached from a source that said nothing.
    assert catalog.descriptor_of("stalled") is None


def test_a_result_refuses_truthiness_so_the_conflation_cannot_be_written(
    black_hole: int,
) -> None:
    """`common.result` — `if not result` is the exact line `§14.2` exists to prevent."""
    catalog = SourceCatalog(
        registrations=(
            SourceRegistration(
                "stalled", f"http://127.0.0.1:{black_hole}", WireFormat.JSON, budget_ms=200
            ),
        )
    )
    result = catalog.fetch_descriptor("stalled")
    with pytest.raises(TypeError, match="no truth value"):
        bool(result)


def test_an_unreachable_port_is_transport_not_timeout() -> None:
    """Different failures, different reasons — "unavailable" with no reason is a non-answer."""
    catalog = SourceCatalog(
        registrations=(
            SourceRegistration("dead", "http://127.0.0.1:1", WireFormat.JSON, budget_ms=500),
        )
    )
    result = catalog.fetch_descriptor("dead")
    assert isinstance(result, NoResponse)
    assert result.reason is FailureReason.TRANSPORT
    assert result.detail


# ── parsing, against a stub transport ───────────────────────────────────────────


def _stub_client(bodies: dict[str, tuple[int, str]]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        status, text = bodies.get(request.url.path, (404, ""))
        return httpx.Response(status, text=text)

    return httpx.Client(transport=httpx.MockTransport(handler))


def _catalog_for(descriptor: SourceDescriptor, wire_format: WireFormat) -> SourceCatalog:
    body = SERIALIZERS[wire_format].render(ENVELOPE, descriptor)
    return SourceCatalog(
        registrations=(
            SourceRegistration(descriptor.source_id, "http://source", wire_format),
        ),
        client=_stub_client({"/descriptor": (200, body)}),
    )


@pytest.mark.parametrize(
    ("descriptor", "wire_format"),
    [
        (ANPR, WireFormat.JSON),
        (INSURANCE, WireFormat.XML),
        (THEFT, WireFormat.CSV),
        (RTO, WireFormat.JSON),
    ],
    ids=lambda value: getattr(value, "source_id", getattr(value, "value", str(value))),
)
def test_a_descriptor_is_fetched_and_cached_in_its_own_format(
    descriptor: SourceDescriptor, wire_format: WireFormat
) -> None:
    catalog = _catalog_for(descriptor, wire_format)
    result = catalog.fetch_descriptor(descriptor.source_id)
    assert isinstance(result, Answered)
    assert result.payload == descriptor
    cached = catalog.descriptor_of(descriptor.source_id)
    assert cached is not None
    assert cached.descriptor == descriptor
    assert cached.stale is False


def test_an_unparseable_body_is_protocol_not_empty() -> None:
    """`§16.3` — what drift looks like from the caller's side, before the diff runs."""
    catalog = SourceCatalog(
        registrations=(SourceRegistration("anpr", "http://source", WireFormat.JSON),),
        client=_stub_client({"/descriptor": (200, "this is not a descriptor")}),
    )
    result = catalog.fetch_descriptor("anpr")
    assert isinstance(result, NoResponse)
    assert result.reason is FailureReason.PROTOCOL


def test_a_descriptor_from_another_source_is_rejected_without_caching() -> None:
    foreign = SERIALIZERS[WireFormat.JSON].render(ENVELOPE, RTO)
    catalog = SourceCatalog(
        registrations=(SourceRegistration("anpr", "http://source", WireFormat.JSON),),
        client=_stub_client({"/descriptor": (200, foreign)}),
    )
    result = catalog.fetch_descriptor("anpr")
    assert isinstance(result, NoResponse)
    assert result.reason is FailureReason.PROTOCOL
    assert catalog.descriptor_of("anpr") is None


def test_an_empty_context_from_another_source_is_a_protocol_failure() -> None:
    foreign = ContextResponse(source_id="rto", schema_version="1", seed_count=0)
    catalog = SourceCatalog(
        registrations=(SourceRegistration("anpr", "http://source", WireFormat.JSON),),
        client=_stub_client({"/context": (200, foreign.model_dump_json())}),
    )
    result = catalog.fetch_context("anpr", ["ZZ0AAA0005"], [])
    assert isinstance(result, NoResponse)
    assert result.reason is FailureReason.PROTOCOL


@pytest.mark.parametrize("truncated", (False, True), ids=("complete", "truncated"))
def test_zero_seed_context_is_empty_only_when_the_search_is_complete(truncated: bool) -> None:
    context = ContextResponse(
        source_id="anpr", schema_version="1", seed_count=0, truncated=truncated,
        notes=("coverage incomplete",) if truncated else (),
    )
    catalog = SourceCatalog(
        registrations=(SourceRegistration("anpr", "http://source", WireFormat.JSON),),
        client=_stub_client({"/context": (200, context.model_dump_json())}),
    )
    result = catalog.fetch_context("anpr", [], ["query"])
    if truncated:
        assert isinstance(result, Answered)
        assert result.payload == context
    else:
        assert isinstance(result, AnsweredEmpty)


def test_an_http_error_is_source_error() -> None:
    catalog = SourceCatalog(
        registrations=(SourceRegistration("anpr", "http://source", WireFormat.JSON),),
        client=_stub_client({"/descriptor": (500, "boom")}),
    )
    result = catalog.fetch_descriptor("anpr")
    assert isinstance(result, NoResponse)
    assert result.reason is FailureReason.SOURCE_ERROR


def test_a_failed_refresh_marks_the_cached_copy_stale_rather_than_serving_it_as_live() -> None:
    """`§16.1` — never a cached value presented as live."""
    body = SERIALIZERS[WireFormat.JSON].render(ENVELOPE, ANPR)
    responses = {"/descriptor": (200, body)}
    catalog = SourceCatalog(
        registrations=(SourceRegistration("anpr", "http://source", WireFormat.JSON),),
        client=_stub_client(responses),
    )
    assert isinstance(catalog.fetch_descriptor("anpr"), Answered)
    cached = catalog.descriptor_of("anpr")
    assert cached is not None and cached.stale is False

    responses["/descriptor"] = (503, "")
    results = catalog.refresh()
    assert isinstance(results["anpr"], NoResponse)
    still = catalog.descriptor_of("anpr")
    assert still is not None
    assert still.descriptor == ANPR, "the copy is kept — a stale descriptor beats none"
    assert still.stale is True, "but it must not read as evidence the source is answering"


def test_one_dead_source_does_not_stop_the_others() -> None:
    good = SERIALIZERS[WireFormat.JSON].render(ENVELOPE, ANPR)
    catalog = SourceCatalog(
        registrations=(
            SourceRegistration("anpr", "http://good", WireFormat.JSON),
            SourceRegistration("rto", "http://bad", WireFormat.JSON, budget_ms=200),
        ),
        client=httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, text=good)
                if request.url.host == "good"
                else httpx.Response(503, text="")
            )
        ),
    )
    results = catalog.refresh()
    assert isinstance(results["anpr"], Answered)
    assert isinstance(results["rto"], NoResponse)
    answered, silent = answered_sources(results)
    assert answered == ("anpr",)
    assert silent == ("rto",)
    detail = unavailable_detail(results.values())
    assert "rto" in detail
    assert detail["rto"], "a source named as unavailable must say why"


# ── §16.3: drift, and the rules it broke ────────────────────────────────────────


def _renamed(descriptor: SourceDescriptor, relation: str, old: str, new: str) -> SourceDescriptor:
    """The same descriptor with one attribute renamed — what a drifting source looks like."""
    payload = descriptor.model_dump()
    for rel in payload["relations"]:
        if rel["name"] != relation:
            continue
        for attribute in rel["attributes"]:
            if attribute["name"] == old:
                attribute["name"] = new
        rel["primary_key"] = [new if k == old else k for k in rel["primary_key"]]
    if payload["shared_key"]["attribute"] == old:
        payload["shared_key"]["attribute"] = new
    return SourceDescriptor.model_validate(payload)


def test_a_renamed_attribute_is_reported_as_dropped_and_added() -> None:
    after = _renamed(INSURANCE, "policy", "pol_status", "policy_state")
    changes = diff(INSURANCE, after)
    kinds = {(c.kind, c.attribute) for c in changes}
    assert (ChangeKind.ATTRIBUTE_DROPPED, "pol_status") in kinds
    assert (ChangeKind.ATTRIBUTE_ADDED, "policy_state") in kinds


def test_drift_names_exactly_which_mapping_rules_broke() -> None:
    """`§16.3`'s actual promise — a diff alone leaves someone to work that out."""
    after = _renamed(INSURANCE, "policy", "pol_status", "policy_state")
    rules = [
        MappingRule("MR-011", "insurance", "policy", "pol_status"),
        MappingRule("MR-012", "insurance", "policy", "end_dt"),
        MappingRule("MR-004", "rto", "registration", "make"),
    ]
    broken = broken_rules(diff(INSURANCE, after), rules)
    assert [b.rule.rule_id for b in broken] == ["MR-011"]
    assert "pol_status" in broken[0].describe()
    text = report(diff(INSURANCE, after), broken)
    assert "MR-011" in text
    assert "MR-012" not in text
    assert "SCHEMA DRIFT" in text


def test_a_dropped_relation_breaks_every_rule_that_read_it() -> None:
    # The Part A view: dropping `claim` from the full descriptor would leave Part C's
    # `claim_assessment` referencing a relation the source no longer declares, which the
    # descriptor refuses to represent at all (`§4`).
    from common.context import core_view

    payload = core_view(INSURANCE).model_dump()
    payload["relations"] = [r for r in payload["relations"] if r["name"] != "claim"]
    after = SourceDescriptor.model_validate(payload)
    rules = [
        MappingRule("MR-020", "insurance", "claim", "claim_amount_inr"),
        MappingRule("MR-021", "insurance", "claim", "claim_status"),
        MappingRule("MR-011", "insurance", "policy", "pol_status"),
    ]
    broken = broken_rules(diff(core_view(INSURANCE), after), rules)
    assert {b.rule.rule_id for b in broken} == {"MR-020", "MR-021"}


def test_a_changed_date_format_is_breaking_because_it_fails_quietly() -> None:
    """A rule parsing DD-MM-YYYY against YYYY-MM-DD returns the wrong day, not an error."""
    payload = INSURANCE.model_dump()
    for rel in payload["relations"]:
        for attribute in rel["attributes"]:
            if attribute["name"] == "end_dt":
                attribute["date_format"] = DateFormat.ISO_DATE.value
    after = SourceDescriptor.model_validate(payload)
    changes = diff(INSURANCE, after)
    change = next(c for c in changes if c.kind is ChangeKind.DATE_FORMAT_CHANGED)
    assert change.breaking is True
    broken = broken_rules(changes, [MappingRule("MR-012", "insurance", "policy", "end_dt")])
    assert [b.rule.rule_id for b in broken] == ["MR-012"]


def test_a_changed_plate_format_breaks_every_rule_on_that_source() -> None:
    """`§10.2` inverts every predicate through it — a wrong one returns zero rows."""
    payload = THEFT.model_dump()
    payload["shared_key"]["plate_format"] = PlateFormat.COMPACT_UPPER.value
    after = SourceDescriptor.model_validate(payload)
    changes = diff(THEFT, after)
    assert any(c.kind is ChangeKind.SHARED_KEY_CHANGED for c in changes)
    broken = broken_rules(
        changes, [MappingRule("MR-030", "theft", "theft_report", "recovery_status")]
    )
    assert [b.rule.rule_id for b in broken] == ["MR-030"]


def test_an_added_attribute_breaks_nothing() -> None:
    payload = ANPR.model_dump()
    for rel in payload["relations"]:
        if rel["name"] == "plate_reads":
            rel["attributes"] = [
                *rel["attributes"],
                {
                    "name": "weather",
                    "declared_type": AttributeType.STRING.value,
                    "nullable": True,
                    "is_key": False,
                    "is_foreign_key": False,
                    "references": None,
                    "date_format": None,
                    "document_path": None,
                    "description": None,
                },
            ]
    after = SourceDescriptor.model_validate(payload)
    changes = diff(ANPR, after)
    assert [c.kind for c in changes] == [ChangeKind.ATTRIBUTE_ADDED]
    assert changes[0].breaking is False
    assert broken_rules(changes, [MappingRule("MR-001", "anpr", "plate_reads", "plate_text")]) == []


def test_an_identical_descriptor_reports_no_drift() -> None:
    assert diff(RTO, RTO) == []
    assert report([], []) == "no schema drift detected\n"


def test_diffing_two_different_sources_is_refused() -> None:
    """Not drift — a bug in the caller, and one that would report nonsense."""
    with pytest.raises(ValueError, match="refusing to diff"):
        diff(ANPR, RTO)


# ── D-009 ───────────────────────────────────────────────────────────────────────


def test_the_mediator_imports_no_database_driver_anywhere() -> None:
    """`D-009` — an examiner reading `psycopg.connect` here has found the federation
    argument to be decoration. `tests/test_isolation.py` asserts this over the whole
    tree; it is repeated here because it is this task's acceptance criterion."""
    import ast

    mediator = APP_ROOT / "src" / "mediator"
    for path in sorted(mediator.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                head = name.split(".")[0]
                assert head not in {"psycopg", "pymysql", "sqlite3", "mariadb"}, (
                    f"{path.name} imports {name}"
                )
                assert not name.startswith("sources."), f"{path.name} imports {name}"
                assert not name.startswith("manage."), f"{path.name} imports {name}"
