"""SETU-0069 Ripple Down Rules semantics on a hand-built tree (lecture W8, slides 24-32)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cleanse.rdr import (
    Conclusion,
    Cornerstone,
    Outcome,
    Predicate,
    Rule,
    RuleRefused,
    Tree,
    add_rule,
    check_cornerstones,
    evaluate,
    place,
)

NOW = "2026-10-19T00:00:00Z"


def p(feature: str, op: str, value: object = None, other: str | None = None) -> Predicate:
    return Predicate.model_validate({"feature": feature, "op": op, "value": value, "other": other})


def rule(
    rid: str,
    predicates: tuple[Predicate, ...],
    conclusion: Conclusion,
    *,
    except_id: str | None = None,
    else_id: str | None = None,
    cornerstone: Cornerstone | None = None,
) -> Rule:
    return Rule(
        id=rid,
        field="colour",
        label=rid,
        predicates=predicates,
        conclusion=conclusion,
        except_id=except_id,
        else_id=else_id,
        rationale="synthetic test rule",
        created_at=NOW,
        knowledge_version=1,
        cornerstone=cornerstone,
    )


def value(v: str) -> Conclusion:
    return Conclusion(action="propose_value", value=v)


def case(**features: object) -> dict[str, str | float | None]:
    base: dict[str, str | float | None] = {"field": "colour", "value.raw": "X"}
    base.update({k.replace("_", "."): v for k, v in features.items()})  # type: ignore[misc]
    return base


@pytest.fixture
def tree() -> Tree:
    # R1 default; R2 except R1 (A); R3 except R2 (B); R4 else R3 (C); R5 else R2 (D).
    return Tree(
        field="colour",
        root="colour-R1",
        rules={
            "colour-R1": rule(
                "colour-R1", (), Conclusion(action="unresolved"), except_id="colour-R2"
            ),
            "colour-R2": rule(
                "colour-R2",
                (p("lookup.state", "equals", "A"),),
                value("RED"),
                except_id="colour-R3",
                else_id="colour-R5",
            ),
            "colour-R3": rule(
                "colour-R3",
                (p("witness.state", "equals", "B"),),
                value("BLUE"),
                else_id="colour-R4",
            ),
            "colour-R4": rule("colour-R4", (p("witness.source", "equals", "C"),), value("GREY")),
            "colour-R5": rule("colour-R5", (p("lookup.state", "equals", "D"),), value("WHITE")),
        },
    )


def path(evaluation) -> list[tuple[str, bool, str]]:
    return [(v.rule_id, v.satisfied, v.next) for v in evaluation.visits]


def test_true_tries_except_and_last_satisfied_ancestor_concludes(tree: Tree) -> None:
    result = evaluate(tree, case(lookup_state="A"))
    assert path(result) == [
        ("colour-R1", True, "except"),
        ("colour-R2", True, "except"),
        ("colour-R3", False, "else"),
        ("colour-R4", False, "stop"),
    ]
    # Nothing deeper fired, so R2 (the most recent satisfied rule) wins.
    assert result.rule_id == "colour-R2"
    assert result.outcome.key() == ("proposed", "RED")


def test_exception_and_else_branches(tree: Tree) -> None:
    assert evaluate(tree, case(lookup_state="A", witness_state="B")).rule_id == "colour-R3"
    assert evaluate(tree, case(lookup_state="A", witness_source="C")).rule_id == "colour-R4"
    deep = evaluate(tree, case(lookup_state="D"))
    assert path(deep) == [
        ("colour-R1", True, "except"),
        ("colour-R2", False, "else"),
        ("colour-R5", True, "stop"),
    ]
    assert deep.outcome.key() == ("proposed", "WHITE")


def test_default_rule_is_unresolved_no_change(tree: Tree) -> None:
    result = evaluate(tree, case(lookup_state="Z"))
    assert result.rule_id == "colour-R1"
    assert result.outcome.key() == ("unresolved", None)


def test_trace_records_every_predicate_with_its_actual_value(tree: Tree) -> None:
    visit = evaluate(tree, case(lookup_state="A")).visits[2]
    assert visit.rule_id == "colour-R3" and not visit.satisfied
    [result] = visit.predicates
    assert (result.text, result.actual, result.result) == ("witness.state equals 'B'", None, False)


def test_new_rule_attaches_where_inference_stopped(tree: Tree) -> None:
    # Stopped on a false rule: attach as its else child.
    stopped_false = case(lookup_state="A", witness_source="Q")
    assert place(tree, stopped_false).model_dump() == {"parent_id": "colour-R4", "branch": "else"}
    grown, new, where = add_rule(
        tree,
        stopped_false,
        label="Q means SILVER",
        predicates=(p("witness.source", "equals", "Q"),),
        conclusion=value("SILVER"),
        rationale="synthetic",
        actor="tester",
        created_at=NOW,
        knowledge_version=2,
    )
    assert (where.parent_id, where.branch, new.id) == ("colour-R4", "else", "colour-R6")
    assert grown.rules["colour-R4"].else_id == "colour-R6"
    assert evaluate(grown, stopped_false).outcome.key() == ("proposed", "SILVER")
    # Stopped on a satisfied rule: attach as its except child.
    stopped_true = case(lookup_state="D", witness_state="E")
    assert place(grown, stopped_true).model_dump() == {"parent_id": "colour-R5", "branch": "except"}
    assert tree.rules["colour-R4"].else_id is None  # the published tree is unchanged


def test_refuses_conditions_false_for_the_case_and_no_op_rules(tree: Tree) -> None:
    common = {
        "label": "x",
        "rationale": "synthetic",
        "actor": "tester",
        "created_at": NOW,
        "knowledge_version": 2,
    }
    with pytest.raises(RuleRefused, match="must hold"):
        add_rule(
            tree,
            case(lookup_state="Z"),
            predicates=(p("lookup.state", "equals", "Y"),),
            conclusion=value("RED"),
            **common,
        )
    with pytest.raises(RuleRefused, match="does not change"):
        add_rule(
            tree,
            case(lookup_state="Z"),
            predicates=(p("lookup.state", "equals", "Z"),),
            conclusion=Conclusion(action="unresolved"),
            **common,
        )
    with pytest.raises(RuleRefused, match="at least one"):
        add_rule(tree, case(), predicates=(), conclusion=value("RED"), **common)


def test_cornerstones_detect_a_regressing_rule(tree: Tree) -> None:
    protected = case(lookup_state="Z", witness_value="BLUE")
    stone = Cornerstone(case=protected, expected=Outcome(status="unresolved"))
    tree = tree.model_copy(
        update={
            "rules": {
                **tree.rules,
                "colour-R1": tree.rules["colour-R1"].model_copy(update={"cornerstone": stone}),
            }
        }
    )
    assert all(r.passed for r in check_cornerstones(tree))
    # "Take the witness whenever there is one" also fires on the protected case.
    grown, new, _ = add_rule(
        tree,
        case(lookup_state="Y", witness_value="BLUE"),
        label="broad",
        predicates=(p("witness.value", "is_present"),),
        conclusion=Conclusion(action="propose_witness"),
        rationale="too broad",
        actor="tester",
        created_at=NOW,
        knowledge_version=2,
    )
    results = {r.rule_id: r for r in check_cornerstones(grown, new_rule=new.id)}
    assert not results["colour-R1"].passed
    assert results["colour-R1"].actual.key() == ("proposed", "BLUE")
    assert results[new.id].passed


@pytest.mark.parametrize(
    "bad",
    [
        {"feature": "truth.colour", "op": "equals", "value": "BLUE"},
        {"feature": "expected", "op": "is_present"},
        {"feature": "lookup.state", "op": "eval", "value": "1"},
        {"feature": "lookup.state", "op": "at_least", "value": 1},
        {"feature": "lookup.score", "op": "equals", "value": "0.9"},
        {"feature": "lookup.state", "op": "equals"},
        {"feature": "lookup.state", "op": "is_missing", "value": "x"},
        {"feature": "witness.value", "op": "same_as", "other": "not.a.feature"},
        {"feature": "lookup.state", "op": "equals", "value": "A", "code": "print(1)"},
    ],
)
def test_predicates_come_only_from_the_fixed_menu(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Predicate.model_validate(bad)


def test_predicate_text_is_compared_never_executed() -> None:
    hostile = p("value.raw", "equals", "__import__('os').system('false')")
    assert hostile.holds(case(value_raw="BLUE"))[0] is False
    assert hostile.holds({"value.raw": "__import__('os').system('false')"})[0] is True


def test_operator_semantics_with_missing_values() -> None:
    present = {"lookup.candidate": "BLUE", "witness.value": "BLUE", "lookup.score": 0.8}
    assert p("witness.value", "same_as", other="lookup.candidate").holds(present)[0]
    assert not p("witness.value", "differs_from", other="lookup.candidate").holds(present)[0]
    assert not p("witness.value", "same_as", other="lookup.candidate").holds(
        {"witness.value": "X"}
    )[0]
    assert not p("witness.value", "not_equals", "RED").holds({})[0]
    assert p("lookup.score", "at_least", 0.75).holds(present)[0]
    assert not p("lookup.score", "at_most", 0.75).holds(present)[0]
    assert p("value.tokens", "has_token", "EVAL").holds({"value.tokens": "BLU EVAL"})[0]
    assert not p("value.tokens", "has_token", "EVA").holds({"value.tokens": "BLU EVAL"})[0]
    assert p("lookup.state", "in", "alias|fuzzy").holds({"lookup.state": "fuzzy"})[0]


def test_conclusion_without_a_value_for_this_case_stays_unresolved(tree: Tree) -> None:
    grown = tree.model_copy(
        update={
            "rules": {
                **tree.rules,
                "colour-R5": tree.rules["colour-R5"].model_copy(
                    update={"conclusion": Conclusion(action="propose_witness")}
                ),
            }
        }
    )
    assert evaluate(grown, case(lookup_state="D")).outcome.status == "unresolved"
    same = evaluate(tree, case(lookup_state="D", value_raw="white"))
    assert same.outcome.key() == ("clean", "WHITE")


def test_tree_shape_is_validated(tree: Tree) -> None:
    rules = dict(tree.rules)
    rules["colour-R5"] = rules["colour-R5"].model_copy(update={"else_id": "colour-R2"})
    with pytest.raises(ValidationError, match="tree"):
        Tree(field="colour", root="colour-R1", rules=rules)
    rules = dict(tree.rules)
    rules["colour-R9"] = rule("colour-R9", (), value("RED"))
    with pytest.raises(ValidationError, match="reachable"):
        Tree(field="colour", root="colour-R1", rules=rules)
    rules = dict(tree.rules)
    rules["colour-R1"] = rules["colour-R1"].model_copy(update={"conclusion": value("RED")})
    with pytest.raises(ValidationError, match="default"):
        Tree(field="colour", root="colour-R1", rules=rules)
