"""Bounded current-data scan. Images witness plates; descriptive context witnesses identity.

A page reads at most eight distinct stored images, without a persistent candidate cache.
Deferred and unsupported repairs remain explicit unresolved anomalies in the full list.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from typing import Any, Literal, cast

from cleanse.dictionary import Dictionaries
from cleanse.features import Linker, usable
from cleanse.menu import Action
from cleanse.preview import Knowledge, preview, source_state
from cleanse.proposals import PlateInput
from cleanse.rdr import Conclusion, Predicate, Rule, Tree, add_rule, evaluate
from cleanse.reasons import REASONS, reason_for
from common.records import NativeRecord, SnapshotReport
from record_match.rank import comparison
from record_match.scoring import Config

PLATE_VERSION = "plate-repair-2"
IMAGE_LIMIT = 8
SOURCES = ("anpr", "rto", "insurance", "theft", "morth")
# Plate attributes of the two registries whose records name a vehicle but hold no identity.
REFERRING = {
    ("theft", "theft_report"): "veh_reg_num",
    ("theft", "scrappage"): "veh_reg_num",
    ("morth", "enforcement_case"): "vehicle_id",
    ("morth", "challan"): "vehicle_id",
}


def native_spelling(source: str, candidate: str) -> str:
    """A correction keeps the owning registry's spelling: theft stores compact lowercase."""
    return candidate.lower() if source == "theft" else candidate


def plate_tree() -> Tree:
    rules = {}
    for n, label, predicates, action, child in (
        (1, "Unresolved plate: no supported repair", (), "unresolved", "plate-R2"),
        (
            2,
            "Image, unique registration and independent context agree",
            (
                Predicate(feature="image.state", op="equals", value="verified"),
                Predicate(feature="witness.state", op="equals", value="linked"),
                Predicate(feature="context.agreement", op="equals", value="supported"),
                Predicate(feature="image.value", op="same_as", other="lookup.candidate"),
            ),
            "propose_candidate",
            None,
        ),
    ):
        rules[f"plate-R{n}"] = Rule(
            id=f"plate-R{n}",
            field="plate",
            label=label,
            predicates=predicates,
            conclusion=Conclusion(action=cast(Action, action)),
            except_id=child,
            rationale=(
                "Never repair a plate from approximate text alone. "
                "Stored-image OCR, unique registration and independent context must agree."
            ),
            created_at="2026-10-19T00:00:00Z",
            knowledge_version=1,
        )
    tree = Tree(field="plate", root="plate-R1", rules=rules)
    tree, _, _ = add_rule(
        tree,
        {"field": "plate", "lookup.plausible": "yes", "witness.state": "no_link"},
        label="Plausible plate identity stays unverified",
        predicates=(
            Predicate(feature="lookup.plausible", op="equals", value="yes"),
            Predicate(feature="witness.state", op="not_equals", value="linked"),
        ),
        conclusion=Conclusion(action="unverified"),
        rationale=REASONS["identity_unverified"],
        actor="coverage-1",
        created_at="2026-10-19T00:00:00Z",
        knowledge_version=2,
    )
    return tree


