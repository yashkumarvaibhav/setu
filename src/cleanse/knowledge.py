"""Versioned RDR knowledge in main-owned state: `var/cleanse/knowledge.json`.

Versions are append-only and each holds its complete trees, so any version can be
inspected or previewed. Drafts are proposed exceptions that have not been published.
Publishing needs a passed cornerstone check against the same base version and the same
candidate tree. Nothing here contacts a source; publishing never changes a record.
"""

from __future__ import annotations

import os
import secrets
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import Field, ValidationError

from cleanse.dictionary import FIELDS, Dictionaries
from cleanse.features import Witness, build_case
from cleanse.menu import Case
from cleanse.preview import Knowledge
from cleanse.rdr import (
    Conclusion,
    CornerstoneResult,
    Placement,
    Predicate,
    Rule,
    RuleRefused,
    Target,
    Tree,
    add_rule,
    check_cornerstones,
    evaluate,
)
from cleanse.seed import SEEDED_AT, acquire_coverage, seed_trees
from common.model import ContractModel
from common.records import content_hash

FORMAT: Final = "setu-cleanse-knowledge-1"
STORE_RELATIVE = Path("var") / "cleanse" / "knowledge.json"
MAX_DRAFTS = 50


class KnowledgeUnreadable(RuntimeError):
    """The state file exists but is not valid knowledge. It is never silently reseeded."""


class PublishRefused(ValueError):
    pass


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Version(ContractModel):
    version: int = Field(ge=1)
    parent: int | None
    created_at: str
    actor: str
    rationale: str
    added_rule: str | None = None
    field: str | None = None
    dictionary_version: str
    dictionary_digest: str
    trees: dict[str, Tree]
    digest: str


class Check(ContractModel):
    checked_at: str
    base_version: int
    tree_digest: str
    passed: bool
    results: tuple[CornerstoneResult, ...]


class Draft(ContractModel):
    id: str = Field(pattern=r"^[0-9a-f]{16}$")
    created_at: str
    actor: str
    base_version: int
    field: str
    rule: Rule
    placement: Placement
    tree: Tree
    target: Target
    before: str
    after: str
    check: Check | None = None


class State(ContractModel):
    format: Literal["setu-cleanse-knowledge-1"] = FORMAT
    versions: tuple[Version, ...]
    drafts: dict[str, Draft] = Field(default_factory=dict)


def version_digest(trees: dict[str, Tree], dictionary_digest: str) -> str:
    return content_hash(
        {
            "trees": {f: t.model_dump(mode="json") for f, t in trees.items()},
            "dict": dictionary_digest,
        }
    )


def check_current_cornerstones(trees: dict[str, Tree], dictionaries: Dictionaries) -> None:
    """Rebuild derived target features without editing immutable historical cases.

    Legacy cases predate coverage features. Traversing only their frozen feature dicts
    would miss a regression caused by a newly recognized spelling or phrase.
    """
    for field, tree in trees.items():
        for rule in tree.rules.values():
            stone = rule.cornerstone
            if stone is None:
                continue
            raw, context = stone.case.get("value.raw"), stone.case.get("context.make")
            lookup = dictionaries.lookup(
                field,
                None if raw is None else str(raw),
                context_make=None if context is None else str(context),
            )
            derived = build_case(
                field_name=field,
                source=str(stone.case.get("source") or "anpr"),
                relation=str(stone.case.get("relation") or "observed_vehicle"),
                lookup=lookup,
                context_make=None if context is None else str(context),
                witness=Witness(state="no_link"),
            )
            current = {
                **stone.case,
                **{k: v for k, v in derived.items() if k.startswith(("value.", "lookup."))},
            }
            if evaluate(tree, current).outcome.key() != stone.expected.key():
                raise RuleRefused(
                    f"Dictionary upgrade regresses cornerstone {rule.id} on current lookup features"
                )


