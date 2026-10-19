"""Knowledge version 1: built by acquiring each seed rule through `add_rule`.

Nothing here is wired by hand. Each rule is added for its own synthetic cornerstone case,
so its position is where inference stopped for that case, and every earlier cornerstone
is re-checked as it is added. The cases are fixed synthetic feature sets, not benchmark
labels; they are what a reviewer would have looked at when writing the rule.
"""

from __future__ import annotations

from dataclasses import dataclass

from cleanse.dictionary import FIELDS, Dictionaries
from cleanse.features import Witness, build_case
from cleanse.menu import Case
from cleanse.rdr import (
    Conclusion,
    Cornerstone,
    Predicate,
    Rule,
    RuleRefused,
    Tree,
    add_rule,
    check_cornerstones,
    evaluate,
)

SEEDED_AT = "2026-10-19T00:00:00Z"
UNKNOWN = {
    "colour": "UNKNOWN_COLOUR",
    "make": "UNKNOWN_MAKE",
    "model": "UNREADABLE",
    "body": "UNKNOWN_BODY",
}
WITNESS_EXAMPLE = {"colour": "BLUE", "make": "TESTMAKE", "model": "TEST MODEL"}
OTHER_EXAMPLE = {"colour": "RED", "make": "OTHERMAKE", "model": "OTHER MODEL"}
ALIAS_EXAMPLE = {"colour": ("BLU", "BLUE"), "model": ("TST MODEL", "TEST MODEL")}
FUZZY_EXAMPLE = {"colour": "BLUEE", "make": "TESTMAK", "model": "TEST MODL"}


def P(feature: str, op: str, value: object = None, other: str | None = None) -> Predicate:
    return Predicate.model_validate({"feature": feature, "op": op, "value": value, "other": other})


def witness(field: str, value: str | None, *, make: str | None = None) -> Witness:
    if field == "body":
        return Witness(state="not_held", source="rto", explanation="RTO holds no body attribute")
    if value is None:
        return Witness(state="no_link", source="rto", explanation="No linked witness record")
    return Witness(
        state="linked",
        value=value,
        raw=value,
        source="rto",
        link="exact",
        link_distance=0.0,
        link_origin="recorded",
        make=make,
        explanation=f"RTO {field} reads {value}",
    )


def case(
    dictionaries: Dictionaries,
    field: str,
    raw: str | None,
    seen: str | None,
    *,
    make: str | None = None,
) -> Case:
    return build_case(
        field_name=field,
        source="anpr",
        relation="observed_vehicle",
        lookup=dictionaries.lookup(field, raw, context_make=make),
        context_make=make,
        witness=witness(field, seen, make=make),
    )


@dataclass(frozen=True)
class Seed:
    label: str
    predicates: tuple[Predicate, ...]
    conclusion: Conclusion
    rationale: str
    case: Case


WITNESS_DIFFERS = (
    P("witness.state", "equals", "linked"),
    P("witness.value", "differs_from", other="lookup.candidate"),
)


