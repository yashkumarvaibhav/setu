"""The §17.2 review queue — uncertainty the STP pipeline refused to auto-file.

Persisted under `var/review/` so SETU-0045 can render it, and so a restart does
not forget a case the system itself would not stand behind. `bin/setu seed` /
reset must never touch this directory: it holds decisions, not corpus.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

QUEUE_RELATIVE: Final[Path] = Path("var") / "review"
QUEUE_NAME: Final[str] = "queue.json"


@dataclass(frozen=True)
class ReviewItem:
    """One vehicle the rules table sent to a human, with its evidence envelope."""

    vrn: str
    verdict: str
    identity_outcome: str
    reason: str
    sighting_window: str
    queued_at: str
    status: str = "OPEN"
    evidence: Mapping[str, Any] | None = None
    actor: str | None = None
    decided_at: str | None = None
    case_ref: str | None = None

    @property
    def key(self) -> str:
        return f"{self.vrn}|{self.sighting_window}|{self.verdict}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "vrn": self.vrn,
            "verdict": self.verdict,
            "identity_outcome": self.identity_outcome,
            "reason": self.reason,
            "sighting_window": self.sighting_window,
            "queued_at": self.queued_at,
            "status": self.status,
            "evidence": dict(self.evidence) if self.evidence is not None else None,
            "actor": self.actor,
            "decided_at": self.decided_at,
            "case_ref": self.case_ref,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ReviewItem:
        evidence = raw.get("evidence")
        return cls(
            vrn=str(raw["vrn"]),
            verdict=str(raw["verdict"]),
            identity_outcome=str(raw.get("identity_outcome", "")),
            reason=str(raw.get("reason", "")),
            sighting_window=str(raw.get("sighting_window", "")),
            queued_at=str(raw.get("queued_at", "")),
            status=str(raw.get("status", "OPEN")),
            evidence=evidence if isinstance(evidence, dict) else None,
            actor=str(raw["actor"]) if raw.get("actor") else None,
            decided_at=str(raw["decided_at"]) if raw.get("decided_at") else None,
            case_ref=str(raw["case_ref"]) if raw.get("case_ref") else None,
        )


class ReviewQueue:
    """JSON ledger of review items, keyed so six sightings do not mint six rows."""

    def __init__(self, app_root: Path) -> None:
        self.root = app_root / QUEUE_RELATIVE
        self.path = self.root / QUEUE_NAME

    def enqueue(self, item: ReviewItem) -> bool:
        """Insert or refresh. Returns True when this key was not already present.

        FILED and DISMISSED rows are human decisions. A later lookup must not
        reopen them (`§17.2`).
        """
        items = list(self.items())
        for index, existing in enumerate(items):
            if existing.key == item.key:
                if existing.status in {"FILED", "DISMISSED"}:
                    return False
                items[index] = item
                self._save(items)
                return False
        items.append(item)
        self._save(items)
        return True

    def find(
        self,
        vrn: str,
        sighting_window: str,
        verdict: str | None = None,
    ) -> ReviewItem | None:
        matches = [
            item
            for item in self.items()
            if item.vrn == vrn and item.sighting_window == sighting_window
            and (not verdict or item.verdict == verdict)
        ]
        return matches[0] if matches else None

    def put(self, item: ReviewItem) -> None:
        items = list(self.items())
        for index, existing in enumerate(items):
            if existing.key == item.key:
                items[index] = item
                self._save(items)
                return
        items.append(item)
        self._save(items)

    def items(self) -> tuple[ReviewItem, ...]:
        if not self.path.is_file():
            return ()
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        rows = raw.get("items", []) if isinstance(raw, dict) else []
        if not isinstance(rows, list):
            return ()
        out: list[ReviewItem] = []
        for row in rows:
            if isinstance(row, dict):
                out.append(ReviewItem.from_dict(row))
        return tuple(out)

    def as_document(self) -> dict[str, Any]:
        rows = self.items()
        return {
            "count": len(rows),
            "items": [item.to_dict() for item in rows],
        }

    def _save(self, items: Sequence[ReviewItem]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        payload = {
            "count": len(items),
            "items": [item.to_dict() for item in items],
            "updated_at": datetime.now(UTC).isoformat(),
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, ensure_ascii=True, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)
