"""Current-evidence reasons for retained review items; no offline truth is consulted."""

from typing import Any

REASONS = {
    "review_required": "A supported correction is ready for explicit operator review and Apply.",
    "missing_context": (
        "The source recorded no value. Missing context is not noise and is never guessed."
    ),
    "identity_unverified": (
        "Plate format is plausible, but no unique RTO identity is established. Absence "
        "from RTO is not proof of noise."
    ),
    "vocabulary_unverified": (
        "The value is plausible but outside this dictionary version. It stays recorded "
        "and unverified, not clean."
    ),
    "make_model_mismatch": (
        "Known make and model families disagree. Review the original source; no "
        "identity or make replacement is inferred."
    ),
    "witness_conflict": (
        "Independent recorded values disagree. Neither source is assumed infallible."
    ),
    "image_deferred": (
        "This stored image was not read on the bounded page. Select the next image page "
        "or one ANPR read."
    ),
    "plate_evidence_insufficient": (
        "A plate repair needs agreeing stored-image OCR, unique registration and "
        "independent context; these requirements are not met."
    ),
    "dictionary_ambiguous": (
        "Several dictionary values or unexplained fragments remain. A substring or "
        "close score alone cannot justify replacement."
    ),
    "unsupported_noise": (
        "No published rule supports a safe repair of this value. Preserve it for review."
    ),
    "undetected_canonical": (
        "The value is valid vocabulary but differs from offline truth; no independent "
        "body witness exists. This is a detection limit, not a repairable proposal."
    ),
}


def reason_for(p: dict[str, Any]) -> tuple[str, str]:
    status = p["status"]
    if status == "missing":
        code = "missing_context"
    elif status == "unverified":
        code = "identity_unverified" if p["field"] == "plate" else "vocabulary_unverified"
    elif status == "conflict":
        code = (
            "make_model_mismatch"
            if p.get("case", {}).get("lookup.family") == "mismatch"
            else "witness_conflict"
        )
    elif status == "proposed":
        code = "review_required"
    elif p["field"] == "plate":
        code = (
            "image_deferred"
            if p.get("image", {}).get("state") == "deferred"
            else "plate_evidence_insufficient"
        )
    elif p.get("lookup", {}).get("state") in ("ambiguous", "multiple", "partial"):
        code = "dictionary_ambiguous"
    else:
        code = "unsupported_noise"
    return code, REASONS[code]
