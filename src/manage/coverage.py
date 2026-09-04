"""`bin/setu coverage` and `bin/setu heterogeneity` (`SETU-0011`, `§5`, `§6.2`, `H10`).

Two reports an examiner can run against the live stores.

`coverage` answers "which vehicles does each source hold, and where are the gaps".
The gaps are the design (`H10`, `§6.2`): a vehicle missing from `insurance` is what
`UNINSURED` is made of, and one missing from `rto` is what `§12` and `§16` exist for.
So the report presents them as coverage with the cohort that produced them, never as
a reconciliation error.

`heterogeneity` walks `H1`..`H13` of `§5` and, for each row, shows the conflict as it
is actually stored right now, in a named fixture vehicle. `§5` calls itself an
acceptance checklist; this is the checklist executed rather than asserted.

One honesty note about `coverage`. To count set membership it has to compare plates
across sources, so it folds each source's spelling back to the canonical form. That
folding is the REPORT's, not the sources'. `bin/setu inspect` deliberately does not do
it, and `§11` is where the product does it with provenance. A future agent must not
read this module as permission to normalize anywhere else.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from manage.inspect import ENGINE, KEY_ATTRIBUTE, SOURCE_ORDER, _spell
from mediator.normalize import canon_vrn
from sources.settings import Settings, load_settings

# Cohorts that exist to be missing from exactly one source (`§6.2`).
DELIBERATE_GAPS: tuple[tuple[str, str, str], ...] = (
    ("never_insured", "insurance", "no policy was ever written — this is UNINSURED"),
    ("sighted_not_in_rto", "rto", "seen on the road but never registered — §12, §16"),
    ("insured_no_anpr", "anpr", "a vehicle can be known without being seen"),
)


@dataclass(frozen=True)
class SourceCoverage:
    source: str
    engine: str
    vehicles: frozenset[str]
    relations: tuple[tuple[str, int], ...]
    unavailable: str = ""


def _canonical(value: str) -> str:
    """Fold one source's spelling to the canonical form, for counting only.

    Uses the production `canon_vrn` (`D-005`) so coverage cannot disagree with
    `§11` about what counts as the same plate. The fold still happens in this
    report, not in the sources.
    """
    return canon_vrn(value)


def _anpr(app_root: Path, settings: Settings) -> SourceCoverage:
    from sources.anpr.store import connect

    conn = connect(settings.anpr_file(app_root))
    try:
        plates = {_canonical(str(r[0])) for r in conn.execute("SELECT plate_text FROM plate_reads")}
        n = int(conn.execute("SELECT COUNT(*) FROM plate_reads").fetchone()[0])
    finally:
        conn.close()
    return SourceCoverage("anpr", ENGINE["anpr"], frozenset(plates), (("plate_reads", n),))


def _insurance(app_root: Path, settings: Settings) -> SourceCoverage:
    from sources.insurance.store import connect

    conn = connect(settings)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT vehicle_regn FROM policy")
            plates = {_canonical(str(row["vehicle_regn"])) for row in cur.fetchall()}
            cur.execute("SELECT COUNT(*) AS n FROM policy")
            row = cur.fetchone()
            n = int(row["n"]) if row else 0
    finally:
        conn.close()
    return SourceCoverage("insurance", ENGINE["insurance"], frozenset(plates), (("policy", n),))


def _rto(app_root: Path, settings: Settings) -> SourceCoverage:
    from sources.rto.store import connect

    conn = connect(settings)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT registration_mark FROM registration")
            plates = {_canonical(str(row["registration_mark"])) for row in cur.fetchall()}
            counts = []
            for relation in ("registration", "owner", "fitness", "hypothecation"):
                cur.execute(f"SELECT COUNT(*) AS n FROM {relation}")
                row = cur.fetchone()
                counts.append((relation, int(row["n"]) if row else 0))
    finally:
        conn.close()
    return SourceCoverage("rto", ENGINE["rto"], frozenset(plates), tuple(counts))


def _theft(app_root: Path, settings: Settings) -> SourceCoverage:
    from sources.theft.store import connect

    conn = connect(settings.theft_file(app_root))
    try:
        plates: set[str] = set()
        counts = []
        for relation in ("theft_report", "scrappage"):
            rows = conn.execute(f"SELECT veh_reg_num FROM {relation}").fetchall()
            plates.update(_canonical(str(r[0])) for r in rows)
            counts.append((relation, len(rows)))
    finally:
        conn.close()
    return SourceCoverage("theft", ENGINE["theft"], frozenset(plates), tuple(counts))


def _morth(app_root: Path, settings: Settings) -> SourceCoverage:
    root = settings.morth_dir(app_root)
    if not root.is_dir():
        raise FileNotFoundError(f"morth store directory does not exist: {root}")
    plates: set[str] = set()
    counts = []
    for collection in ("enforcement_case", "challan"):
        directory = root / collection
        if not directory.is_dir():
            raise FileNotFoundError(f"morth collection missing: {directory}")
        n = 0
        for path in sorted(directory.glob("*.json")):
            document = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(document, dict):
                plates.add(_canonical(str(document.get("vehicle_id", ""))))
                n += 1
        counts.append((collection, n))
    return SourceCoverage("morth", ENGINE["morth"], frozenset(plates), tuple(counts))


_READ = {
    "anpr": _anpr,
    "insurance": _insurance,
    "rto": _rto,
    "theft": _theft,
    "morth": _morth,
}


def collect(app_root: Path, settings: Settings | None = None) -> list[SourceCoverage]:
    """One pass per source. An unreachable source is reported, never guessed at."""
    cfg = settings if settings is not None else load_settings(app_root)
    out: list[SourceCoverage] = []
    for source in SOURCE_ORDER:
        try:
            out.append(_READ[source](app_root, cfg))
        except Exception as exc:
            # Same rule as `inspect` (`§14.2`): silence is not emptiness. An
            # unreachable source contributes NO vehicles and says so, rather than
            # contributing an empty set that would read as "holds nothing".
            out.append(
                SourceCoverage(
                    source,
                    ENGINE[source],
                    frozenset(),
                    (),
                    unavailable=f"{type(exc).__name__}: {exc}".split("\n")[0][:100],
                )
            )
    return out


def _fixtures(app_root: Path) -> dict[str, Any]:
    path = app_root / "var" / "corpus" / "fixtures.json"
    if not path.is_file():
        raise FileNotFoundError(f"no fixture manifest at {path} — run: bin/setu seed")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def format_coverage(reports: Iterable[SourceCoverage], fixtures: dict[str, Any]) -> str:
    reports = list(reports)
    live = [r for r in reports if not r.unavailable]
    lines = [
        "COVERAGE — which sources hold which vehicles",
        "A vehicle missing from a source is signal, not an error (H10, §6.2).",
        "",
        f"{'SOURCE':<11}{'ENGINE':<17}{'VEHICLES':>9}   RELATION ROWS",
    ]
    for r in reports:
        if r.unavailable:
            lines.append(
                f"{r.source:<11}{r.engine:<17}{'—':>9}   "
                f"[!] did not answer: {r.unavailable}"
            )
            continue
        rows = ", ".join(f"{name}={n}" for name, n in r.relations)
        lines.append(f"{r.source:<11}{r.engine:<17}{len(r.vehicles):>9}   {rows}")

    if len(live) == len(SOURCE_ORDER):
        universe: set[str] = set()
        for r in live:
            universe |= r.vehicles
        histogram: dict[int, int] = {}
        for plate in universe:
            n = sum(1 for r in live if plate in r.vehicles)
            histogram[n] = histogram.get(n, 0) + 1
        lines += ["", "HOW MANY SOURCES HOLD EACH VEHICLE", ""]
        widest = max(histogram.values()) if histogram else 1
        for n in sorted(histogram, reverse=True):
            # Scaled to the largest bucket, not clipped: clipping drew 284, 152 and 61
            # as the same bar, which is a chart that lies about its own data.
            bar = "#" * max(1, round(40 * histogram[n] / widest))
            lines.append(f"  {n} of 5 sources   {histogram[n]:>5}  {bar}")
        lines.append(f"  {'distinct vehicles':<17}{len(universe):>5}")
    else:
        lines += [
            "",
            "Overlap not computed: a source did not answer, and an absent source is not",
            "an empty one (§14.2). Fix the store and re-run rather than reading a partial",
            "matrix as coverage.",
        ]

    cohorts = fixtures.get("cohorts", {})
    lines += ["", "DELIBERATE GAPS (§6.2 cohorts that exist to be missing)", ""]
    by_source = {r.source: r for r in reports}
    for cohort, source, why in DELIBERATE_GAPS:
        members = cohorts.get(cohort) or []
        members = [m for m in members if isinstance(m, str)]
        report = by_source[source]
        if report.unavailable:
            lines.append(f"  {cohort:<20} absent from {source:<10} [!] {source} did not answer")
            continue
        if not report.vehicles:
            # "Nothing leaked" from a source holding nothing is not evidence of a gap,
            # the same way an unreachable source is not an empty one (§14.2). Say so
            # rather than printing an ok that only means the store is unseeded.
            lines.append(
                f"  ?? {cohort:<20} {len(members):>4} vehicles — cannot confirm: "
                f"{source} holds no vehicles at all (run: bin/setu seed)"
            )
            continue
        leaked = [m for m in members if m in report.vehicles]
        mark = "ok " if not leaked else "!! "
        lines.append(
            f"  {mark}{cohort:<20} {len(members):>4} vehicles absent from {source:<10} {why}"
        )
        if leaked:
            lines.append(f"       {len(leaked)} LEAKED into {source}: {', '.join(leaked[:3])}")
        elif members:
            lines.append(f"       e.g. {members[0]}")
    return "\n".join(lines) + "\n"


def format_heterogeneity(app_root: Path, settings: Settings | None = None) -> str:
    """`§5` executed: every row H1..H13 pointed at a named fixture in a live source."""
    from manage.inspect import inspect

    cfg = settings if settings is not None else load_settings(app_root)
    fixtures = _fixtures(app_root)
    rows = fixtures.get("heterogeneity", {})
    lines = [
        "HETEROGENEITY — §5 rows H1..H13, each shown in a live source",
        "§5 calls itself an acceptance checklist. This runs it.",
        "",
    ]
    for i in range(1, 14):
        key = f"H{i}"
        entry = rows.get(key)
        if entry is None:
            lines.append(f"{key:<5} [!] no fixture declared in the corpus manifest")
            continue
        plate = entry.get("canon") if isinstance(entry, dict) else None
        note = entry.get("note", "") if isinstance(entry, dict) else ""
        if plate is None and isinstance(entry, dict):
            named = [v for v in entry.values() if isinstance(v, str) and v.startswith("ZZ")]
            plate = named[0] if named else None
        if not note and isinstance(entry, dict):
            # H2, H4 and H12 carry their evidence as nested values rather than prose.
            # Rendering only the string fields left those rows blank, which is the one
            # thing a §5 checklist must never be.
            note = "  ".join(
                f"{k}={v if isinstance(v, str) else json.dumps(v, separators=(',', ':'))}"
                for k, v in sorted(entry.items())
                if k != "canon"
            )
        if plate is None:
            lines.append(f"{key:<5} [!] fixture entry has no vehicle")
            continue
        result = inspect(app_root, plate, settings=cfg)
        held = [a.source for a in result.answers if a.state == "present"]
        silent = result.unavailable
        mark = "[+]" if held and not silent else ("[!]" if silent else "[ ]")
        lines.append(f"{key:<5} {mark} {plate}  {note}")
        lines.append(
            f"      held by {len(held)}/5: {', '.join(held) if held else 'none'}"
            + (f"   [!] silent: {', '.join(silent)}" if silent else "")
        )
        if key == "H2":
            spellings = ", ".join(
                f"{s}={_spell(plate, s)}" for s in SOURCE_ORDER if s in held
            )
            lines.append(f"      spellings: {spellings}")
        if key == "H1":
            lines.append(
                "      names: " + ", ".join(f"{s}.{KEY_ATTRIBUTE[s]}" for s in SOURCE_ORDER)
            )
    return "\n".join(lines) + "\n"


def coverage_report(app_root: Path, settings: Settings | None = None) -> str:
    return format_coverage(collect(app_root, settings), _fixtures(app_root))