def scan(
    *,
    reports: dict[str, SnapshotReport | None],
    knowledge: Knowledge,
    dictionaries: Dictionaries,
    config: Config,
    read_image: Callable[[int], dict[str, Any]],
    scope: Literal["all", "read", "registration"] = "all",
    read_id: int | None = None,
    registration_mark: str | None = None,
    image_start: int = 0,
    image_limit: int = IMAGE_LIMIT,
) -> dict[str, Any]:
    result = preview(
        reports=reports,
        knowledge=knowledge,
        dictionaries=dictionaries,
        config=config,
        scope=scope,
        read_id=read_id,
        registration_mark=registration_mark,
        limit=100000,
        include=("proposed", "conflict", "unresolved", "missing", "unverified", "clean"),
    )
    props = [p.model_dump(mode="json") for p in result.proposals]

    def rows(s: str, relation: str) -> list[NativeRecord]:
        report = reports.get(s)
        return (
            [r for r in report.snapshot.records if r.relation == relation]
            if report and report.snapshot
            else []
        )

    regs = rows("rto", "registration")
    reads = rows("anpr", "plate_reads")
    policies = rows("insurance", "policy")
    observations = {r.key["read_id"]: r for r in rows("anpr", "observed_vehicle")}
    rto_report = reports.get("rto")
    linker = Linker(rto_report.snapshot if rto_report else None, config)
    exact = {comparison(str(r.values["registration_mark"])): r for r in regs}
    exact_counts = Counter(comparison(str(r.values["registration_mark"])) for r in regs)
    linked_reads: dict[str, list[NativeRecord]] = {}
    for row in reads:
        _, reg = linker.link((PlateInput(text=str(row.values["plate_text"]), origin="recorded"),))
        if reg:
            linked_reads.setdefault(comparison(str(reg.values["registration_mark"])), []).append(
                row
            )
    cache: dict[int, dict[str, Any]] = {}
    seen = 0
    used = 0

    def image(read: int) -> dict[str, Any]:
        nonlocal seen, used
        if read in cache:
            return cache[read]
        seen += 1
        if seen <= image_start or used >= image_limit:
            info = {
                "state": "deferred",
                "reason": (
                    "Stored image not re-read on this bounded image page; select the "
                    "next image page or one ANPR read."
                ),
            }
        else:
            used += 1
            info = read_image(read)
        cache[read] = info
        return info

    def context(
        obs: NativeRecord | None, reg: NativeRecord | None
    ) -> tuple[bool, list[dict[str, Any]]]:
        evidence: list[dict[str, Any]] = []
        if obs is None or reg is None:
            return False, evidence
        agree = 0
        conflict = False
        for f, a in [("make", "make_seen"), ("model", "model_seen"), ("colour", "colour_seen")]:
            left = usable(dictionaries.lookup(f, str(obs.values[a]) if obs.values.get(a) else None))
            right = usable(
                dictionaries.lookup(f, str(reg.values[f]) if reg.values.get(f) else None)
            )
            # A fuzzy descriptor can corroborate only its independent canonical witness.
            lookup = dictionaries.lookup(f, str(obs.values[a]) if obs.values.get(a) else None)
            if left is None and lookup.state == "fuzzy":
                left = lookup.candidate
            if left and right:
                agree += left == right
                conflict |= left != right
            evidence.append(
                {
                    "source": "anpr",
                    "relation": obs.relation,
                    "key": obs.key,
                    "attribute": a,
                    "raw": obs.values.get(a),
                    "canonical": left,
                    "content_hash": obs.content_hash,
                    "registration_value": reg.values.get(f),
                    "registration_hash": reg.content_hash,
                    "agrees": bool(left and right and left == right),
                }
            )
        return agree >= 1 and not conflict, evidence

    targets = []
    for row in reads:
        if scope == "read" and row.key.get("read_id") != read_id:
            continue
        if scope == "registration":
            continue
        targets.append((row, "plate_text"))
    if scope == "all":
        targets.extend((row, "vehicle_regn") for row in policies)
        for (source, relation), attribute in REFERRING.items():
            targets.extend((row, attribute) for row in rows(source, relation))
    if scope in ("all", "registration"):
        targets.extend(
            (r, "registration_mark")
            for r in regs
            if not re.fullmatch(
                r"[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{4}",
                comparison(str(r.values["registration_mark"])),
            )
            and (
                scope == "all"
                or comparison(str(r.values["registration_mark"]))
                == comparison(registration_mark or "")
            )
        )
    tree = plate_tree()
    for row, attribute in targets:
        raw = str(row.values.get(attribute) or "")
        canonical = comparison(raw)
        if exact_counts[canonical] == 1 and attribute != "registration_mark":
            # Formatting alone is not an anomaly and is never silently rewritten.
            continue
        link, reg = linker.link((PlateInput(text=raw or "?", origin="recorded"),))
        candidate = comparison(str(reg.values["registration_mark"])) if reg else None
        candidates = [row] if row.source_id == "anpr" else linked_reads.get(candidate or "", [])
        im: dict[str, Any] = {
            "state": "unavailable",
            "reason": "No linked ANPR image / unique RTO identity",
        }
        support: list[dict[str, Any]] = []
        ok = False
        for read in candidates:
            ok, support = context(observations.get(read.key["read_id"]), reg)
            if not ok:
                continue
            im = image(int(str(read.key["read_id"])))
            if candidate in im.get("texts", []):
                break
        if attribute == "registration_mark" and reg is not None and ok:
            insurance_values = {
                comparison(str(p.values.get("vehicle_regn") or "")): p for p in policies
            }
            alternatives = {
                t
                for t in im.get("texts", [])
                if t in insurance_values
                and t != canonical
                and t not in exact
                and linker.distance(canonical, t, 1.0) is not None
            }
            if len(alternatives) == 1:
                candidate = alternatives.pop()
                policy = insurance_values[candidate]
                support.append(
                    {
                        "source": "insurance",
                        "relation": "policy",
                        "key": policy.key,
                        "attribute": "vehicle_regn",
                        "raw": policy.values["vehicle_regn"],
                        "content_hash": policy.content_hash,
                        "agrees": True,
                    }
                )
        image_value = candidate if candidate and candidate in im.get("texts", []) else None
        if candidate and len(set(im.get("texts", [])) & set(exact) - {candidate}) > 0:
            image_value = None
        case = {
            "lookup.plausible": "yes"
            if re.fullmatch(r"[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{4}", canonical)
            else "no",
            "image.state": "verified"
            if image_value and im.get("state") == "ok"
            else im.get("state"),
            "image.value": image_value,
            "lookup.candidate": candidate,
            "witness.state": link.state,
            "context.agreement": "supported" if ok else "unresolved",
        }
        evaluation = evaluate(tree, case)
        proposed = evaluation.outcome.status == "proposed" and canonical != candidate
        status = (
            "proposed"
            if proposed
            else ("unverified" if evaluation.outcome.status == "unverified" else "unresolved")
        )
        props.append(
            {
                "source": row.source_id,
                "relation": row.relation,
                "key": row.key,
                "attribute": attribute,
                "field": "plate",
                "content_hash": row.content_hash,
                "raw": raw,
                "status": status,
                "status_label": (
                    "Proposed correction"
                    if proposed
                    else "Identity unverified"
                    if status == "unverified"
                    else "Unresolved anomaly"
                ),
                "suggested": native_spelling(row.source_id, candidate)
                if proposed and candidate
                else None,
                "explanation": evaluation.outcome.explanation,
                "observation_origin": f"{row.source_id} native recorded plate",
                "witness_state": link.explanation,
                "witnesses": [],
                "competing": [],
                "plate_link": link.model_dump(mode="json"),
                "plate_evidence": [],
                "image": im,
                "context": support,
                "registration": reg.model_dump(mode="json") if reg else None,
                "image_scope": (
                    "Stored-image OCR observes plate text; ANPR context and RTO "
                    "identity are separate witnesses."
                ),
                "case": case,
                "path": [v.model_dump(mode="json") for v in evaluation.visits],
                "rule_id": evaluation.rule_id,
                "rule_label": evaluation.rule_label,
                "knowledge_version": knowledge.version,
                "knowledge_digest": knowledge.digest,
                "dictionary_version": dictionaries.version,
                "dictionary_digest": dictionaries.digest,
                "plate_config_version": PLATE_VERSION,
                "plate_config_digest": tree.digest,
                "mapping_rule_id": row.mapping_rule_id,
                "transform_chain": list(row.transform_chain),
            }
        )
    scanned = tuple(s for s in SOURCES if s in reports)
    states = [source_state(s, reports.get(s)).model_dump(mode="json") for s in scanned]
    counts: dict[str, dict[str, int]] = {}
    for p in props:
        counts.setdefault(
            p["field"],
            dict.fromkeys(
                ("clean", "missing", "proposed", "conflict", "unresolved", "unverified"), 0
            ),
        )[p["status"]] += 1
    anomalies = [
        p
        for p in props
        if p["status"] in ("proposed", "conflict", "unresolved", "missing", "unverified")
    ]
    for p in anomalies:
        p["remaining_reason"], p["remaining_explanation"] = reason_for(p)
    reason_counts = dict(Counter(p["remaining_reason"] for p in anomalies))
    missing_count = sum(p["status"] == "missing" for p in anomalies)
    unverified_count = sum(p["status"] == "unverified" for p in anomalies)
    noise_count = len(anomalies) - missing_count - unverified_count
    per_source = {
        s: dict(Counter(p["status"] for p in anomalies if p["source"] == s))
        for s in scanned
    }
    complete = all(s["state"] in ("answered", "empty") for s in states)
    return {
        **result.model_dump(mode="json"),
        "complete": complete,
        "sources": states,
        "counts": counts,
        "proposals": anomalies,
        "listed": len(anomalies),
        "truncated": False,
        "per_source": per_source,
        # Retain 0070's aggregate review-item metric for comparable offline measurements.
        "anomaly_count": len(anomalies),
        "noise_count": noise_count,
        "missing_count": missing_count,
        "unverified_count": unverified_count,
        "remaining_reasons": reason_counts,
        "reason_labels": REASONS,
        "confident_count": sum(p["status"] == "proposed" for p in anomalies),
        "message": (
            f"{noise_count} noise / conflict flags · {missing_count} missing · "
            f"{unverified_count} unverified; all {len(anomalies)} review items remain listed."
        )
        if complete
        else "Results incomplete: source unavailable or row cap exceeded; no clean-dataset claim.",
        "image_page": {
            "start": image_start,
            "used": used,
            "limit": image_limit,
            "deferred": max(0, seen - used),
            "next_start": image_start + image_limit,
        },
        "coverage": (
            "ANPR plate/make/model/colour/body; RTO plate/make/model/colour; "
            "insurance plate; on a full scan also theft and MoRTH plates. "
            "RTO key repair also requires independent insurance agreement. "
            "Plausible but wrong canonical values may escape detection."
        ),
    }
