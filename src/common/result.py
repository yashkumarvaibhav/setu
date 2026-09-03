"""The tri-state. `§14.2` is the design's central claim and this is where it is made true.

A source can do three different things when the mediator asks it a question:

    ANSWERED        it answered, and it holds these rows
    ANSWERED_EMPTY  it answered, and it holds nothing for this key
    NO_RESPONSE     it did not answer — it timed out, errored, or was down

The second and third are routinely collapsed, because every convenient representation
collapses them. ``Optional[list[Row]]`` makes ``None`` and ``[]`` both falsy, so
``if not result`` treats a dead source exactly like an empty one. That single line is how a
network timeout becomes a citizen's fine (`D-007`): the insurance source is unreachable, the
mediator reads "no policy found", and the vehicle is reported as uninsured.

So the tri-state is three distinct types rather than one type with a flag:

* :class:`Answered` is the only one with a ``payload``. There is no ``rows`` attribute on
  the other two to read as empty — ``mypy`` rejects it and the runtime raises.
* :class:`NoResponse` carries a :class:`FailureReason`, so "we did not learn anything" can
  always say *why* it did not.
* ``__bool__`` raises. Truthiness is precisely the conflation this type exists to prevent,
  so asking for it is a bug, and it fails loudly at the point of the mistake rather than
  quietly in the verdict.

Every layer from wrapper to template carries this. That cost is paid everywhere, on
purpose (`D-007`, `§20` claim 1).
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, NoReturn

from pydantic import Field

from common.model import ContractModel


class Outcome(StrEnum):
    """Which of the three things the source did. The union's discriminator."""

    ANSWERED = "ANSWERED"
    ANSWERED_EMPTY = "ANSWERED_EMPTY"
    NO_RESPONSE = "NO_RESPONSE"


class FailureReason(StrEnum):
    """Why a source did not answer. Never blank — the GUI names the missing source and
    what happened to it (`§16.1`, `§16.2`), and "unavailable" with no reason is the kind of
    non-answer that makes an operator distrust the whole screen."""

    TIMEOUT = "TIMEOUT"
    """The per-source budget expired (`§16.1`). The source may be perfectly healthy."""

    TRANSPORT = "TRANSPORT"
    """Connection refused, DNS failure, socket reset — the wrapper was not reachable."""

    PROTOCOL = "PROTOCOL"
    """The wrapper answered something this contract cannot parse. Also what schema drift
    looks like from the caller's side before `§16.3` diffs the descriptor."""

    SOURCE_ERROR = "SOURCE_ERROR"
    """The wrapper answered, reporting that its own store failed it."""

    NOT_SUPPORTED = "NOT_SUPPORTED"
    """This source does not serve this operation — a source with no identity column cannot
    answer ``/candidates`` (`D-012`). It is deliberately *not* ``ANSWERED_EMPTY``: a source
    that cannot be asked has not told us there are no candidates. `§10.3` prunes these
    before dispatch, so reaching this value means the plan asked for something the
    descriptor said was unavailable."""


class _ResultBase(ContractModel):
    """What every outcome carries, whatever happened.

    `§15` requires the response to name the sources called, the sources that answered, the
    sources that failed with their error, and the latency of each. Those are per-source
    facts, so they live on the per-source result rather than being reassembled later from
    something that no longer remembers.
    """

    source_id: str = Field(min_length=1)
    retrieved_at: datetime
    """When the mediator finished waiting on this source — including when it gave up."""

    latency_ms: float = Field(ge=0.0)

    def __bool__(self) -> NoReturn:
        """Refuse truthiness.

        ``if not result`` is the exact line `§14.2` exists to prevent, and it is a natural
        thing to write. Making it raise turns the design's central failure mode into a
        loud, located error instead of a wrong verdict that looks fine.
        """
        raise TypeError(
            f"{type(self).__name__} has no truth value: 'answered nothing' and 'did not "
            "answer' are different (§14.2). Match on the type, or compare .outcome."
        )


class Answered[PayloadT](_ResultBase):
    """The source answered and holds something for this question."""

    outcome: Literal[Outcome.ANSWERED] = Outcome.ANSWERED
    payload: PayloadT


class AnsweredEmpty(_ResultBase):
    """The source answered, and holds nothing for this question.

    This is real, usable evidence: "the insurance registry has no policy for this vehicle"
    is what `§14` needs to reach `UNINSURED` at all. It carries no payload because there is
    nothing to carry — not because the payload is missing.
    """

    outcome: Literal[Outcome.ANSWERED_EMPTY] = Outcome.ANSWERED_EMPTY


class NoResponse(_ResultBase):
    """The source did not answer.

    This is the absence of evidence, and `§14.2` requires that it never be read as evidence
    of absence. A verdict that needed this source becomes ``INSUFFICIENT_EVIDENCE``
    (`D-007`), and enforcement never fires on it (`§17.1`).
    """

    outcome: Literal[Outcome.NO_RESPONSE] = Outcome.NO_RESPONSE
    reason: FailureReason
    detail: str = Field(default="", max_length=500)
    """Human-readable specifics for the operator — the exception text, the budget that
    expired. Never parsed; `reason` is the machine-readable half."""


type SourceResult[PayloadT] = Annotated[
    Answered[PayloadT] | AnsweredEmpty | NoResponse,
    Field(discriminator="outcome"),
]
"""What a wrapper call produced, as a closed union.

Closed because the three cases are exhaustive by construction, which is what lets a
``match`` over them be checked rather than trusted::

    match result:
        case Answered(payload=rows):    ...   # it answered, with these
        case AnsweredEmpty():           ...   # it answered, with nothing
        case NoResponse(reason=why):    ...   # it did not answer, because `why`
"""


# Building a validator is done at the call site with the concrete payload type, e.g.
#     QUERY_RESULT = TypeAdapter(SourceResult[QueryResponse])
# Pydantic needs the payload concrete to build a schema, and adapters are worth holding
# once per operation rather than constructing per call.
