"""`POST /case` — the one write in the federation (`§17.3`, `SETU-0017`).

`morth` is the only source Setu writes to, so this is the only operation in the contract
that changes anything. It is deliberately not part of the shared wrapper framework: four
of the five wrappers must never serve it, and a route they carry but refuse is a route
someone eventually implements.

Three properties are load-bearing, and all three exist because the alternative produces a
real fine against a real citizen.

**Idempotency** is on `(vehicle_id, category, sighting_window)` (`§17.3`). A vehicle
passing six cameras in one window is one offence and must produce one case. Without the
key in the request there is nothing to be idempotent *on*, so it is a required field
rather than something the wrapper infers.

**The name is mapped, not copied.** The global schema carries one owner name; `morth`
stores `reported_by` as `first_name` + `last_name` (`H4`). The request carries the single
name and the wrapper performs the `§9.7` split, so the granularity conflict is resolved in
one declared place rather than by whichever caller happened to write the document.

**The evidence envelope travels with the case.** `§17.3` — the Ministry receives the
reasoning, not just the accusation. A filed case with no envelope is an accusation whose
basis nobody can reconstruct, which is precisely what `§15` exists to prevent.
"""

from __future__ import annotations

import re
from typing import Literal, Self

from pydantic import Field, model_validator

from common.model import ContractModel, Identifier

CATEGORY_VALUES = ("UNINSURED", "STOLEN", "SCRAPPED_ON_ROAD", "DOCUMENT_SUSPICION")
SEVERITY_VALUES = ("LOW", "MEDIUM", "HIGH")

type EnforcementCategory = Literal[
    "UNINSURED", "STOLEN", "SCRAPPED_ON_ROAD", "DOCUMENT_SUSPICION"
]
type EnforcementSeverity = Literal["LOW", "MEDIUM", "HIGH"]

# `YYYY-MM-DD/YYYY-MM-DD` — the window a sighting fell in, as the mediator computed it.
SIGHTING_WINDOW = re.compile(r"^\d{4}-\d{2}-\d{2}/\d{4}-\d{2}-\d{2}$")


class FileCaseRequest(ContractModel):
    """Ask `morth` to record an enforcement case.

    The `vehicle_id` arrives in **canonical** form (`canon_vrn`, `D-005`) and the wrapper
    renders it into its own spelling, the same way `§10.2` inverts a read predicate. A
    caller that pre-rendered it would be holding source-format knowledge the mediator is
    not supposed to have (`§4.7`).
    """

    vehicle_id: str = Field(min_length=4, max_length=32)
    category: EnforcementCategory
    severity: EnforcementSeverity
    sighting_window: str
    """The window this case is idempotent within (`§17.3`), as `YYYY-MM-DD/YYYY-MM-DD`."""

    reported_by: str = Field(min_length=1, max_length=200)
    """One name, in the global schema's granularity. The wrapper splits it (`H4`, `§9.7`)."""

    evidence_bundle: dict[str, object] = Field(default_factory=dict)
    """The `§15` envelope. Empty is allowed by the type and refused by the wrapper: a
    case filed with no reasoning is an accusation nobody can check."""

    @model_validator(mode="after")
    def _the_window_is_a_window(self) -> Self:
        if not SIGHTING_WINDOW.fullmatch(self.sighting_window):
            raise ValueError(
                f"sighting_window {self.sighting_window!r} is not YYYY-MM-DD/YYYY-MM-DD — "
                f"§17.3 is idempotent on it, so an unparseable one silently files a second "
                f"case for the same offence"
            )
        start, end = self.sighting_window.split("/")
        if start > end:
            raise ValueError(f"sighting_window {self.sighting_window!r} ends before it starts")
        return self


class FileCaseResponse(ContractModel):
    """What the wrapper recorded, or what it found already recorded."""

    case_ref: Identifier
    """`MORTH/YYYY/NNNNNN`, allocated by the source."""

    created: bool
    """`False` when an identical case already existed (`§17.3`).

    Reported rather than hidden: "we filed one" and "one was already on file" are
    different facts, and `§17`'s straight-through pipeline should be able to say which
    happened without inspecting the store.
    """

    vehicle_id: str
    """As stored — this source's own spelling (`§4.6`), so the caller can see what landed."""

    category: EnforcementCategory
    severity: EnforcementSeverity
