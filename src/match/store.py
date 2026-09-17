"""Reviewed correspondence store (`SETU-0025`, `§8.3`, `C§4.11`, `C§6`).

The matcher proposes. A human accepts, rejects or edits. **Only accepted
correspondences compile into mappings** (`§8.3`, `§9`). That gate is this module:
`for_compiler` returns the accepted set and nothing else, so a `PROPOSED` pair
cannot leak into `SETU-0026` by being "obviously right".

The accepted set is a **versioned, content-addressed artifact**. `§16.3` diffs
descriptors against it, which only works if the set is stable and addressable —
a hash of the pairings, not of the scores. Re-scoring a still-accepted pair
must not mint a new version; changing which pairings are accepted must.

Re-running the matcher **merges**, it does not replace. A human decision is
identified by an actor; those rows keep their review state even when the
matcher would now say something else. Overwriting would silently discard
review, which is the failure `§8.3` exists to prevent.

`C§6` keeps correspondences, the operational mapping and the emitted query as
three artifacts. This file is the first of those three. It does not compile,
and it does not talk to a wrapper.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from common.profile import AttributeProfile, ProfileScalar

from .gate import Verdict
from .global_schema import MEDIATED_SCHEMA, STRUCTURAL_ATTRIBUTES
from .wsim import GoldMetrics, MatchResult, ScoredPair

type PairKey = tuple[str, str, str, str, str]
type AttrKey = tuple[str, str, str]
type Clock = Callable[[], datetime]

STORE_RELATIVE: Final[Path] = Path("var") / "correspondences"
LEDGER_NAME: Final[str] = "ledger.json"
HEAD_NAME: Final[str] = "HEAD"
INDEX_NAME: Final[str] = "index.json"
ACCEPTED_DIR: Final[str] = "accepted"
SAMPLE_CAP: Final[int] = 12


class ReviewState(StrEnum):
    """`§8.3`. `ACCEPTED` is the only state the mapping compiler may see."""

    PROPOSED = "PROPOSED"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class IncompleteMapping(ValueError):
    """A global relation is missing an accepted member. `SETU-0026`'s gate."""

    def __init__(self, relation: str, unmapped: tuple[str, ...]) -> None:
        self.relation = relation
        self.unmapped = unmapped
        named = ", ".join(f"{relation}.{name}" for name in unmapped)
        super().__init__(
            f"refusing to compile {relation}: unmapped attribute(s) {named}"
        )


def _state_from_verdict(verdict: Verdict) -> ReviewState:
    return {
        Verdict.PROPOSED: ReviewState.PROPOSED,
        Verdict.NEEDS_REVIEW: ReviewState.NEEDS_REVIEW,
        Verdict.REJECTED: ReviewState.REJECTED,
    }[verdict]