def seeds(d: Dictionaries, field: str) -> list[Seed]:
    out = [
        Seed(
            "Missing value stays unknown",
            (P("lookup.state", "equals", "missing"),),
            Conclusion(action="missing"),
            "Missing context remains unknown; a witness never fills it.",
            case(d, field, None, WITNESS_EXAMPLE.get(field)),
        ),
        Seed(
            "Dictionary value is clean",
            (P("lookup.state", "equals", "canonical"),),
            Conclusion(action="keep"),
            "Case, spacing and separators differ only in form; keep the recorded value.",
            case(d, field, d.canonical(field)[0], None),
        ),
    ]
    if field != "body":
        out.append(
            Seed(
                "Dictionary value contradicts the witness",
                WITNESS_DIFFERS,
                Conclusion(action="conflict"),
                "Two clean values disagree; neither source is assumed infallible.",
                case(d, field, OTHER_EXAMPLE[field], WITNESS_EXAMPLE[field]),
            )
        )
    if field in ALIAS_EXAMPLE:
        alias, target = ALIAS_EXAMPLE[field]
        out += [
            Seed(
                "Dictionary alias names one value",
                (P("lookup.state", "equals", "alias"),),
                Conclusion(action="propose_candidate"),
                f"{alias} is a published alias of {target}.",
                case(d, field, alias, None),
            ),
            Seed(
                "Alias contradicts the witness",
                WITNESS_DIFFERS,
                Conclusion(action="conflict"),
                "An alias that names a different value from the witness is not corrected.",
                case(d, field, alias, OTHER_EXAMPLE[field]),
            ),
        ]
    if field != "body":
        out.append(
            Seed(
                "Near spelling corroborated by the witness",
                (
                    P("lookup.state", "equals", "fuzzy"),
                    P("witness.value", "same_as", other="lookup.candidate"),
                ),
                Conclusion(action="propose_candidate"),
                "A fuzzy dictionary match alone is not enough; the independent witness must "
                "name the same value.",
                case(d, field, FUZZY_EXAMPLE[field], WITNESS_EXAMPLE[field]),
            )
        )
    if field == "model":
        out += [
            Seed(
                "GT abbreviates GRAND TOURER",
                (P("lookup.matched", "equals", "GT"), P("context.make", "is_present")),
                Conclusion(action="propose_value", value="GRAND TOURER"),
                "On the TESTMAKE_A cornerstone GT is its GRAND TOURER.",
                case(d, field, "GT", "GRAND TOURER", make="TESTMAKE_A"),
            ),
            Seed(
                "GT on TESTMAKE_B means GRAN TOURISMO",
                (P("context.make", "equals", "TESTMAKE_B"),),
                Conclusion(action="propose_value", value="GRAN TOURISMO"),
                "Nested exception: the same abbreviation expands differently for TESTMAKE_B.",
                case(d, field, "GT", "GRAN TOURISMO", make="TESTMAKE_B"),
            ),
            Seed(
                "GT for another make has no known expansion",
                (P("context.make", "not_equals", "TESTMAKE_A"),),
                Conclusion(action="unresolved"),
                "Do not invent GRAND TOURER for a make whose GT meaning is unknown.",
                case(d, field, "GT", None, make="TESTMAKE"),
            ),
        ]
    return out


def seed_tree(dictionaries: Dictionaries, field: str) -> Tree:
    root_case = case(dictionaries, field, UNKNOWN[field], WITNESS_EXAMPLE.get(field))
    root = Rule(
        id=f"{field}-R1",
        field=field,
        label="Default: unresolved, no change",
        conclusion=Conclusion(action="unresolved"),
        rationale="Without a rule that explains the value, nothing is changed or invented.",
        created_at=SEEDED_AT,
        knowledge_version=1,
    )
    tree = Tree(field=field, root=root.id, rules={root.id: root})
    stone = Cornerstone(case=root_case, expected=evaluate(tree, root_case).outcome)
    tree = Tree(
        field=field, root=root.id, rules={root.id: root.model_copy(update={"cornerstone": stone})}
    )
    for item in seeds(dictionaries, field):
        tree, rule, _ = add_rule(
            tree,
            item.case,
            label=item.label,
            predicates=item.predicates,
            conclusion=item.conclusion,
            rationale=item.rationale,
            actor="seed",
            created_at=SEEDED_AT,
            knowledge_version=1,
        )
        failed = [r for r in check_cornerstones(tree, new_rule=rule.id) if not r.passed]
        if failed:
            raise RuleRefused(f"seed rule {rule.id} regresses {failed[0].rule_id}")
    return tree


def seed_trees(dictionaries: Dictionaries) -> dict[str, Tree]:
    return {
        field: acquire_coverage(seed_tree(dictionaries, field), dictionaries) for field in FIELDS
    }