class KnowledgeStore:
    """Single-process store; a lock serialises read-modify-write within the mediator."""

    def __init__(self, root: Path, dictionaries: Dictionaries) -> None:
        self.path = root / STORE_RELATIVE
        self.dictionaries = dictionaries
        self.lock = threading.Lock()

    # -- persistence -------------------------------------------------------------
    def _read(self) -> State:
        if not self.path.exists():
            trees = seed_trees(self.dictionaries)
            state = State(
                versions=(
                    Version(
                        version=1,
                        parent=None,
                        created_at=SEEDED_AT,
                        actor="seed",
                        rationale="Shipped seed rules, acquired against their own cornerstones.",
                        dictionary_version=self.dictionaries.version,
                        dictionary_digest=self.dictionaries.digest,
                        trees=trees,
                        digest=version_digest(trees, self.dictionaries.digest),
                    ),
                )
            )
            self._write(state)
            return state
        try:
            state = State.model_validate_json(self.path.read_bytes())
        except (ValidationError, ValueError, OSError) as exc:
            raise KnowledgeUnreadable(
                f"{STORE_RELATIVE} is unreadable; restore it from backup. It is not reseeded."
            ) from exc

        base = state.versions[-1]
        if base.dictionary_digest == self.dictionaries.digest:
            return state
        if base.dictionary_version not in ("cleanse-dict-1", "cleanse-dict-2", "cleanse-dict-3"):
            raise KnowledgeUnreadable(
                "Dictionary differs from published knowledge; explicit supported upgrade required. "
                "Existing state preserved."
            )
        try:
            trees = {
                f: acquire_coverage(t, self.dictionaries, version=base.version + 1)
                for f, t in base.trees.items()
            }
            check_current_cornerstones(trees, self.dictionaries)
        except RuleRefused as exc:
            raise KnowledgeUnreadable(
                f"Coverage upgrade refused: {exc}; existing rules/drafts preserved."
            ) from exc
        version = Version(
            version=base.version + 1,
            parent=base.version,
            created_at=now(),
            actor="coverage-1",
            rationale=(
                "Append conservative coverage rules and dictionary v4; "
                "preserve operator history/drafts."
            ),
            dictionary_version=self.dictionaries.version,
            dictionary_digest=self.dictionaries.digest,
            trees=trees,
            digest=version_digest(trees, self.dictionaries.digest),
        )
        state = state.model_copy(update={"versions": (*state.versions, version)})
        self._write(state)
        return state

    def _write(self, state: State) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(state.model_dump_json(indent=1) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)

    def state(self) -> State:
        with self.lock:
            return self._read()

    @staticmethod
    def as_knowledge(version: Version) -> Knowledge:
        return Knowledge(version=version.version, digest=version.digest, trees=version.trees)

    def current(self) -> Version:
        return self.state().versions[-1]

    # -- acquisition -------------------------------------------------------------
    def add_draft(
        self,
        *,
        case: Case,
        target: Target,
        label: str,
        predicates: tuple[Predicate, ...],
        conclusion: Conclusion,
        rationale: str,
        actor: str,
    ) -> Draft:
        field = case.get("field")
        if field not in FIELDS:
            raise RuleRefused("the case names no target field")
        assert isinstance(field, str)
        if (
            conclusion.action == "propose_value"
            and conclusion.value not in self.dictionaries.canonical(field)
        ):
            raise RuleRefused(f"propose_value must name a dictionary {field} value")
        with self.lock:
            state = self._read()
            if len(state.drafts) >= MAX_DRAFTS:
                raise RuleRefused("too many open drafts: publish or discard one first")
            base = state.versions[-1]
            tree = base.trees[field]
            before = evaluate(tree, case).outcome
            grown, rule, where = add_rule(
                tree,
                case,
                label=label,
                predicates=predicates,
                conclusion=conclusion,
                rationale=rationale,
                actor=actor,
                created_at=now(),
                knowledge_version=base.version + 1,
                target=target,
            )
            after = evaluate(grown, case).outcome
            draft = Draft(
                id=secrets.token_hex(8),
                created_at=now(),
                actor=actor,
                base_version=base.version,
                field=field,
                rule=grown.rules[rule.id],
                placement=where,
                tree=grown,
                target=target,
                before=f"{before.status} {before.value or ''}".strip(),
                after=f"{after.status} {after.value or ''}".strip(),
            )
            self._write(state.model_copy(update={"drafts": {**state.drafts, draft.id: draft}}))
            return draft

    def draft(self, draft_id: str) -> Draft:
        found = self.state().drafts.get(draft_id)
        if found is None:
            raise KeyError(draft_id)
        return found

    def check(self, draft_id: str) -> Draft:
        with self.lock:
            state = self._read()
            draft = state.drafts.get(draft_id)
            if draft is None:
                raise KeyError(draft_id)
            results = check_cornerstones(draft.tree, new_rule=draft.rule.id)
            checked = draft.model_copy(
                update={
                    "check": Check(
                        checked_at=now(),
                        base_version=state.versions[-1].version,
                        tree_digest=draft.tree.digest,
                        passed=all(r.passed for r in results)
                        and draft.base_version == state.versions[-1].version,
                        results=results,
                    )
                }
            )
            self._write(state.model_copy(update={"drafts": {**state.drafts, draft_id: checked}}))
            return checked

    def publish(self, draft_id: str, actor: str) -> Version:
        with self.lock:
            state = self._read()
            draft = state.drafts.get(draft_id)
            if draft is None:
                raise KeyError(draft_id)
            base = state.versions[-1]
            if draft.base_version != base.version:
                raise PublishRefused(
                    f"Knowledge changed to version {base.version} after this draft was "
                    f"added on version {draft.base_version}; add the exception again"
                )
            if draft.check is None:
                raise PublishRefused("Check cornerstone cases before publishing")
            if (
                not draft.check.passed
                or draft.check.base_version != base.version
                or draft.check.tree_digest != draft.tree.digest
            ):
                raise PublishRefused("Publishing refused: the cornerstone check did not pass")
            # Re-check at publish time; the stored check is evidence, not authority.
            if not all(r.passed for r in check_cornerstones(draft.tree, new_rule=draft.rule.id)):
                raise PublishRefused("Publishing refused: a cornerstone case regresses")
            trees = {**base.trees, draft.field: draft.tree}
            version = Version(
                version=base.version + 1,
                parent=base.version,
                created_at=now(),
                actor=actor,
                rationale=draft.rule.rationale,
                added_rule=draft.rule.id,
                field=draft.field,
                dictionary_version=self.dictionaries.version,
                dictionary_digest=self.dictionaries.digest,
                trees=trees,
                digest=version_digest(trees, self.dictionaries.digest),
            )
            drafts = {k: v for k, v in state.drafts.items() if k != draft_id}
            self._write(State(versions=(*state.versions, version), drafts=drafts))
            return version

    def discard(self, draft_id: str) -> None:
        with self.lock:
            state = self._read()
            if draft_id not in state.drafts:
                raise KeyError(draft_id)
            drafts = {k: v for k, v in state.drafts.items() if k != draft_id}
            self._write(state.model_copy(update={"drafts": drafts}))
