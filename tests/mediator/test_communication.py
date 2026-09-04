"""P02 phase demo, machine-checked (`SETU-0019`, `§4.7`, `§16`, `D-003`, `D-009`).

`SETU-0019`'s acceptance asks for two things to be **demonstrated** rather than described:
that stopping a wrapper produces `NO_RESPONSE` inside its budget, timed; and that renaming
a column produces a descriptor diff naming the changed attribute.

The rest of the demo is the document and the owner check. What lives here is the part a
document cannot assert.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from common.result import NoResponse
from common.vocabulary import WireFormat
from mediator.catalog import SourceCatalog, SourceRegistration, load_registrations
from mediator.drift import ChangeKind, diff
from mediator.wire import parse_descriptor
from wrappers.serialize import SERIALIZERS, Envelope
from wrappers.theft import DESCRIPTOR as THEFT

APP_ROOT = Path(__file__).resolve().parents[2]
ENVELOPE = Envelope("test", "1", "2026-09-04T00:00:00Z")
BUDGET_MS = 400


def test_all_five_wrappers_are_registered_in_their_assigned_formats() -> None:
    """`D-003` — three wire formats across five wrappers, from config, not from code."""
    by_id = {r.source_id: r for r in load_registrations(APP_ROOT)}
    assert set(by_id) == {"anpr", "insurance", "rto", "theft", "morth"}
    assert by_id["anpr"].wire_format is WireFormat.JSON
    assert by_id["rto"].wire_format is WireFormat.JSON
    assert by_id["morth"].wire_format is WireFormat.JSON
    assert by_id["insurance"].wire_format is WireFormat.XML
    assert by_id["theft"].wire_format is WireFormat.CSV
    assert len({r.wire_format for r in by_id.values()}) == 3
    assert [by_id[s].base_url.rsplit(":", 1)[1] for s in ("anpr", "insurance", "rto")] == [
        "7101",
        "7102",
        "7103",
    ]


@pytest.fixture
def stalled_port() -> Iterator[int]:
    """A listener that accepts and never answers — a wrapper that has stopped responding.

    Deliberately not a mock. The property under test is that the **budget** expires, and a
    mock raising `Timeout` on demand would test the exception handler instead.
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


def test_a_stopped_wrapper_is_no_response_inside_its_budget(stalled_port: int) -> None:
    """`SETU-0019` acceptance: "verified by a timed test" (`§16.1`).

    The measurement matters as much as the outcome. `§16.1` says a slow source is
    *bounded*, not waited on — so this asserts both that the answer is `NO_RESPONSE` and
    that it arrived while the demo was still running.
    """
    catalog = SourceCatalog(
        registrations=(
            SourceRegistration(
                source_id="stopped",
                base_url=f"http://127.0.0.1:{stalled_port}",
                wire_format=WireFormat.JSON,
                budget_ms=BUDGET_MS,
            ),
        )
    )
    started = time.monotonic()
    result = catalog.fetch_descriptor("stopped")
    elapsed_ms = (time.monotonic() - started) * 1000.0

    assert isinstance(result, NoResponse)
    assert result.reason.value == "TIMEOUT"
    assert f"{BUDGET_MS}ms" in result.detail
    assert elapsed_ms < BUDGET_MS * 8, (
        f"budget was {BUDGET_MS}ms and the call took {elapsed_ms:.0f}ms — §16.1 bounds a "
        f"slow source rather than waiting on it"
    )
    # And the thing the whole design turns on: this is not an empty answer.
    with pytest.raises(TypeError, match="no truth value"):
        bool(result)


def test_renaming_a_column_produces_a_diff_that_names_it() -> None:
    """`SETU-0019` acceptance, and `§16.3` at the level P02 can reach.

    Naming the *broken mapping rules* is `SETU-0036`'s acceptance — no rules exist until
    `SETU-0026`. What P02 can show is that a renamed column is detected and named at all,
    which is the half GAV cannot do by itself (`C§5.1`).

    Done through the wire on purpose: serialize the drifted descriptor as `theft` would,
    parse it back, and diff. A diff of two in-memory objects would not prove the change
    survives the format the source actually speaks.
    """
    payload = THEFT.model_dump()
    for relation in payload["relations"]:
        if relation["name"] != "theft_report":
            continue
        for attribute in relation["attributes"]:
            if attribute["name"] == "recovery_status":
                attribute["name"] = "status_of_recovery"
    drifted = parse_descriptor(
        SERIALIZERS[WireFormat.CSV].render(
            ENVELOPE, THEFT.model_validate(payload)
        ),
        WireFormat.CSV,
    )
    changes = diff(THEFT, drifted)
    dropped = [c for c in changes if c.kind is ChangeKind.ATTRIBUTE_DROPPED]
    added = [c for c in changes if c.kind is ChangeKind.ATTRIBUTE_ADDED]

    assert [c.attribute for c in dropped] == ["recovery_status"]
    assert [c.attribute for c in added] == ["status_of_recovery"]
    assert dropped[0].breaking is True
    assert added[0].breaking is False
    assert "recovery_status" in dropped[0].describe()
    assert "theft.theft_report" in dropped[0].describe()


def test_an_unchanged_source_reports_no_drift() -> None:
    """The negative case: a detector that always fires is a detector nobody reads."""
    round_tripped = parse_descriptor(
        SERIALIZERS[WireFormat.CSV].render(ENVELOPE, THEFT), WireFormat.CSV
    )
    assert diff(THEFT, round_tripped) == []


