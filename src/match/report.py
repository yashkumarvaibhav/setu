"""`python -m src.match.report` — weights, precision, recall, ablation (`SETU-0024`).

The owner-check entry point. Reads the published weights from `config/matcher.toml`,
scores the five sources against the mediated schema, and prints:

* the weights and thresholds;
* precision and recall against the 60-pair gold set;
* the per-signal ablation table;
* the five-way shared-key group;
* the `H13` rejections, including the source-to-source pair
  `theft.recovery_status ↔ insurance.pol_status`.

JSON of the same numbers is written to `var/match/metrics.json`.
"""

from __future__ import annotations

import sys
from pathlib import Path

# `python -m src.match.report` puts `app/` on sys.path, not `src/`.
_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from common.profile import ProfileScalar  # noqa: E402
from match.config import default_config  # noqa: E402
from match.gate import SOURCE_FALSE_FRIENDS  # noqa: E402
from match.global_schema import MEDIATED_SCHEMA  # noqa: E402
from match.gold import FALSE_FRIENDS  # noqa: E402
from match.offline import FIVE_DESCRIPTORS, offline_profiles  # noqa: E402
from match.wsim import (  # noqa: E402
    GoldMetrics,
    MatchResult,
    metrics_against_gold,
    run_matcher,
)

APP_ROOT = Path(__file__).resolve().parents[2]
METRICS_RELATIVE = Path("var") / "match" / "metrics.json"

SHARED_KEY = (
    ("anpr", "plate_reads", "plate_text"),
    ("insurance", "policy", "vehicle_regn"),
    ("rto", "registration", "registration_mark"),
    ("theft", "theft_report", "veh_reg_num"),
    ("morth", "enforcement_case", "vehicle_id"),
)


def _interim_canon_vrn(value: ProfileScalar) -> str:
    """Temporary. `SETU-0031` owns `canon_vrn` (`D-005`, `D-032`)."""
    return "".join(ch for ch in str(value) if ch.isalnum()).upper()


def format_report(result: MatchResult, metrics: GoldMetrics) -> str:
    config = result.config
    lines = [
        "Wsim combiner  (§8.2, C§4.8, D-006)",
        f"  weights     w_L={config.w_L:.2f}  w_S={config.w_S:.2f}  w_I={config.w_I:.2f}",
        (
            f"  thresholds  propose ≥ {config.propose:.2f}   "
            f"reject < {config.reject:.2f}   review band in between"
        ),
        "",
        f"precision  {metrics.precision:.3f}",
        f"recall     {metrics.recall:.3f}",
        "",
        "ablation",
        f"  {'signal':<22}{'precision':>10}{'recall':>10}",
        (
            f"  {'Lsim':<22}{metrics.ablation.linguistic.precision:10.3f}"
            f"{metrics.ablation.linguistic.recall:10.3f}"
        ),
        (
            f"  {'Lsim + Ssim':<22}{metrics.ablation.plus_structural.precision:10.3f}"
            f"{metrics.ablation.plus_structural.recall:10.3f}"
        ),
        (
            f"  {'Lsim + Ssim + Isim':<22}{metrics.ablation.hybrid.precision:10.3f}"
            f"{metrics.ablation.hybrid.recall:10.3f}"
        ),
        "",
    ]

    vrn = result.group("Vehicle", "vrn")
    lines.append("group  Vehicle.vrn")
    if vrn is None:
        lines.append("  (unmapped)")
    else:
        width = max(len(member.describe().split(" → ")[0]) for member in vrn.members)
        for member in vrn.members:
            source = (
                f"{member.source_id}.{member.source_relation}.{member.source_attribute}"
            )
            flag = member.verdict.value
            extra = ""
            if (member.source_id, member.source_relation, member.source_attribute) in SHARED_KEY:
                extra = "  [shared key]"
            lines.append(
                f"  ← {source:<{width}}  Wsim {member.wsim:.3f}  {flag}{extra}"
            )
    lines.append("")
    lines.append("rejected  (H13 false friends)")
    for left, right in SOURCE_FALSE_FRIENDS:
        lines.append(
            f"  {left[0]}.{left[2]} ↔ {right[0]}.{right[2]}"
        )
        lines.append(
            "    H13 false-friend rule: three columns called status, none equivalent"
        )
    for pair in FALSE_FRIENDS:
        scored = result.score_for(pair.key)
        reason = ""
        if scored is not None and scored.demotions:
            reason = scored.demotions[0]
        elif scored is not None:
            reason = f"verdict {scored.verdict.value}"
        lines.append(f"  {pair.describe()}")
        if reason:
            lines.append(f"    {reason}")
    lines.append("")
    if result.unmapped:
        lines.append(f"unmapped global attributes  ({len(result.unmapped)})")
        for relation, attribute in result.unmapped:
            lines.append(f"  {relation}.{attribute}")
    return "\n".join(lines) + "\n"


def main() -> int:
    config = default_config(APP_ROOT)
    result = run_matcher(
        FIVE_DESCRIPTORS,
        MEDIATED_SCHEMA,
        profiles=offline_profiles(),
        config=config,
        normalize=_interim_canon_vrn,
    )
    metrics = metrics_against_gold(result)
    sys.stdout.write(format_report(result, metrics))
    out = APP_ROOT / METRICS_RELATIVE
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(metrics.to_json(), encoding="utf-8")
    sys.stdout.write(f"\nJSON written to {out}\n")
    return 0 if result.group("Vehicle", "vrn") is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
