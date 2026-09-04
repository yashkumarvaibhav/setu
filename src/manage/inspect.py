"""`bin/setu inspect <plate>` — the `§4.6` table made live (`SETU-0011`).

Ask each of the five sources what it holds for one vehicle, and print the answer in
**that source's own attribute name and its own stored spelling**. Nothing here
normalizes: five rows, five names, five formats. `§11` is where normalization happens
and this command deliberately runs before it, so an examiner can see the raw
heterogeneity the rest of the system exists to reconcile.

Two boundaries this module sits inside, both easy to cross by accident:

* This is the **operator's** tool, not the mediator. `bin/setu` already provisions and
  seeds all five stores, so opening all five here is what it is for. The mediator is
  the component that must hold zero database credentials (`§4.7`), and it reaches
  sources only through their wrapper APIs. Do not import this module from
  `src/mediator/`.
* Each source is still read through **its own** package. No query here joins two
  sources, and no source module learns about another.

The output has THREE states, not two (`§14.2`). A source that answered and holds
nothing is `absent`; a source that could not be reached is `unavailable`. Collapsing
those two is the defect the whole design exists to prevent — it is what turns a
database outage into a citizen's fine — so it is wrong here too, in a diagnostic, on
the first screen anyone sees.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from sources.settings import Settings, load_settings

State = Literal["present", "absent", "unavailable"]

# `§6.4` — every plate in this project comes from the reserved block. `ZZ` is not a
# MoRTH-issued state code, so a real registration cannot appear here. A plate outside
# the block is not refused (the command still asks all five sources, and "not found"
# is a truthful answer), but it is called out: otherwise a typo and a genuinely
# unknown vehicle produce the same five empty rows.
RESERVED = re.compile(r"^ZZ[0-9][A-Z][A-Z]{2}[0-9]{4}$")

# Each source's own name for the shared key, and its own spelling of the value (§4.6).
SOURCE_ORDER: tuple[str, ...] = ("anpr", "insurance", "rto", "theft", "morth")
KEY_ATTRIBUTE: dict[str, str] = {
    "anpr": "plate_text",
    "insurance": "vehicle_regn",
    "rto": "registration_mark",
    "theft": "veh_reg_num",
    "morth": "vehicle_id",
}
SPELLING: dict[str, str] = {
    "anpr": "spaced",
    "insurance": "compact",
    "rto": "hyphenated",
    "theft": "lowercase",
    "morth": "compact",
}
ENGINE: dict[str, str] = {
    "anpr": "sqlite",
    "insurance": "mariadb",
    "rto": "postgresql",
    "theft": "sqlite",
    "morth": "filesystem_json",
}


@dataclass(frozen=True)
class SourceAnswer:
    """What one source said about one vehicle, in its own terms."""

    source: str
    engine: str
    attribute: str
    spelling: str
    state: State
    stored_value: str | None = None
    rows: int = 0
    relations: tuple[tuple[str, int], ...] = ()
    detail: str = ""


@dataclass
class Inspection:
    plate: str
    answers: list[SourceAnswer] = field(default_factory=list)

    @property
    def present_in(self) -> list[str]:
        return [a.source for a in self.answers if a.state == "present"]

    @property
    def unavailable(self) -> list[str]:
        return [a.source for a in self.answers if a.state == "unavailable"]


def _spell(plate: str, source: str) -> str:
    """Render the canonical plate into one source's stored format (`§4.6`).

    Done inline rather than through `sources.generator.Plate`, because the generator
    is a build-time tool and `bin/setu inspect` must work against a store seeded by
    someone else's corpus.
    """
    state, rto, series, number = plate[:2], plate[2:4], plate[4:6], plate[6:10]
    spelling = SPELLING[source]
    if spelling == "spaced":
        return f"{state} {rto} {series} {number}"
    if spelling == "hyphenated":
        return f"{state}-{rto}-{series}-{number}"
    if spelling == "lowercase":
        return plate.lower()
    return plate


def _answer(source: str, **kwargs: Any) -> SourceAnswer:
    return SourceAnswer(
        source=source,
        engine=ENGINE[source],
        attribute=KEY_ATTRIBUTE[source],
        spelling=SPELLING[source],
        **kwargs,
    )


def _resolve(source: str, counts: Sequence[tuple[str, int]], value: str) -> SourceAnswer:
    total = sum(n for _, n in counts)
    return _answer(
        source,
        state="present" if total else "absent",
        stored_value=value if total else None,
        rows=total,
        relations=tuple(counts),
        detail="" if total else "answered; holds no row for this vehicle",
    )


def _ask_anpr(app_root: Path, settings: Settings, plate: str) -> SourceAnswer:
    from sources.anpr.store import connect

    value = _spell(plate, "anpr")
    conn = connect(settings.anpr_file(app_root))
    try:
        n = conn.execute(
            "SELECT COUNT(*) FROM plate_reads WHERE plate_text = ?", (value,)
        ).fetchone()[0]
    finally:
        conn.close()
    return _resolve("anpr", [("plate_reads", int(n))], value)


def _ask_insurance(app_root: Path, settings: Settings, plate: str) -> SourceAnswer:
    from sources.insurance.store import connect

    value = _spell(plate, "insurance")
    conn = connect(settings)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM policy WHERE vehicle_regn = %s", (value,))
            row = cur.fetchone()
            n = int(next(iter(row.values()))) if row else 0
    finally:
        conn.close()
    return _resolve("insurance", [("policy", n)], value)


def _ask_rto(app_root: Path, settings: Settings, plate: str) -> SourceAnswer:
    from sources.rto.store import connect

    value = _spell(plate, "rto")
    counts: list[tuple[str, int]] = []
    conn = connect(settings)
    try:
        with conn.cursor() as cur:
            for relation in ("registration", "fitness", "hypothecation"):
                cur.execute(
                    f"SELECT COUNT(*) AS n FROM {relation} WHERE registration_mark = %s",
                    (value,),
                )
                row = cur.fetchone()
                counts.append((relation, int(row["n"]) if row else 0))
    finally:
        conn.close()
    return _resolve("rto", counts, value)


def _ask_theft(app_root: Path, settings: Settings, plate: str) -> SourceAnswer:
    from sources.theft.store import connect

    value = _spell(plate, "theft")
    conn = connect(settings.theft_file(app_root))
    try:
        counts = [
            (
                relation,
                int(
                    conn.execute(
                        f"SELECT COUNT(*) FROM {relation} WHERE veh_reg_num = ?", (value,)
                    ).fetchone()[0]
                ),
            )
            for relation in ("theft_report", "scrappage")
        ]
    finally:
        conn.close()
    return _resolve("theft", counts, value)


def _ask_morth(app_root: Path, settings: Settings, plate: str) -> SourceAnswer:
    value = _spell(plate, "morth")
    root = settings.morth_dir(app_root)
    if not root.is_dir():
        raise FileNotFoundError(f"morth store directory does not exist: {root}")
    counts: list[tuple[str, int]] = []
    for collection in ("enforcement_case", "challan"):
        directory = root / collection
        if not directory.is_dir():
            raise FileNotFoundError(f"morth collection missing: {directory}")
        n = 0
        for path in sorted(directory.glob("*.json")):
            document = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(document, dict) and document.get("vehicle_id") == value:
                n += 1
        counts.append((collection, n))
    return _resolve("morth", counts, value)


_ASK = {
    "anpr": _ask_anpr,
    "insurance": _ask_insurance,
    "rto": _ask_rto,
    "theft": _ask_theft,
    "morth": _ask_morth,
}


def inspect(app_root: Path, plate: str, settings: Settings | None = None) -> Inspection:
    """Ask all five sources about one vehicle. One source failing never fails the rest."""
    cfg = settings if settings is not None else load_settings(app_root)
    result = Inspection(plate=plate)
    for source in SOURCE_ORDER:
        try:
            result.answers.append(_ASK[source](app_root, cfg, plate))
        except Exception as exc:
            # `unavailable` is not `absent` (§14.2). The store could not be reached, so
            # this source said nothing at all — which is different from saying "no rows",
            # and the difference has to survive all the way to the screen.
            result.answers.append(
                _answer(
                    source,
                    state="unavailable",
                    stored_value=None,
                    rows=0,
                    relations=(),
                    detail=f"{type(exc).__name__}: {exc}".split("\n")[0][:120],
                )
            )
    return result


MARK: dict[State, str] = {
    "present": "[+]",
    "absent": "[ ]",
    "unavailable": "[!]",
}


def format_inspection(result: Inspection) -> str:
    """Five rows, five attribute names, five spellings — deliberately un-normalized."""
    lines = [
        f"vehicle {result.plate}   (canonical form; no source stores it this way "
        "except insurance and morth)",
        "",
    ]
    if not RESERVED.fullmatch(result.plate):
        lines += [
            f"[i] {result.plate} is outside the reserved test block ZZ#A-AA-####. This "
            "project holds",
            "    synthetic data only (§6.4), so no vehicle here can match it. Try "
            "ZZ0AAA0009.",
            "",
        ]
    lines += [
        f"{'SOURCE':<11}{'ENGINE':<17}{'ATTRIBUTE':<19}{'STORED AS':<17}"
        f"{'':<4}{'ROWS':>5}  DETAIL",
    ]
    for a in result.answers:
        shown = a.stored_value if a.stored_value is not None else _spell(result.plate, a.source)
        detail = a.detail
        if a.state == "present" and a.relations:
            detail = ", ".join(f"{name}={n}" for name, n in a.relations if n)
        lines.append(
            f"{a.source:<11}{a.engine:<17}{a.attribute:<19}{shown:<17}"
            f"{MARK[a.state]:<4}{a.rows:>5}  {detail}"
        )
    lines.append("")
    if result.unavailable:
        lines.append(
            f"[!] {len(result.unavailable)} source(s) did not answer: "
            f"{', '.join(result.unavailable)}. "
            "This is NOT the same as holding no record (§14.2)."
        )
    lines.append(
        f"[+] present in {len(result.present_in)} of {len(SOURCE_ORDER)} sources"
        + (f": {', '.join(result.present_in)}" if result.present_in else "")
    )
    absent = [a.source for a in result.answers if a.state == "absent"]
    if absent:
        lines.append(
            f"[ ] answered, holds no record: {', '.join(absent)} — "
            "a gap is coverage, not an error (H10)"
        )
    return "\n".join(lines) + "\n"