def test_the_wire_format_is_the_only_thing_that_differs_between_sources() -> None:
    """`§4.7` — same four operations, whatever the format. That is rubric item 7's claim."""
    from wrappers.anpr import DESCRIPTOR as ANPR
    from wrappers.insurance import DESCRIPTOR as INSURANCE

    for descriptor in (ANPR, INSURANCE, THEFT):
        text = SERIALIZERS[descriptor.wire_format].render(ENVELOPE, descriptor)
        parsed = parse_descriptor(text, descriptor.wire_format)
        # Every source answers with the same shape: relations, a shared key, a version.
        assert parsed.relations
        assert parsed.shared_key.attribute
        assert parsed.schema_version
        # And each names the shared key differently (H1) in a different spelling (§4.6).
        assert parsed == descriptor


def test_the_five_sources_name_the_shared_key_five_ways() -> None:
    """`H1` — the descriptor is where the matcher learns this, not a config file."""
    from wrappers.anpr import DESCRIPTOR as ANPR
    from wrappers.insurance import DESCRIPTOR as INSURANCE
    from wrappers.morth import DESCRIPTOR as MORTH
    from wrappers.rto import DESCRIPTOR as RTO

    names = {
        d.source_id: d.shared_key.attribute for d in (ANPR, INSURANCE, RTO, THEFT, MORTH)
    }
    assert names == {
        "anpr": "plate_text",
        "insurance": "vehicle_regn",
        "rto": "registration_mark",
        "theft": "veh_reg_num",
        "morth": "vehicle_id",
    }
    assert len(set(names.values())) == 5
    formats = {d.shared_key.plate_format for d in (ANPR, INSURANCE, RTO, THEFT, MORTH)}
    assert len(formats) == 4, "four spellings — insurance and morth share compact (§4.6)"


def test_only_one_source_serves_candidates() -> None:
    """`D-012` — `§10.3` prunes the rest before dispatch, so "we did not ask" stays
    distinct from "it did not answer" (`§16`)."""
    from wrappers.anpr import DESCRIPTOR as ANPR
    from wrappers.insurance import DESCRIPTOR as INSURANCE
    from wrappers.morth import DESCRIPTOR as MORTH
    from wrappers.rto import DESCRIPTOR as RTO

    serving = [
        d.source_id for d in (ANPR, INSURANCE, RTO, THEFT, MORTH) if d.serves_candidates
    ]
    assert serving == ["rto"]


# ── the document's own claims ───────────────────────────────────────────────────


DOC = APP_ROOT / "docs" / "07-communication.md"


def test_the_document_states_its_rubric_item_on_the_first_line() -> None:
    first = DOC.read_text(encoding="utf-8").splitlines()[0]
    assert first == "**Rubric item 7 — establishing the communication between the data sources.**"


def test_the_document_contains_all_three_raw_wire_captures() -> None:
    """`SETU-0019` acceptance. Three formats answering the same question, side by side."""
    text = DOC.read_text(encoding="utf-8")
    assert "```json" in text
    assert "```xml" in text
    assert 'cert_no,veh_reg_num,scrapped_on' in text, "the CSV capture, header row and all"
    # The same vehicle in all three, in each source's own spelling (§4.6).
    assert '"plate_text": "ZZ 0A AA 0009"' in text
    assert "<vehicle_regn>ZZ0AAA0009</vehicle_regn>" in text
    assert "zz0aaa0009" in text


def test_the_documents_error_captures_are_the_messages_the_code_produces() -> None:
    """A document quoting an output it invented is worse than one quoting none.

    Both messages are generated here from the same code paths the wrappers use, and the
    document must contain them verbatim.
    """
    from wrappers.anpr import DESCRIPTOR as ANPR
    from wrappers.predicates import PredicateError, parse_query

    text = DOC.read_text(encoding="utf-8")

    with pytest.raises(PredicateError) as unknown:
        parse_query(ANPR, {"relation": ["plate_reads"], "plate_texx": ["ZZ"]})
    with pytest.raises(PredicateError) as operator:
        parse_query(ANPR, {"relation": ["plate_reads"], "plate_text": ["like:ZZ0A%"]})

    for message in (str(unknown.value), str(operator.value)):
        # The document wraps long lines, so compare on whitespace-collapsed text.
        flat_doc = " ".join(text.split())
        flat_message = " ".join(message.split())
        assert flat_message in flat_doc, f"07-communication.md misquotes: {message[:80]}"


def test_the_document_names_the_three_outcomes_and_why_they_differ() -> None:
    """`§14.2` is the design's central claim; the rubric document has to make it."""
    text = DOC.read_text(encoding="utf-8")
    for outcome in ("ANSWERED", "ANSWERED_EMPTY", "NO_RESPONSE"):
        assert outcome in text
    assert "did not answer" in text
    assert "answered nothing" in text
    assert "501" in text and "503" in text


def test_every_plate_the_document_shows_is_from_the_reserved_block() -> None:
    """`§6.4` — a rubric document is the most-read file in the repo."""
    import re

    text = DOC.read_text(encoding="utf-8")
    # Any plate-shaped token: two letters, a digit, a letter, two letters, four digits.
    for match in re.findall(r"\b([A-Za-z]{2}[ -]?\d[A-Za-z][ -]?[A-Za-z]{2}[ -]?\d{4})\b", text):
        assert match.upper().replace(" ", "").replace("-", "").startswith("ZZ"), match
