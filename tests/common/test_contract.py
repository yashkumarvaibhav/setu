"""The source contract (`§4.7`), and above all the tri-state that `§14.2` rests on.

The verify command for SETU-0002 names this file, so what is asserted here is what the
contract is taken to promise. Tests are grouped by the thing they defend, not by module.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter, ValidationError

from common.result import (
    Answered,
    AnsweredEmpty,
    FailureReason,
    NoResponse,
    Outcome,
    SourceResult,
)

NOW = datetime(2026, 9, 3, 12, 0, tzinfo=UTC)

Rows = tuple[dict[str, str], ...]
RESULT: TypeAdapter[SourceResult[Rows]] = TypeAdapter(SourceResult[Rows])


def answered(rows: Rows) -> Answered[Rows]:
    return Answered[Rows](source_id="rto", retrieved_at=NOW, latency_ms=11.5, payload=rows)


def answered_empty() -> AnsweredEmpty:
    return AnsweredEmpty(source_id="insurance", retrieved_at=NOW, latency_ms=9.0)


def no_response(reason: FailureReason = FailureReason.TIMEOUT) -> NoResponse:
    return NoResponse(
        source_id="insurance",
        retrieved_at=NOW,
        latency_ms=2000.0,
        reason=reason,
        detail="per-source budget of 2000ms expired",
    )


# ── The tri-state ───────────────────────────────────────────────────────────────────────
# §14.2, D-007. "The source answered nothing" and "the source did not answer" are different
# facts about the world, and the design's central claim is that Setu never confuses them.


class TestTriState:
    def test_answered_empty_is_not_no_response(self) -> None:
        assert answered_empty() != no_response()

    def test_neither_is_none(self) -> None:
        """`Optional[list[Row]]` is the representation this type exists to replace: it makes
        the two cases indistinguishable once they are `None` and `[]`."""
        assert answered_empty() is not None
        assert no_response() is not None

    @pytest.mark.parametrize(
        "result",
        [answered(()), answered(({"a": "1"},)), answered_empty(), no_response()],
        ids=["answered-no-rows", "answered-rows", "answered-empty", "no-response"],
    )
    def test_truthiness_is_refused_rather_than_answered_wrongly(
        self, result: SourceResult[Rows]
    ) -> None:
        """`if not result` is the exact line that turns a timeout into a fine.

        Any truth value at all would let it run: `True` silently treats a dead source as
        one that answered, `False` silently treats it as one that answered nothing. So the
        type refuses, loudly, at the line that made the mistake.
        """
        with pytest.raises(TypeError, match="no truth value"):
            bool(result)

        with pytest.raises(TypeError, match=re.escape("§14.2")):
            if not result:
                pass

    def test_only_answered_carries_a_payload(self) -> None:
        """There is no empty container on the other two to be mistaken for "found nothing"."""
        assert not hasattr(answered_empty(), "payload")
        assert not hasattr(no_response(), "payload")

    def test_a_source_that_did_not_answer_always_says_why(self) -> None:
        """`§16.1`, `§16.2`: the GUI names the missing source *and* what happened to it."""
        with pytest.raises(ValidationError):
            NoResponse(source_id="theft", retrieved_at=NOW, latency_ms=1.0)  # type: ignore[call-arg]

    def test_unsupported_is_a_non_answer_not_an_empty_answer(self) -> None:
        """`D-012`: a source with no identity column cannot serve `/candidates`. It has not
        told us there are no candidates — it has told us it cannot be asked."""
        unsupported = no_response(FailureReason.NOT_SUPPORTED)
        assert isinstance(unsupported, NoResponse)
        assert unsupported.outcome is Outcome.NO_RESPONSE

    def test_the_union_is_exhaustive_and_matchable(self) -> None:
        seen: list[str] = []
        for result in (answered(({"a": "1"},)), answered_empty(), no_response()):
            match result:
                case Answered(payload=rows):
                    seen.append(f"answered:{len(rows)}")
                case AnsweredEmpty():
                    seen.append("empty")
                case NoResponse(reason=reason):
                    seen.append(f"silent:{reason.value}")
        assert seen == ["answered:1", "empty", "silent:TIMEOUT"]

    @pytest.mark.parametrize(
        "result",
        [answered(({"registration_mark": "X"},)), answered_empty(), no_response()],
        ids=["answered", "answered-empty", "no-response"],
    )
    def test_round_trips_through_json_as_its_own_case(self, result: SourceResult[Rows]) -> None:
        """The distinction has to survive the wire, or it only holds inside one process."""
        restored = RESULT.validate_json(RESULT.dump_json(result))
        assert restored == result
        assert type(restored) is type(result)

    def test_json_keeps_the_two_absences_apart(self) -> None:
        empty = RESULT.dump_json(answered_empty())
        silent = RESULT.dump_json(no_response())
        assert empty != silent
        assert b"ANSWERED_EMPTY" in empty
        assert b"NO_RESPONSE" in silent

    def test_results_are_frozen(self) -> None:
        """Later pipeline stages read these; one that rewrote a result in place would make
        `§15`'s provenance describe something the source never said."""
        with pytest.raises(ValidationError):
            answered_empty().source_id = "somewhere-else"