def coverage_seeds(d: Dictionaries, field: str) -> list[Seed]:
    """Coverage-1 exceptions: acquire them against existing knowledge, never rewire it."""
    out = []
    if field == "make":
        out += [
            Seed(
                "Published make alias",
                (P("lookup.state", "equals", "alias"),),
                Conclusion(action="propose_candidate"),
                "An explicit make alias names one canonical make.",
                case(d, field, "MSIL", None),
            ),
            Seed(
                "Make alias contradicts independent witness",
                WITNESS_DIFFERS,
                Conclusion(action="conflict"),
                "Independent dissent blocks an alias repair.",
                case(d, field, "MSIL", "HYUNDAI"),
            ),
        ]
    if field != "body":
        spelling = {"colour": "BULE", "model": "TSET MODEL", "make": "Hundai"}[field]
        out += [
            Seed(
                "Unique bounded spelling in published vocabulary",
                (P("lookup.state", "equals", "fuzzy"), P("lookup.safe_typo", "equals", "yes")),
                Conclusion(action="propose_candidate"),
                (
                    "Unique one-edit or adjacent-transposition spelling, at least four characters, "
                    "with a clear score margin. No free fuzzy guessing."
                ),
                case(d, field, spelling, None),
            ),
            Seed(
                "Bounded spelling contradicts independent witness",
                WITNESS_DIFFERS,
                Conclusion(action="conflict"),
                "A dictionary spelling proposal never overrides independent dissent.",
                case(d, field, spelling, OTHER_EXAMPLE[field]),
            ),
        ]
    if field == "model":
        for raw, seen in (
            ("CRETA", None),
            ("Hyundai Creta", None),
            ("Swfit", None),
            ("Swfit", "SWIFT"),
        ):
            out.append(
                Seed(
                    "Known make and model families disagree",
                    (P("lookup.family", "equals", "mismatch"),),
                    Conclusion(action="conflict"),
                    (
                        "Known real make/model disagreement needs review; "
                        "never replace the make or infer an identity."
                    ),
                    case(d, field, raw, seen, make="TOYOTA"),
                )
            )
    out.append(
        Seed(
            "Unknown alphabetic value is unverified, not proven noise",
            (P("lookup.plausible", "equals", "yes"),),
            Conclusion(action="unverified"),
            (
                "Dictionary absence cannot prove an anomaly. "
                "Preserve and list unknown plausible values separately."
            ),
            case(d, field, "Uncatalogued Prototype", None),
        )
    )
    if field != "body":
        samples = {
            "colour": ("BLUE", "BLU", "BULE"),
            "make": ("HYUNDAI", "MSIL", "Hundai"),
            "model": ("CRETA", "Hyundai Creta", "Swfit"),
        }[field]
        for raw in samples:
            dissent = case(d, field, raw, None)
            dissent["witness.state"] = "conflict"
            out.append(
                Seed(
                    "Independent witnesses disagree: retain all alternatives",
                    (P("witness.state", "equals", "conflict"),),
                    Conclusion(action="conflict"),
                    (
                        "Several linked witnesses name different values. "
                        "A dictionary cannot resolve their disagreement."
                    ),
                    dissent,
                )
            )
    return out


def acquire_coverage(tree: Tree, dictionaries: Dictionaries, *, version: int = 1) -> Tree:
    for item in coverage_seeds(dictionaries, tree.field):
        before = evaluate(tree, item.case).outcome
        # An operator exception may already cover it. Preserve that exact outcome.
        from cleanse.rdr import resolve

        wanted = resolve(item.conclusion, item.case, item.label)
        if before.key() == wanted.key():
            continue
        tree, rule, _ = add_rule(
            tree,
            item.case,
            label=item.label,
            predicates=item.predicates,
            conclusion=item.conclusion,
            rationale=item.rationale,
            actor="coverage-1",
            created_at=SEEDED_AT,
            knowledge_version=version,
        )
        failed = [r for r in check_cornerstones(tree, new_rule=rule.id) if not r.passed]
        if failed:
            raise RuleRefused(f"Coverage upgrade regresses cornerstone {failed[0].rule_id}")
    return tree
