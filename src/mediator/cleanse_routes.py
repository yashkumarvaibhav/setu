"""SETU-0069 cleansing API: preview and rule acquisition. Source records are only read.

Snapshots come from wrapper HTTP exactly as `/match` does. Knowledge lives in
`var/cleanse/knowledge.json` on main. No route here sends a write to any registry.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import Field, ValidationError, model_validator

from cleanse.dictionary import FIELDS, Dictionaries, load_dictionaries
from cleanse.knowledge import KnowledgeStore, KnowledgeUnreadable, PublishRefused, Version
from cleanse.menu import (
    ACTIONS,
    FEATURE_OPERATORS,
    FEATURES,
    NUMBER_OPERATORS,
    NUMERIC_FEATURES,
    OPERATORS,
    STATUS_LABELS,
    UNARY_OPERATORS,
    Status,
)
from cleanse.preview import DEFAULT_INCLUDE, Knowledge, TargetNotFound, preview
from cleanse.proposals import PlateInput, Preview, Proposal
from cleanse.rdr import Conclusion, Predicate, RuleRefused, Target, place
from common.model import ContractModel
from common.records import QueryInput, SnapshotReport
from mediator.catalog import SourceCatalog
from mediator.record_search import fetch_snapshot
from record_match.rank import load_config

DICTIONARY_RELATIVE = Path("config") / "cleanse" / "dictionaries.json"
DRAFT_ID = r"^[0-9a-f]{16}$"


class TargetRef(ContractModel):
    source: Literal["anpr", "rto"]
    field: Literal["make", "model", "colour", "body"]
    read_id: int | None = Field(default=None, gt=0, lt=2**63)
    registration_mark: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def _shape(self) -> TargetRef:
        if self.source == "anpr" and (self.read_id is None or self.registration_mark):
            raise ValueError("an ANPR target names one read_id")
        if self.source == "rto" and (not self.registration_mark or self.read_id is not None):
            raise ValueError("an RTO target names one registration_mark")
        if self.source == "rto" and self.field == "body":
            raise ValueError("RTO holds no body attribute")
        return self


class PreviewRequest(ContractModel):
    scope: Literal["all", "read", "registration"] = "all"
    read_id: int | None = Field(default=None, gt=0, lt=2**63)
    registration_mark: str | None = Field(default=None, max_length=128)
    inputs: tuple[QueryInput, ...] = Field(default=(), max_length=32)
    include: tuple[Status, ...] = DEFAULT_INCLUDE
    limit: int = Field(default=200, ge=1, le=1000)
    draft_id: str | None = Field(default=None, pattern=DRAFT_ID)


class CaseRequest(ContractModel):
    target: TargetRef
    inputs: tuple[QueryInput, ...] = Field(default=(), max_length=32)


class DraftRequest(CaseRequest):
    label: str = Field(min_length=1, max_length=120)
    predicates: tuple[Predicate, ...] = Field(min_length=1, max_length=4)
    conclusion: Conclusion
    rationale: str = Field(min_length=3, max_length=1000)
    actor: str = Field(default="operator", min_length=1, max_length=128)


class PublishRequest(ContractModel):
    actor: str = Field(default="operator", min_length=1, max_length=128)


def plate_inputs(inputs: tuple[QueryInput, ...]) -> tuple[PlateInput, ...]:
    return tuple(
        PlateInput(
            text=item.text,
            origin=item.origin,
            hypothesis_id=item.hypothesis_id,
            region_id=item.region_id,
            hypothesis=item.hypothesis,
            image_origin=item.image_origin,
            actor=item.actor,
            at=item.at,
            reason=item.reason,
        )
        for item in inputs
    )


def summary(version: Version) -> dict[str, Any]:
    return {
        "version": version.version,
        "parent": version.parent,
        "created_at": version.created_at,
        "actor": version.actor,
        "rationale": version.rationale,
        "added_rule": version.added_rule,
        "field": version.field,
        "digest": version.digest,
        "dictionary_version": version.dictionary_version,
        "rules": {f: len(t.rules) for f, t in version.trees.items()},
    }


def install(app: FastAPI, root: Path, guard: Callable[[Request], None]) -> None:
    held: dict[str, Any] = {}
    init_lock = threading.Lock()

    def store() -> KnowledgeStore:
        with init_lock:
            if "store" not in held:
                try:
                    dictionaries = load_dictionaries(root / DICTIONARY_RELATIVE)
                except (OSError, ValueError) as exc:
                    raise HTTPException(
                        503, "Cleansing dictionaries unavailable on main; check config/cleanse"
                    ) from exc
                held["store"] = KnowledgeStore(root, dictionaries)
            found: KnowledgeStore = held["store"]
            return found

    def guarded(request: Request) -> KnowledgeStore:
        guard(request)
        return store()

    def snapshots() -> dict[str, SnapshotReport | None]:
        catalog = SourceCatalog.from_app(root)
        with ThreadPoolExecutor(max_workers=2) as pool:
            anpr, rto = pool.map(lambda s: fetch_snapshot(catalog, s), ("anpr", "rto"))
        return {"anpr": anpr, "rto": rto}

    def knowledge_for(held_store: KnowledgeStore, draft_id: str | None) -> Knowledge:
        try:
            current = held_store.current()
            knowledge = held_store.as_knowledge(current)
            if draft_id is None:
                return knowledge
            draft = held_store.draft(draft_id)
        except KnowledgeUnreadable as exc:
            raise HTTPException(503, str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(404, "Draft not found; it may have been published") from exc
        if draft.base_version != current.version:
            raise HTTPException(409, "Draft is based on an older knowledge version")
        return Knowledge(
            version=current.version,
            digest=f"draft:{draft.id}:{draft.tree.digest}",
            trees={**knowledge.trees, draft.field: draft.tree},
        )

    def run(held_store: KnowledgeStore, body: PreviewRequest) -> Preview:
        knowledge = knowledge_for(held_store, body.draft_id)
        try:
            return preview(
                reports=snapshots(),
                knowledge=knowledge,
                dictionaries=held_store.dictionaries,
                config=load_config(root),
                scope=body.scope,
                read_id=body.read_id,
                registration_mark=body.registration_mark,
                inputs=plate_inputs(body.inputs),
                include=body.include,
                limit=body.limit,
                draft_id=body.draft_id,
            )
        except TargetNotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    def target_case(held_store: KnowledgeStore, body: CaseRequest) -> tuple[Proposal, Preview]:
        ref = body.target
        result = run(
            held_store,
            PreviewRequest(
                scope="read" if ref.source == "anpr" else "registration",
                read_id=ref.read_id,
                registration_mark=ref.registration_mark,
                inputs=body.inputs if ref.source == "anpr" else (),
                include=tuple(STATUS_LABELS),
            ),
        )
        for proposal in result.proposals:
            if proposal.field == ref.field and proposal.source == ref.source:
                return proposal, result
        raise HTTPException(404, "No such field on the target record")

    def menu(dictionaries: Dictionaries) -> dict[str, Any]:
        return {
            "features": FEATURES,
            "numeric_features": sorted(NUMERIC_FEATURES),
            "operators": OPERATORS,
            "unary_operators": sorted(UNARY_OPERATORS),
            "feature_operators": sorted(FEATURE_OPERATORS),
            "number_operators": sorted(NUMBER_OPERATORS),
            "actions": ACTIONS,
            "statuses": STATUS_LABELS,
            "dictionary": {f: list(dictionaries.canonical(f)) for f in FIELDS},
            "dictionary_version": dictionaries.version,
            "dictionary_digest": dictionaries.digest,
        }

    @app.post("/cleanse/preview")
    def cleanse_preview(body: PreviewRequest, request: Request) -> Preview:
        return run(guarded(request), body)

    @app.get("/cleanse/knowledge")
    def cleanse_knowledge(request: Request) -> dict[str, Any]:
        held_store = guarded(request)
        try:
            state = held_store.state()
        except KnowledgeUnreadable as exc:
            raise HTTPException(503, str(exc)) from exc
        current = state.versions[-1]
        return {
            "current": current.model_dump(mode="json"),
            "versions": [summary(v) for v in reversed(state.versions)],
            "drafts": [d.model_dump(mode="json") for d in state.drafts.values()],
            "menu": menu(held_store.dictionaries),
            "store": "var/cleanse/knowledge.json",
        }

    @app.post("/cleanse/case")
    def cleanse_case(body: CaseRequest, request: Request) -> dict[str, Any]:
        held_store = guarded(request)
        proposal, result = target_case(held_store, body)
        tree = held_store.as_knowledge(held_store.current()).trees[proposal.field]
        return {
            "proposal": proposal.model_dump(mode="json"),
            "placement": place(tree, proposal.case).model_dump(mode="json"),
            "sources": [s.model_dump(mode="json") for s in result.sources],
            "knowledge_version": result.knowledge_version,
            "menu": menu(held_store.dictionaries),
        }

    @app.post("/cleanse/drafts")
    def cleanse_draft(raw: dict[str, Any], request: Request) -> dict[str, Any]:
        held_store = guarded(request)
        try:
            body = DraftRequest.model_validate(raw)
        except ValidationError as exc:
            # A readable refusal for the operator; the fixed menu is the only vocabulary.
            reasons = "; ".join(
                str(e["msg"]).removeprefix("Value error, ") for e in exc.errors()[:3]
            )
            raise HTTPException(422, f"Not a menu rule: {reasons}") from None
        proposal, _ = target_case(held_store, body)
        try:
            draft = held_store.add_draft(
                case=proposal.case,
                target=Target(
                    source=proposal.source,
                    relation=proposal.relation,
                    key=proposal.key,
                    attribute=proposal.attribute,
                    content_hash=proposal.content_hash,
                ),
                label=body.label,
                predicates=body.predicates,
                conclusion=body.conclusion,
                rationale=body.rationale,
                actor=body.actor,
            )
        except RuleRefused as exc:
            raise HTTPException(422, str(exc)) from exc
        except KnowledgeUnreadable as exc:
            raise HTTPException(503, str(exc)) from exc
        return draft.model_dump(mode="json")

    @app.post("/cleanse/drafts/{draft_id}/check")
    def cleanse_check(draft_id: str, request: Request) -> dict[str, Any]:
        held_store = guarded(request)
        try:
            return held_store.check(draft_id).model_dump(mode="json")
        except KeyError as exc:
            raise HTTPException(404, "Draft not found; it may have been published") from exc
        except KnowledgeUnreadable as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.post("/cleanse/drafts/{draft_id}/publish")
    def cleanse_publish(draft_id: str, body: PublishRequest, request: Request) -> dict[str, Any]:
        held_store = guarded(request)
        try:
            return summary(held_store.publish(draft_id, body.actor))
        except KeyError as exc:
            raise HTTPException(404, "Draft not found; it may have been published") from exc
        except PublishRefused as exc:
            raise HTTPException(409, str(exc)) from exc
        except KnowledgeUnreadable as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.post("/cleanse/drafts/{draft_id}/discard")
    def cleanse_discard(draft_id: str, request: Request) -> dict[str, Any]:
        held_store = guarded(request)
        try:
            held_store.discard(draft_id)
        except KeyError as exc:
            raise HTTPException(404, "Draft not found") from exc
        except KnowledgeUnreadable as exc:
            raise HTTPException(503, str(exc)) from exc
        return {"discarded": draft_id}

    from mediator.cleanse_apply import install as install_apply

    install_apply(app, root, guard, store)
