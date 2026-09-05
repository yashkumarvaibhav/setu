"""Display formatting for operator-facing values (`SETU-0049`).

Presentation only. Evidence envelopes keep their raw values and the trace
still shows original wire data; these helpers change how a value reads on
screen, never what was recorded.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

_KEEP_UPPER = frozenset({"SUV", "LMV", "HMV", "CNG", "LPG", "EV", "PUC", "FIR"})

_VOCAB = {
    "THIRD_PARTY": "Third party",
    "OWN_DAMAGE": "Own damage",
    "COMPREHENSIVE": "Comprehensive",
    "ACTIVE": "Active",
    "INACTIVE": "Inactive",
    "CANCELLED": "Cancelled",
    "CANCELED": "Cancelled",
    "SEDAN": "Sedan",
    "HATCHBACK": "Hatchback",
    "COUPE": "Coupe",
    "PETROL": "Petrol",
    "DIESEL": "Diesel",
    "ELECTRIC": "Electric",
    "HYBRID": "Hybrid",
    "NO_RESPONSE": "No response",
    "ANSWERED_EMPTY": "Answered empty",
    "ANSWERED": "Answered",
    "PRUNED": "Pruned",
    "BLOCKED": "Blocked",
}

_FAILURE_LABEL = {
    "TIMEOUT": "timed out",
    "TRANSPORT": "unreachable",
    "PROTOCOL": "unreadable answer",
    "SOURCE_ERROR": "store failed",
    "NOT_SUPPORTED": "cannot answer this request",
}

_VERDICT_IN_PROSE = {
    "INSUFFICIENT_EVIDENCE": "Insufficient evidence",
    "STOLEN_OR_SCRAPPED": "Stolen or scrapped",
    "NOT_COVERED": "Not covered",
    "UNINSURED": "Uninsured",
    "INSURED": "Insured",
    "EXPIRED": "Expired",
}


def human_utc(value: object, *, fallback: str = "—") -> str:
    """``2026-09-05T01:27:46.519610+00:00`` → ``2026-09-05 01:27 UTC``.

    Date-only strings pass through unchanged; a value that is not a
    timestamp is returned as it came, never blanked (`§13.3`).
    """
    if value is None:
        return fallback
    if isinstance(value, datetime):
        parsed = value
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    text = str(value).strip()
    if not text:
        return fallback
    if len(text) == 10 and "T" not in text:
        return text
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def human_vocab(value: object) -> str:
    """Known source enums → operator words. Unknown values pass through."""
    if value is None:
        return "—"
    text = str(value)
    if text in _VOCAB:
        return _VOCAB[text]
    if text in _KEEP_UPPER:
        return text
    return text


def human_display(value: object) -> str:
    """Operator cell: humane time if it is a timestamp, else vocabulary."""
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return human_vocab(human_utc(value, fallback=str(value)))


def human_failure(text: str) -> str:
    """Replace internal failure-kind enums in prose: ``(TRANSPORT)`` →
    ``(unreachable)``. Text without a known enum is untouched."""
    for kind, label in _FAILURE_LABEL.items():
        text = re.sub(rf"\b{kind}\b", label, text)
    return text


def operator_text(value: str) -> str:
    """Strip course refs and internal names from operator-facing prose."""
    text = re.sub(
        r"\s*\([^)]*(?:C?§\d|F\d|SETU-\d)[^)]*\)",
        "",
        value,
    )
    text = re.sub(r"(?:C?§\d+(?:\.\d+)?|\bF\d+\b|\bSETU-\d+\b)", "", text)
    text = re.sub(r"\bmediator\b", "Setu", text, flags=re.IGNORECASE)
    text = re.sub(r"\bSTP\b", "review", text)
    text = re.sub(r"\bhot view\b", "count summary", text, flags=re.IGNORECASE)
    text = text.replace("morth wrapper", "MoRTH registry")
    for enum, label in _VERDICT_IN_PROSE.items():
        text = text.replace(enum, label)
    text = human_failure(text)
    return re.sub(r"\s{2,}", " ", text).strip(" ·—")