@dataclass(frozen=True)
class Correspondence:
    """One source attribute against one global attribute, with review state.

    The three sub-scores and the constraint reasons are what `§19.4` shows the
    reviewer. `state` is what the compiler reads. `actor` is None when only the
    matcher has spoken — that is how a re-run tells a human decision from a
    proposal it is allowed to refresh.
    """

    source_id: str
    source_relation: str
    source_attribute: str
    global_relation: str
    global_attribute: str
    lsim: float
    ssim: float
    isim: float | None
    wsim: float
    matcher_verdict: str
    constraint_reasons: tuple[str, ...]
    source_samples: tuple[ProfileScalar, ...]
    state: ReviewState
    actor: str | None
    decided_at: datetime | None
    note: str = ""

    @property
    def key(self) -> PairKey:
        return (
            self.source_id,
            self.source_relation,
            self.source_attribute,
            self.global_relation,
            self.global_attribute,
        )

    @property
    def human_decided(self) -> bool:
        return self.actor is not None

    def describe(self) -> str:
        return (
            f"{self.source_id}.{self.source_relation}.{self.source_attribute} "
            f"→ {self.global_relation}.{self.global_attribute}"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "source_relation": self.source_relation,
            "source_attribute": self.source_attribute,
            "global_relation": self.global_relation,
            "global_attribute": self.global_attribute,
            "lsim": self.lsim,
            "ssim": self.ssim,
            "isim": self.isim,
            "wsim": self.wsim,
            "matcher_verdict": self.matcher_verdict,
            "constraint_reasons": list(self.constraint_reasons),
            "source_samples": list(self.source_samples),
            "state": self.state.value,
            "actor": self.actor,
            "decided_at": self.decided_at.isoformat() if self.decided_at else None,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Correspondence:
        decided = raw.get("decided_at")
        return cls(
            source_id=str(raw["source_id"]),
            source_relation=str(raw["source_relation"]),
            source_attribute=str(raw["source_attribute"]),
            global_relation=str(raw["global_relation"]),
            global_attribute=str(raw["global_attribute"]),
            lsim=float(raw["lsim"]),
            ssim=float(raw["ssim"]),
            isim=None if raw.get("isim") is None else float(raw["isim"]),
            wsim=float(raw["wsim"]),
            matcher_verdict=str(raw["matcher_verdict"]),
            constraint_reasons=tuple(str(item) for item in raw.get("constraint_reasons", ())),
            source_samples=tuple(raw.get("source_samples", ())),
            state=ReviewState(str(raw["state"])),
            actor=None if raw.get("actor") is None else str(raw["actor"]),
            decided_at=datetime.fromisoformat(decided) if isinstance(decided, str) else None,
            note=str(raw.get("note", "")),
        )


@dataclass(frozen=True)
class AcceptedMember:
    """The pairing the compiler consumes — identity, not scores."""

    source_id: str
    source_relation: str
    source_attribute: str
    global_relation: str
    global_attribute: str

    @property
    def key(self) -> PairKey:
        return (
            self.source_id,
            self.source_relation,
            self.source_attribute,
            self.global_relation,
            self.global_attribute,
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "source_id": self.source_id,
            "source_relation": self.source_relation,
            "source_attribute": self.source_attribute,
            "global_relation": self.global_relation,
            "global_attribute": self.global_attribute,
        }


@dataclass(frozen=True)
class AcceptedSet:
    """One content-addressed snapshot of the accepted pairings (`§8.3`, `§16.3`)."""

    content_hash: str
    created_at: datetime
    members: tuple[AcceptedMember, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "content_hash": self.content_hash,
            "created_at": self.created_at.isoformat(),
            "members": [member.to_dict() for member in self.members],
        }


@dataclass(frozen=True)
class RelationCompleteness:
    """Which attributes of one `§7` relation have an accepted member."""

    relation: str
    mapped: tuple[str, ...]
    unmapped: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return not self.unmapped


@dataclass(frozen=True)
class CompletenessReport:
    """The gate `SETU-0026` reads. A statistic it is not — an unmapped
    attribute is a refused compile, not a percentage."""

    relations: tuple[RelationCompleteness, ...]

    @property
    def complete(self) -> bool:
        return all(item.complete for item in self.relations)

    @property
    def unmapped_count(self) -> int:
        return sum(len(item.unmapped) for item in self.relations)

    def relation(self, name: str) -> RelationCompleteness:
        for item in self.relations:
            if item.relation == name:
                return item
        raise KeyError(name)

    def require(self, relation: str) -> RelationCompleteness:
        item = self.relation(relation)
        if item.unmapped:
            raise IncompleteMapping(relation, item.unmapped)
        return item

    def to_dict(self) -> dict[str, Any]:
        return {
            "complete": self.complete,
            "unmapped_count": self.unmapped_count,
            "relations": [
                {
                    "relation": item.relation,
                    "mapped": list(item.mapped),
                    "unmapped": list(item.unmapped),
                    "complete": item.complete,
                }
                for item in self.relations
            ],
        }


@dataclass(frozen=True)
class MatchDiff:
    """What a matcher re-run changed, without discarding a human decision."""

    added: tuple[PairKey, ...]
    disappeared: tuple[PairKey, ...]
    score_changed: tuple[PairKey, ...]
    preserved: tuple[PairKey, ...]

    def to_dict(self) -> dict[str, Any]:
        def labels(keys: Sequence[PairKey]) -> list[str]:
            return [
                f"{s}.{sr}.{sa} → {gr}.{ga}"
                for s, sr, sa, gr, ga in keys
            ]

        return {
            "added": labels(self.added),
            "disappeared": labels(self.disappeared),
            "score_changed": labels(self.score_changed),
            "preserved": labels(self.preserved),
        }


@dataclass(frozen=True)
class QueueMetrics:
    """Precision and recall against the gold set — what the reviewer trusts."""

    precision: float
    recall: float
    labelled: int

    def to_dict(self) -> dict[str, float | int]:
        return {
            "precision": self.precision,
            "recall": self.recall,
            "labelled": self.labelled,
        }


def pairing_payload(members: Sequence[AcceptedMember]) -> list[dict[str, str]]:
    """Canonical list that the content hash is taken over.

    Scores are deliberately absent: a new matcher run that does not change
    *which* pairings are accepted must not change the version `§16.3` addresses.
    """
    return [
        member.to_dict()
        for member in sorted(members, key=lambda item: item.key)
    ]


def content_hash_of(members: Sequence[AcceptedMember]) -> str:
    canonical = json.dumps(
        pairing_payload(members),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def members_from(correspondences: Sequence[Correspondence]) -> tuple[AcceptedMember, ...]:
    return tuple(
        AcceptedMember(
            source_id=item.source_id,
            source_relation=item.source_relation,
            source_attribute=item.source_attribute,
            global_relation=item.global_relation,
            global_attribute=item.global_attribute,
        )
        for item in correspondences
        if item.state is ReviewState.ACCEPTED
    )


def _samples_for(
    pair: ScoredPair,
    profiles: Mapping[AttrKey, AttributeProfile] | None,
) -> tuple[ProfileScalar, ...]:
    if profiles is None:
        return ()
    profile = profiles.get((pair.source_id, pair.source_relation, pair.source_attribute))
    if profile is None:
        return ()
    return tuple(profile.sample_values[:SAMPLE_CAP])


def correspondence_from_pair(
    pair: ScoredPair,
    profiles: Mapping[AttrKey, AttributeProfile] | None = None,
) -> Correspondence:
    return Correspondence(
        source_id=pair.source_id,
        source_relation=pair.source_relation,
        source_attribute=pair.source_attribute,
        global_relation=pair.global_relation,
        global_attribute=pair.global_attribute,
        lsim=pair.lsim,
        ssim=pair.ssim,
        isim=pair.isim,
        wsim=pair.wsim,
        matcher_verdict=pair.verdict.value,
        constraint_reasons=pair.demotions,
        source_samples=_samples_for(pair, profiles),
        state=_state_from_verdict(pair.verdict),
        actor=None,
        decided_at=None,
    )


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


@dataclass
class CorrespondenceStore:
    """The review ledger plus the content-addressed accepted-set versions."""

    root: Path
    clock: Clock = field(default=lambda: datetime.now(UTC))
    _items: dict[PairKey, Correspondence] = field(default_factory=dict)
    _metrics: QueueMetrics | None = None
    _probe: dict[str, Any] | None = None
    _last_diff: MatchDiff | None = None
    _current: AcceptedSet | None = None

    def __post_init__(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        if (self.directory / LEDGER_NAME).is_file():
            self._load()
        else:
            self._persist()

    @property
    def directory(self) -> Path:
        return self.root / STORE_RELATIVE

    def get(self, key: PairKey) -> Correspondence:
        try:
            return self._items[key]
        except KeyError as exc:
            raise KeyError(
                f"no correspondence {key[0]}.{key[1]}.{key[2]} → {key[3]}.{key[4]}"
            ) from exc

    def all(self) -> tuple[Correspondence, ...]:
        return tuple(sorted(self._items.values(), key=lambda item: item.key))

    def in_state(self, state: ReviewState) -> tuple[Correspondence, ...]:
        return tuple(item for item in self.all() if item.state is state)

    def for_compiler(self) -> tuple[Correspondence, ...]:
        """The only correspondences `SETU-0026` may compile. Accepted, exclusively."""
        return self.in_state(ReviewState.ACCEPTED)

    def accepted_set(self) -> AcceptedSet:
        if self._current is None:
            raise RuntimeError("store has no accepted-set version — persist first")
        return self._current

    def load_version(self, content_hash: str) -> AcceptedSet:
        path = self.directory / ACCEPTED_DIR / f"{content_hash}.json"
        if not path.is_file():
            raise KeyError(f"no accepted-set version {content_hash}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        return AcceptedSet(
            content_hash=str(raw["content_hash"]),
            created_at=datetime.fromisoformat(raw["created_at"]),
            members=tuple(
                AcceptedMember(
                    source_id=str(row["source_id"]),
                    source_relation=str(row["source_relation"]),
                    source_attribute=str(row["source_attribute"]),
                    global_relation=str(row["global_relation"]),
                    global_attribute=str(row["global_attribute"]),
                )
                for row in raw["members"]
            ),
        )

    def versions(self) -> tuple[dict[str, Any], ...]:
        path = self.directory / INDEX_NAME
        if not path.is_file():
            return ()
        raw = json.loads(path.read_text(encoding="utf-8"))
        return tuple(raw) if isinstance(raw, list) else ()

    def metrics(self) -> QueueMetrics | None:
        return self._metrics

    def probe_delta(self) -> dict[str, Any] | None:
        return self._probe

    def last_diff(self) -> MatchDiff | None:
        return self._last_diff

    def completeness(self) -> CompletenessReport:
        accepted: dict[str, set[str]] = {}
        for item in self.for_compiler():
            accepted.setdefault(item.global_relation, set()).add(item.global_attribute)
        relations: list[RelationCompleteness] = []
        for relation in MEDIATED_SCHEMA.relations:
            names = tuple(attribute.name for attribute in relation.attributes)
            # A constant-valued attribute has no correspondence to accept, so counting
            # it unmapped would strand the review at "incomplete" for good.
            settled = accepted.get(relation.name, set()) | {
                name for (owner, name) in STRUCTURAL_ATTRIBUTES if owner == relation.name
            }
            relations.append(
                RelationCompleteness(
                    relation=relation.name,
                    mapped=tuple(name for name in names if name in settled),
                    unmapped=tuple(name for name in names if name not in settled),
                )
            )
        return CompletenessReport(relations=tuple(relations))

    def ingest(
        self,
        result: MatchResult,
        *,
        profiles: Mapping[AttrKey, AttributeProfile] | None = None,
        metrics: GoldMetrics | QueueMetrics | None = None,
        probe: Mapping[str, Any] | None = None,
    ) -> MatchDiff:
        """Merge a matcher run. Human-decided rows keep their review state."""
        incoming = {
            pair.key: correspondence_from_pair(pair, profiles) for pair in result.pairs
        }
        added: list[PairKey] = []
        disappeared: list[PairKey] = []
        score_changed: list[PairKey] = []
        preserved: list[PairKey] = []

        for key, fresh in incoming.items():
            old = self._items.get(key)
            if old is None:
                self._items[key] = fresh
                added.append(key)
                continue
            scores_differ = (
                old.lsim != fresh.lsim
                or old.ssim != fresh.ssim
                or old.isim != fresh.isim
                or old.wsim != fresh.wsim
            )
            if scores_differ:
                score_changed.append(key)
            if old.human_decided:
                matcher_state = _state_from_verdict(Verdict(fresh.matcher_verdict))
                if old.state is not matcher_state:
                    preserved.append(key)
                self._items[key] = replace(
                    fresh,
                    state=old.state,
                    actor=old.actor,
                    decided_at=old.decided_at,
                    note=old.note,
                )
                continue
            self._items[key] = fresh

        for key in self._items:
            if key not in incoming:
                disappeared.append(key)

        if isinstance(metrics, GoldMetrics):
            self._metrics = QueueMetrics(
                precision=metrics.precision,
                recall=metrics.recall,
                labelled=metrics.labelled,
            )
        elif isinstance(metrics, QueueMetrics):
            self._metrics = metrics
        if probe is not None:
            self._probe = dict(probe)
        diff = MatchDiff(
            added=tuple(sorted(added)),
            disappeared=tuple(sorted(disappeared)),
            score_changed=tuple(sorted(score_changed)),
            preserved=tuple(sorted(preserved)),
        )
        self._last_diff = diff
        self._persist()
        return diff

    def accept(self, key: PairKey, actor: str) -> Correspondence:
        return self._transition(key, ReviewState.ACCEPTED, actor)

    def reject(self, key: PairKey, actor: str) -> Correspondence:
        return self._transition(key, ReviewState.REJECTED, actor)

    def edit(
        self,
        key: PairKey,
        actor: str,
        *,
        global_relation: str | None = None,
        global_attribute: str | None = None,
        note: str | None = None,
    ) -> Correspondence:
        """Correct a pairing. The old key is kept as a rejected, attributed row."""
        actor = _require_actor(actor)
        item = self.get(key)
        now = self.clock()
        new_relation = global_relation if global_relation is not None else item.global_relation
        new_attribute = (
            global_attribute if global_attribute is not None else item.global_attribute
        )
        note_text = item.note if note is None else note
        new_key = (
            item.source_id,
            item.source_relation,
            item.source_attribute,
            new_relation,
            new_attribute,
        )
        if new_key == key:
            updated = replace(
                item,
                state=ReviewState.ACCEPTED,
                actor=actor,
                decided_at=now,
                note=note_text,
            )
            self._items[key] = updated
            self._persist()
            return updated
        self._items[key] = replace(
            item,
            state=ReviewState.REJECTED,
            actor=actor,
            decided_at=now,
            note=f"edited → {new_relation}.{new_attribute}",
        )
        revised = replace(
            item,
            global_relation=new_relation,
            global_attribute=new_attribute,
            state=ReviewState.ACCEPTED,
            actor=actor,
            decided_at=now,
            note=note_text,
        )
        self._items[new_key] = revised
        self._persist()
        return revised

    def _transition(self, key: PairKey, state: ReviewState, actor: str) -> Correspondence:
        actor = _require_actor(actor)
        item = self.get(key)
        updated = replace(item, state=state, actor=actor, decided_at=self.clock())
        self._items[key] = updated
        self._persist()
        return updated

    def _persist(self) -> None:
        members = members_from(self.all())
        digest = content_hash_of(members)
        now = self.clock()
        previous = self._current.content_hash if self._current is not None else None
        if previous != digest:
            accepted = AcceptedSet(content_hash=digest, created_at=now, members=members)
            _write_json(self.directory / ACCEPTED_DIR / f"{digest}.json", accepted.to_dict())
            (self.directory / HEAD_NAME).write_text(digest + "\n", encoding="utf-8")
            index = list(self.versions())
            index.append(
                {
                    "content_hash": digest,
                    "created_at": now.isoformat(),
                    "accepted_count": len(members),
                }
            )
            _write_json(self.directory / INDEX_NAME, index)
            self._current = accepted
        elif self._current is None:
            self._current = AcceptedSet(
                content_hash=digest, created_at=now, members=members
            )
        ledger = {
            "accepted_hash": digest,
            "metrics": None if self._metrics is None else self._metrics.to_dict(),
            "probe_set_delta": self._probe,
            "last_diff": None if self._last_diff is None else self._last_diff.to_dict(),
            "correspondences": [item.to_dict() for item in self.all()],
        }
        _write_json(self.directory / LEDGER_NAME, ledger)

    def _load(self) -> None:
        raw = json.loads((self.directory / LEDGER_NAME).read_text(encoding="utf-8"))
        self._items = {}
        for row in raw.get("correspondences", []):
            item = Correspondence.from_dict(row)
            self._items[item.key] = item
        metrics = raw.get("metrics")
        self._metrics = (
            QueueMetrics(
                precision=float(metrics["precision"]),
                recall=float(metrics["recall"]),
                labelled=int(metrics["labelled"]),
            )
            if isinstance(metrics, dict)
            else None
        )
        probe = raw.get("probe_set_delta")
        self._probe = dict(probe) if isinstance(probe, dict) else None
        head = (self.directory / HEAD_NAME).read_text(encoding="utf-8").strip()
        self._current = self.load_version(head) if head else None


def _require_actor(actor: str) -> str:
    cleaned = actor.strip()
    if not cleaned:
        raise ValueError("every state transition records who; actor must not be empty")
    return cleaned


def load_store(root: Path, *, clock: Clock | None = None) -> CorrespondenceStore:
    if clock is None:
        return CorrespondenceStore(root)
    return CorrespondenceStore(root, clock=clock)
