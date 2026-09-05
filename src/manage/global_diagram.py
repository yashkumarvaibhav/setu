"""Mediated-schema diagram (`SETU-0046`, `§7`).

Generated from `match.global_schema.MEDIATED_SCHEMA`, so a new global attribute
fails the report test rather than leaving a hand-drawn figure stale. These are
GAV views, not stored relations: the diagram draws **no** foreign-key edges.
`vrn` is annotated on each view the way each source diagram annotates its own
shared key — a line between `Vehicle` and `InsuranceCover` would imply a stored
constraint that does not exist.
"""

from __future__ import annotations

from pathlib import Path

from common.vocabulary import AttributeType
from match.global_schema import MEDIATED_SCHEMA

FIGURES_RELATIVE = Path("docs") / "figures"
GLOBAL_DIAGRAM = FIGURES_RELATIVE / "global-schema.md"

_MERMAID_TYPE = {
    AttributeType.STRING: "string",
    AttributeType.INTEGER: "int",
    AttributeType.DECIMAL: "decimal",
    AttributeType.FLOAT: "float",
    AttributeType.BOOLEAN: "bool",
    AttributeType.DATE: "date",
    AttributeType.TIMESTAMP: "timestamp",
}


def render_global() -> str:
    """One mermaid `erDiagram` of the seven `§7` views. No relationship lines."""
    lines = [
        "# Global (mediated) schema — seven GAV views (`§7`)",
        "",
        "This is **not** a combined ER of the five sources. Those five diagrams live",
        "in `docs/diagrams/` and deliberately share no edges (`§6.3`). What follows is",
        "the *target* the matcher scores against and the GAV compiler emits: seven",
        "views, none materialized except as `§18` allows, and **no verdict column** —",
        "a verdict is a computation over these views (`§14`), never a stored field.",
        "",
        "`vrn` is the canonical registration number. It exists in no source in that",
        "exact role; `§11` produces it. `InsuranceCover` is one row per policy, not",
        "per vehicle, so overlapping cover stays visible (`§13`).",
        "",
        "```mermaid",
        "erDiagram",
    ]
    for relation in MEDIATED_SCHEMA.relations:
        lines.append(f"    {relation.name} {{")
        for attribute in relation.attributes:
            type_name = _MERMAID_TYPE[attribute.declared_type]
            suffix = " PK" if attribute.is_key else ""
            lines.append(f"        {type_name} {attribute.name}{suffix}")
        lines.append("    }")
    lines += ["```", ""]
    return "\n".join(lines)


def write_global(app_root: Path) -> Path:
    path = app_root / GLOBAL_DIAGRAM
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_global(), encoding="utf-8")
    return path
