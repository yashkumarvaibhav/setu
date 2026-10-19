"""Single-classification Ripple Down Rules, one tree per target field (lecture W8, 24-32).

Each rule has a predicate (a conjunction of menu conditions), a conclusion, an except
link followed when the predicate is true and an else link followed when it is false.
Inference walks from the root: a true rule's conclusion is remembered before its except
subtree is tried; a false rule hands over to its else subtree. When no deeper rule
fires, the most recently satisfied rule concludes. The root is the default rule
"unresolved / no change" and is always satisfied. Every visit is traced.

A new rule is attached where inference stopped for its cornerstone case: as the except
child of the last satisfied rule when the walk ended there, otherwise as the else child of
the last rule tried. It is checked against every earlier cornerstone and refused if any
of their outcomes change.
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import Field, field_validator, model_validator

from cleanse.dictionary import FIELDS, normalize
from cleanse.menu import (
    FEATURE_OPERATORS,
    FEATURES,
    NUMBER_OPERATORS,
    NUMERIC_FEATURES,
    TEXT_OPERATORS,
    UNARY_OPERATORS,
    Action,
    Case,
    Operator,
    Status,
    Value,
)
from common.model import ContractModel
from common.records import content_hash

MAX_PREDICATES = 4


class Predicate(ContractModel):
    feature: str
    op: Operator
    value: str | float | None = None
    other: str | None = None

    @model_validator(mode="after")
    def _menu(self) -> Predicate:
        if self.feature not in FEATURES:
            raise ValueError(f"unknown feature {self.feature!r}: choose from the fixed menu")
        if self.op in FEATURE_OPERATORS:
            if self.other not in FEATURES or self.other == self.feature or self.value is not None:
                raise ValueError(f"{self.op} compares with another menu feature")
        elif self.other is not None:
            raise ValueError(f"{self.op} takes no second feature")
        if self.op in UNARY_OPERATORS and self.value is not None:
            raise ValueError(f"{self.op} takes no value")
        if self.op in TEXT_OPERATORS and (
            not isinstance(self.value, str) or not self.value or len(self.value) > 128
        ):
            raise ValueError(f"{self.op} needs text of 1-128 characters")
        if self.op in NUMBER_OPERATORS:
            if (
                self.feature not in NUMERIC_FEATURES
                or isinstance(self.value, str | bool)
                or self.value is None
                or not math.isfinite(self.value)
            ):
                raise ValueError(f"{self.op} needs a numeric feature and a finite number")
        elif self.feature in NUMERIC_FEATURES and self.op not in UNARY_OPERATORS:
            raise ValueError(f"{self.feature} is numeric: use at_least, at_most or presence")
        return self

    def describe(self) -> str:
        if self.op in UNARY_OPERATORS:
            return f"{self.feature} {self.op}"
        if self.op in FEATURE_OPERATORS:
            return f"{self.feature} {self.op} {self.other}"
        return f"{self.feature} {self.op} {self.value!r}"

    def holds(self, case: Case) -> tuple[bool, Value, Value]:
        actual = case.get(self.feature)
        other = case.get(self.other) if self.other else None
        op, value = self.op, self.value
        if op == "is_missing":
            return actual is None, actual, None
        if op == "is_present":
            return actual is not None, actual, None
        if actual is None:
            return False, actual, other
        if op in FEATURE_OPERATORS:
            if other is None:
                return False, actual, other
            return (actual == other) == (op == "same_as"), actual, other
        if op in NUMBER_OPERATORS:
            if isinstance(actual, str) or not isinstance(value, int | float):
                return False, actual, None
            return (actual >= value if op == "at_least" else actual <= value), actual, None
        text, wanted = str(actual), str(value)
        result = {
            "equals": text == wanted,
            "not_equals": text != wanted,
            "in": text in wanted.split("|"),
            "starts_with": text.startswith(wanted),
            "has_token": wanted in text.split(),
        }[op]
        return result, actual, None


class Conclusion(ContractModel):
    action: Action
    value: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def _value(self) -> Conclusion:
        if (self.action == "propose_value") != (self.value is not None):
            raise ValueError("only propose_value names a value")
        return self


class Outcome(ContractModel):
    status: Status
    value: str | None = None
    explanation: str = ""

    def key(self) -> tuple[str, str | None]:
        return self.status, self.value


class Target(ContractModel):
    source: str
    relation: str
    key: dict[str, str | int]
    attribute: str
    content_hash: str | None = None


class Cornerstone(ContractModel):
    """The case that justified a rule, frozen as features, with the outcome it fixed."""

    case: dict[str, str | float | None]
    expected: Outcome
    target: Target | None = None
    note: str = ""


class Rule(ContractModel):
    id: str = Field(pattern=r"^(make|model|colour|body|plate)-R[0-9]+$")
    field: str
    label: str = Field(min_length=1, max_length=120)
    predicates: tuple[Predicate, ...] = Field(default=(), max_length=MAX_PREDICATES)
    conclusion: Conclusion
    except_id: str | None = None
    else_id: str | None = None
    rationale: str = Field(min_length=1, max_length=1000)
    actor: str = Field(default="seed", min_length=1, max_length=128)
    created_at: str
    knowledge_version: int = Field(ge=1)
    cornerstone: Cornerstone | None = None

    def satisfied(self, case: Case) -> tuple[bool, tuple[PredicateResult, ...]]:
        results = []
        for predicate in self.predicates:
            ok, actual, other = predicate.holds(case)
            # Trusted internal trace: fields come from validated rules and the case.
            results.append(
                PredicateResult.model_construct(
                    predicate=predicate,
                    text=predicate.describe(),
                    actual=actual,
                    other_actual=other,
                    result=ok,
                )
            )
        return all(r.result for r in results), tuple(results)


class PredicateResult(ContractModel):
    predicate: Predicate
    text: str
    actual: str | float | None
    other_actual: str | float | None
    result: bool


class Visit(ContractModel):
    rule_id: str
    label: str
    predicates: tuple[PredicateResult, ...]
    satisfied: bool
    conclusion: Conclusion
    next: Literal["except", "else", "stop"]


class Evaluation(ContractModel):
    field: str
    outcome: Outcome
    rule_id: str
    rule_label: str
    visits: tuple[Visit, ...]

    @property
    def last(self) -> Visit:
        return self.visits[-1]


class Tree(ContractModel):
    field: str
    root: str
    rules: dict[str, Rule]

    @field_validator("field")
    @classmethod
    def _field(cls, value: str) -> str:
        if value not in (*FIELDS, "plate"):
            raise ValueError(f"unknown field {value!r}")
        return value

    @model_validator(mode="after")
    def _shape(self) -> Tree:
        root = self.rules.get(self.root)
        if root is None or root.predicates or root.conclusion.action != "unresolved":
            raise ValueError("the root must be the predicate-free default 'unresolved' rule")
        seen: set[str] = set()
        stack = [self.root]
        while stack:
            rule_id = stack.pop()
            if rule_id in seen:
                raise ValueError("rule links must form a tree")
            seen.add(rule_id)
            rule = self.rules.get(rule_id)
            if rule is None or rule.id != rule_id or rule.field != self.field:
                raise ValueError(f"rule {rule_id!r} is missing or belongs to another field")
            stack.extend(r for r in (rule.except_id, rule.else_id) if r is not None)
        if seen != set(self.rules):
            raise ValueError("every rule must be reachable from the root")
        return self

    @property
    def digest(self) -> str:
        return content_hash(self.model_dump(mode="json"))

    def next_id(self) -> str:
        return f"{self.field}-R{max(int(r.split('-R')[1]) for r in self.rules) + 1}"


def resolve(conclusion: Conclusion, case: Case, label: str) -> Outcome:
    action = conclusion.action
    fixed: dict[str, Status] = {
        "unverified": "unverified",
        "keep": "clean",
        "missing": "missing",
        "unresolved": "unresolved",
        "conflict": "conflict",
    }
    if action in fixed:
        return Outcome(status=fixed[action], explanation=label)
    value = {
        "propose_candidate": case.get("lookup.candidate"),
        "propose_witness": case.get("witness.value"),
        "propose_value": conclusion.value,
    }[action]
    if not isinstance(value, str):
        return Outcome(
            status="unresolved",
            explanation=f"{label}: the conclusion has no value for this case",
        )
    raw = case.get("value.raw")
    if normalize(raw if isinstance(raw, str) else None) == normalize(value):
        return Outcome(status="clean", value=value, explanation=f"{label}: already {value}")
    return Outcome(status="proposed", value=value, explanation=label)


def evaluate(tree: Tree, case: Case) -> Evaluation:
    rule = tree.rules[tree.root]
    last = rule
    visits: list[Visit] = []
    current: Rule | None = rule
    while current is not None:
        ok, results = current.satisfied(case)
        follow = current.except_id if ok else current.else_id
        visits.append(
            Visit.model_construct(
                rule_id=current.id,
                label=current.label,
                predicates=results,
                satisfied=ok,
                conclusion=current.conclusion,
                next=("except" if ok else "else") if follow is not None else "stop",
            )
        )
        if ok:
            last = current
        current = tree.rules[follow] if follow is not None else None
    return Evaluation.model_construct(
        field=tree.field,
        outcome=resolve(last.conclusion, case, last.label),
        rule_id=last.id,
        rule_label=last.label,
        visits=tuple(visits),
    )


class Placement(ContractModel):
    parent_id: str
    branch: Literal["except", "else"]


class RuleRefused(ValueError):
    pass


def place(tree: Tree, case: Case) -> Placement:
    """Where inference stopped: the new rule extends exactly that path."""
    last = evaluate(tree, case).last
    return Placement(parent_id=last.rule_id, branch="except" if last.satisfied else "else")


def add_rule(
    tree: Tree,
    case: Case,
    *,
    label: str,
    predicates: tuple[Predicate, ...],
    conclusion: Conclusion,
    rationale: str,
    actor: str,
    created_at: str,
    knowledge_version: int,
    target: Target | None = None,
) -> tuple[Tree, Rule, Placement]:
    if case.get("field") != tree.field:
        raise RuleRefused(f"the cornerstone case is not a {tree.field} case")
    if not predicates:
        raise RuleRefused("an exception needs at least one condition")
    probe = Rule(
        id=tree.next_id(),
        field=tree.field,
        label=label,
        predicates=predicates,
        conclusion=conclusion,
        rationale=rationale,
        actor=actor,
        created_at=created_at,
        knowledge_version=knowledge_version,
    )
    ok, results = probe.satisfied(case)
    if not ok:
        failed = "; ".join(r.text for r in results if not r.result)
        raise RuleRefused(f"the conditions must hold for the cornerstone case: {failed}")
    before = evaluate(tree, case).outcome
    after = resolve(conclusion, case, label)
    if after.key() == before.key():
        raise RuleRefused("the exception does not change this case's outcome")
    where = place(tree, case)
    rule = probe.model_copy(
        update={"cornerstone": Cornerstone(case=dict(case), expected=after, target=target)}
    )
    parent = tree.rules[where.parent_id]
    link = {"except_id" if where.branch == "except" else "else_id": rule.id}
    rules = {**tree.rules, parent.id: parent.model_copy(update=link), rule.id: rule}
    grown = Tree(field=tree.field, root=tree.root, rules=rules)
    assert evaluate(grown, case).rule_id == rule.id
    return grown, rule, where


class CornerstoneResult(ContractModel):
    rule_id: str
    label: str
    expected: Outcome
    actual: Outcome
    concluded_by: str
    passed: bool


def check_cornerstones(tree: Tree, *, new_rule: str | None = None) -> tuple[CornerstoneResult, ...]:
    """Every stored cornerstone must still reach its recorded outcome."""
    results = []
    for rule in sorted(tree.rules.values(), key=lambda r: int(r.id.split("-R")[1])):
        if rule.cornerstone is None:
            continue
        evaluation = evaluate(tree, rule.cornerstone.case)
        expected = rule.cornerstone.expected
        results.append(
            CornerstoneResult(
                rule_id=rule.id,
                label=rule.label,
                expected=expected,
                actual=evaluation.outcome,
                concluded_by=evaluation.rule_id,
                passed=evaluation.outcome.key() == expected.key()
                and (rule.id != new_rule or evaluation.rule_id == new_rule),
            )
        )
    return tuple(results)
