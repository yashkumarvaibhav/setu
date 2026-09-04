"""What a wrapper needs from the source behind it (`SETU-0012`, `§4.7`).

Every wrapper is the same HTTP application over a different implementation of this
protocol. `SETU-0013`..`SETU-0017` each supply one: a descriptor computed from their
live schema, a profile computed from their live data, a translator that turns the
bounded predicate vocabulary into their own dialect, and a health report naming the
store they own.

The protocol returns **contract types**, not rows and dictionaries. That is what keeps
the wire format a serialization choice rather than five different APIs: `D-003` gives
`insurance` XML and `theft` CSV, and neither source implementation knows which.

Two things are deliberately absent.

There is no `execute(sql)` and nothing that takes a string a caller supplied. `§10.4`
gives the mediator predicates precisely so it cannot ask a source for arbitrary SQL, and
a protocol method that accepted one would make that bound a convention rather than a
property of the code.

`candidates` is a separate method rather than another predicate (`D-012`). A source with
no identity column raises :class:`OperationNotSupported`, which the framework renders as
`NOT_SUPPORTED` — and that is deliberately not "no candidates found": a source that
cannot be asked has not told us there are none (`§14.2`).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from common.descriptor import SourceDescriptor
from common.health import HealthResponse
from common.profile import SourceProfile
from common.query import CandidateRequest, CandidateResponse, QueryRequest, QueryResponse


class WrapperError(Exception):
    """Base for the errors a source implementation may raise at the framework."""


class OperationNotSupported(WrapperError):
    """This source does not serve this operation (`D-012`).

    Distinct from an empty answer on purpose. `§10.3` prunes sources whose descriptor
    says `serves_candidates=False` before dispatch, so reaching this means the plan
    asked for something the descriptor said was unavailable — which is worth a loud
    answer rather than a quiet empty one.
    """


class UnknownRelation(WrapperError):
    """The request named a relation this source does not declare."""


class SourceUnavailable(WrapperError):
    """The wrapper is up but its store is not (`§16.1`, `DEGRADED`).

    Raised rather than returned empty. An empty result here would be indistinguishable
    from a relation that genuinely holds nothing, which is the confusion `§14.2` forbids.
    """


@runtime_checkable
class WrapperSource(Protocol):
    """One source, behind the four `§4.7` operations.

    Implementations open exactly one store and speak for exactly one source. Nothing in
    this protocol lets one reach another.
    """

    @property
    def source_id(self) -> str: ...

    def descriptor(self) -> SourceDescriptor:
        """This source's self-description (`§4.7`). Computed, never a pinned copy —
        `§16.3` can only detect drift if this reflects the schema as it is now."""
        ...

    def profile(self) -> SourceProfile:
        """Instance-level evidence for the matcher (`§8.3`, `C§4.5`)."""
        ...

    def query(self, request: QueryRequest) -> QueryResponse:
        """Answer a bounded request in this source's own dialect (`§10.4`).

        Raises :class:`UnknownRelation` for a relation this source does not have, and
        :class:`SourceUnavailable` if the store cannot be reached. It never returns an
        empty response to mean either of those.
        """
        ...

    def candidates(self, request: CandidateRequest) -> CandidateResponse:
        """Bounded identity retrieval (`D-012`, `§12.1`).

        Raises :class:`OperationNotSupported` unless this source holds an identity
        column. The cap is the wrapper's, never the caller's.
        """
        ...

    def health(self) -> HealthResponse:
        """Liveness, the store this wrapper owns, and its clock (`§4.7`, `§16`)."""
        ...
