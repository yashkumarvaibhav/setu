"""Review and one-shot source writes. Signed review data is not a delivery/replay token."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlencode

from fastapi import FastAPI, HTTPException, Request
from pydantic import Field

from cleanse.knowledge import KnowledgeUnreadable
from cleanse.scan import plate_tree, scan
from common.apitoken import api_token
from common.editing import RecordChange
from common.model import ContractModel
from common.records import SnapshotReport, content_hash
from mediator.catalog import SourceCatalog
from mediator.record_search import fetch_snapshot
from ocr.service import run_image
from record_match.rank import comparison, load_config


class ScanRequest(ContractModel):
    scope: Literal["all", "read", "registration"] = "all"
    read_id: int | None = Field(default=None, gt=0, lt=2**63)
    registration_mark: str | None = Field(default=None, max_length=128)
    image_start: int = Field(default=0, ge=0, le=10000)


class ReviewRequest(ContractModel):
    scan: dict[str, Any]
    source: str | None = None
    relation: str | None = None
    key: dict[str, Any] | None = None


class ApplyRequest(ContractModel):
    items: list[dict[str, Any]] = Field(max_length=100)
    reason: str = Field(min_length=1, max_length=500)
    actor: str = Field(default="operator", min_length=1, max_length=128)


def install(
    app: FastAPI, root: Path, guard: Callable[[Request], None], store: Callable[[], Any]
) -> None:
    uncertain: dict[tuple[str, str, str], str] = {}
    lock = threading.Lock()

    def proxy(method: str, path: str, body: Any = None, source: str = "anpr") -> Any:
        return app.state.registry_proxy(method, path, body, source)

    def sign(payload: dict[str, Any]) -> dict[str, Any]:
        clean = {k: v for k, v in payload.items() if k != "signature"}
        signature = hmac.new(
            api_token(root).encode(),
            ("cleansing-review-v1:" + content_hash(clean)).encode(),
            hashlib.sha256,
        ).hexdigest()
        return dict(clean, signature=signature)

    def check(payload: dict[str, Any]) -> None:
        if not hmac.compare_digest(str(payload.get("signature", "")), sign(payload)["signature"]):
            raise HTTPException(409, "Review changed or expired; scan and preview afresh")

    def identity(item: dict[str, Any]) -> tuple[str, str, str]:
        return item["source"], item["relation"], str(next(iter(item["key"].values())))

    def state_path(relation: str, key: str) -> str:
        return f"/record-state/{quote(relation, safe='')}/{quote(key, safe='')}"

    def reread(item: dict[str, Any]) -> Any:
        source, rel, key = identity(item)
        try:
            state = proxy("GET", state_path(rel, key), source=source)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            state = {"record": None, "children": [], "children_hash": content_hash([])}
        proxy("GET", "/audit?" + urlencode({"relation": rel, "key": key}), source=source)
        return state

    def image(read: int, request: Request) -> dict[str, Any]:
        try:
            payload = app.state.registry_image(read, request)
            info = payload["evidence"]
            data = base64.b64decode(payload["content_base64"], validate=True)
            if hashlib.sha256(data).hexdigest() != info["sha256"]:
                raise ValueError()
            result = run_image(data)
            return {
                "state": result.state,
                "evidence": info,
                "texts": sorted({comparison(h.text) for h in result.hypotheses}),
                "hypotheses": [h.model_dump(mode="json") for h in result.hypotheses],
                "ocr_version": result.version,
                "elapsed_ms": result.elapsed_ms,
                "budget_hit": result.budget_hit,
            }
        except (HTTPException, ValueError, KeyError):
            return {
                "state": "unavailable",
                "reason": "Stored image unavailable or OCR failed; no plate repair",
            }

    @app.post("/cleanse/scan")
    def current(body: ScanRequest, request: Request) -> Any:
        guard(request)
        held = store()
        try:
            knowledge = held.as_knowledge(held.current())
        except KnowledgeUnreadable as exc:
            raise HTTPException(503, str(exc)) from exc
        catalog = SourceCatalog.from_app(root)
        sources: tuple[str, ...] = ("anpr", "rto", "insurance")
        if body.scope == "all":
            # Theft and MoRTH records name a plate; only a full scan targets them.
            sources = (*sources, "theft", "morth")
        with ThreadPoolExecutor(max_workers=len(sources)) as pool:
            fetched = tuple(pool.map(lambda s: fetch_snapshot(catalog, s), sources))
        reports: dict[str, SnapshotReport | None] = dict(zip(sources, fetched, strict=True))
        try:
            result = scan(
                reports=reports,
                knowledge=knowledge,
                dictionaries=held.dictionaries,
                config=load_config(root),
                read_image=lambda read: image(read, request),
                **body.model_dump(),
            )
        except (ValueError, LookupError) as exc:
            raise HTTPException(422, str(exc)) from exc
        for p in result["proposals"]:
            if p["status"] != "proposed":
                continue
            source, rel, key = identity(p)
            try:
                state = proxy("GET", state_path(rel, key), source=source)
                if state["record"]["content_hash"] != p["content_hash"]:
                    raise HTTPException(409, "Changed during scan")
                p["expected_children_hash"] = state["children_hash"]
            except HTTPException:
                p.update(
                    status="unresolved",
                    status_label="Unresolved anomaly",
                    suggested=None,
                    explanation="Record changed or source unavailable during scan; preview afresh",
                )
        result["confident_count"] = sum(p["status"] == "proposed" for p in result["proposals"])
        # Native state may change while images are being read. Keep displayed totals honest.
        for field, counts in result["counts"].items():
            for status in ("proposed", "conflict", "unresolved", "missing"):
                counts[status] = sum(
                    p["field"] == field and p["status"] == status for p in result["proposals"]
                )
        result["per_source"] = {
            s: dict(Counter(p["status"] for p in result["proposals"] if p["source"] == s))
            for s in sources
        }
        return sign(result)

    @app.post("/cleanse/review")
    def review(body: ReviewRequest, request: Request) -> Any:
        guard(request)
        check(body.scan)
        if body.scan.get("draft_id"):
            raise HTTPException(409, "Publish knowledge before Apply")
        grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for p in body.scan["proposals"]:
            if p["status"] != "proposed":
                continue
            if body.source and (
                p["source"] != body.source or p["relation"] != body.relation or p["key"] != body.key
            ):
                continue
            grouped.setdefault(identity(p), []).append(p)
        items: list[dict[str, Any]] = []
        refused = []
        for (s, rel, key), props in sorted(
            grouped.items(),
            key=lambda pair: (pair[0][0], pair[0][1] != "plate_reads", pair[0][1], pair[0][2]),
        ):
            if len(items) >= 100:
                break
            try:
                # A new explicit Review reloads every uncertain row and its audit first.
                with lock:
                    if any(u[0] == s and state == "pending" for u, state in uncertain.items()):
                        raise HTTPException(
                            409, "Source write in progress; wait, then reload record and audit"
                        )
                    prior = [u for u in uncertain if u[0] == s]
                for us, ur, uk in prior:
                    reread({"source": us, "relation": ur, "key": {"native_key": uk}})
                    with lock:
                        uncertain.pop((us, ur, uk), None)
                state = reread(props[0])
                if state["record"] is None or any(
                    p["content_hash"] != state["record"]["content_hash"]
                    or p.get("expected_children_hash") != state["children_hash"]
                    for p in props
                ):
                    raise HTTPException(409, "Record or children changed; scan afresh")
                with lock:
                    uncertain.pop((s, rel, key), None)
                items.append(
                    sign(
                        {
                            "source": s,
                            "relation": rel,
                            "key": props[0]["key"],
                            "before": state["record"]["values"],
                            "expected_hash": state["record"]["content_hash"],
                            "expected_children_hash": state["children_hash"],
                            "values": {p["attribute"]: p["suggested"] for p in props},
                            "proposals": props,
                            "knowledge_digest": body.scan["knowledge_digest"],
                            "dictionary_digest": body.scan["dictionary_digest"],
                            "config_digest": load_config(root)["digest"],
                        }
                    )
                )
            except HTTPException as exc:
                refused.append(
                    {
                        "source": s,
                        "relation": rel,
                        "key": key,
                        "status": "conflict",
                        "message": str(exc.detail),
                    }
                )
        return {
            "items": items,
            "refused": refused,
            "bounded_rows": 100,
            "remaining_confident_rows": max(0, len(grouped) - len(items) - len(refused)),
        }

    @app.post("/cleanse/apply")
    def apply(body: ApplyRequest, request: Request) -> Any:
        guard(request)
        if not body.reason.strip():
            raise HTTPException(422, "A reason is required")
        for item in body.items:
            check(item)
        outcomes = []
        stopped = set()
        for item in body.items:
            s, rel, key = identity(item)
            ident = (s, rel, key)
            outcome = {"source": s, "relation": rel, "key": item["key"]}
            started = False
            try:
                with lock:
                    if any(u[0] == s for u in uncertain) or s in stopped:
                        stopped.add(s)
                        raise HTTPException(
                            409, "Write outcome unknown: reload the record and audit before acting"
                        )
                    uncertain[ident] = "pending"
                    started = True
                held = store()
                knowledge = held.as_knowledge(held.current())
                if (
                    knowledge.digest != item["knowledge_digest"]
                    or held.dictionaries.digest != item["dictionary_digest"]
                    or load_config(root)["digest"] != item["config_digest"]
                ):
                    raise HTTPException(409, "Knowledge/config changed; scan afresh")
                # Re-read independent witnesses. Cross-source atomicity is deliberately not claimed.
                for p in item["proposals"]:
                    if (
                        p.get("plate_config_digest")
                        and p["plate_config_digest"] != plate_tree().digest
                    ):
                        raise HTTPException(409, "Plate policy changed; scan afresh")
                    witnesses = list(p.get("witnesses", []))
                    reg = p.get("registration")
                    if reg:
                        witnesses.append(
                            {
                                "source": "rto",
                                "relation": "registration",
                                "key": reg["key"],
                                "content_hash": reg["content_hash"],
                            }
                        )
                    for context in p.get("context", []):
                        witnesses.append(context)
                    for w in witnesses:
                        wk = str(next(iter(w["key"].values())))
                        current = proxy("GET", state_path(w["relation"], wk), source=w["source"])
                        if current["record"]["content_hash"] != w["content_hash"]:
                            raise HTTPException(409, "Independent witness changed; scan afresh")
                    im = p.get("image", {}).get("evidence")
                    if im:
                        current = app.state.registry_image(int(im["read_id"]), request)["evidence"]
                        if (
                            current["sha256"] != im["sha256"]
                            or current["image_ref"] != im["image_ref"]
                        ):
                            raise HTTPException(409, "Image evidence changed; scan afresh")
                metadata = {
                    "proposals": item["proposals"],
                    "config_digest": item["config_digest"],
                    "independent_witness_read": "immediately before write; no global snapshot",
                }
                change = RecordChange(
                    expected_hash=item["expected_hash"],
                    expected_children_hash=item["expected_children_hash"],
                    values=item["values"],
                    actor=body.actor,
                    reason=body.reason,
                    evidence=json.dumps(metadata, sort_keys=True),
                    config_version=str(item["config_digest"]),
                    rule_version=",".join(p["rule_id"] for p in item["proposals"]),
                    dictionary_version=item["proposals"][0]["dictionary_version"],
                )
                result = proxy(
                    "PATCH", f"/records/{quote(rel, safe='')}/{quote(key, safe='')}", change, s
                )
                outcome.update(status="applied", **result)
                # Every completed mutation reads the current owning row and its audit.
                reread(item)
                with lock:
                    uncertain.pop(ident, None)
            except HTTPException as exc:
                unknown = exc.status_code >= 500
                outcome.update(status="unknown" if unknown else "conflict", message=str(exc.detail))
                if unknown:
                    stopped.add(s)
                    if started:
                        with lock:
                            uncertain[ident] = "unknown"
                elif started:
                    with lock:
                        uncertain.pop(ident, None)
            outcomes.append(outcome)
        return {
            "outcomes": outcomes,
            "message": (
                "Each row is one source transaction. Re-scan and refresh both search "
                "directions; sources have separate outcomes."
            ),
        }
