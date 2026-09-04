"""Bidirectional `Owner.owner_name` mapping (`SETU-0026`, `§9.7`, `C§5.4`, `H4`).

`rto.owner.owner_full_name` is one column. `morth.reported_by` is two. The global
schema takes the coarser granularity because splitting a name is lossy in a way
joining one is not. The read path is therefore identity out of `rto`; the write
path (`§17`) is the reverse — concat's inverse — so filing an enforcement case
does not drop the surname.

This is `C§5.4`'s `π_Author(Books) = π_FirstName+LastName(AuthorInfo)` in both
directions, and it is why `§17` needs a mapping rather than a field copy.
"""

from __future__ import annotations

from dataclasses import dataclass

from mapping.transforms import Concat, Identity, TransformContext, split_name
from mapping.views import OWNER

FORWARD_RULE_ID = "MR-042"
REVERSE_RULE_ID = "MR-049"


@dataclass(frozen=True)
class BidirectionalOwner:
    """One column to two and back."""

    forward_rule_id: str = FORWARD_RULE_ID
    reverse_rule_id: str = REVERSE_RULE_ID

    def forward(self, owner_full_name: str) -> str:
        """`Owner.owner_name ← identity(rto.owner.owner_full_name)`."""
        result = Identity().apply(owner_full_name)
        return str(result)

    def reverse(self, owner_name: str) -> dict[str, str]:
        """`morth.reported_by ← split(Owner.owner_name)` — the `§17` write path."""
        first, last = split_name(owner_name)
        return {
            "reported_by_first_name": first,
            "reported_by_last_name": last,
        }

    def concat_morth(self, first_name: str, last_name: str) -> str:
        """The other direction of `C§5.4`, if a reader ever asked morth for a name."""
        return Concat(" ").apply(first_name, TransformContext(row={}, extras=(last_name,)))


OWNER_MAP = BidirectionalOwner()


def owner_forward_rule_id() -> str:
    """The GAV rule that reads `rto` — exists so a test can see both directions."""
    matching = [rule.rule_id for rule in OWNER.rules if rule.target_attribute == "owner_name"]
    return matching[0]
