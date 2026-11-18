"""Load this source's corpus slice into its filesystem JSON store (`SETU-0010`, `§4.5`, `§6.3`).

Reads only `morth` documents. Writes only this source's directory. Does not import
another source, does not flatten `reported_by`, and does not parse the `DD/MM/YYYY`
strings into dates.

`§17` makes this the one source Setu writes to, which shapes the whole module. Document
ids are derived from the natural key rather than allocated, so a reload of the same
corpus overwrites the same files instead of appending duplicates; and the manifest
records `next_case_seq`, so a writer can allocate the next `case_ref` without listing
the directory and without colliding with a seeded case.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from sources.settings import Settings, load_settings

from .schema import (
    ALL_COLLECTIONS,
    CHALLAN,
    COLLECTIONS,
    CONTEXT_COLLECTIONS,
    ENFORCEMENT_CASE,
    KEY_FIELD,
    SCHEMA_VERSION,
    SchemaError,
    document_id,
    validate,
)
from .store import MANIFEST_NAME, ensure

CORPUS_RELATIVE = Path("var") / "corpus" / "morth"
# `MORTH/2026/000148` — the sequence is the trailing segment.
CASE_REF_RE = re.compile(r"^MORTH/(\d{4})/(\d{6})$")


class LoadError(RuntimeError):
    """The morth corpus slice is missing, or a document does not match `§4.5`."""


@dataclass(frozen=True)
class LoadReport:
    enforcement_case: int
    challan: int
    officer: int = 0
    case_action: int = 0
    challan_payment: int = 0


def app_root_from_this_file() -> Path:
    # src/sources/morth/load.py → morth → sources → src → app
    return Path(__file__).resolve().parents[3]


def load(*, app_root: Path, settings: Settings, corpus_dir: Path) -> LoadReport:
    """Replace the two collections with this corpus slice. Idempotent."""
    documents = {name: _read_collection(corpus_dir, name) for name in COLLECTIONS}
    # Part C extension collections are optional: an older corpus slice loads them empty.
    for name in CONTEXT_COLLECTIONS:
        documents[name] = (
            _read_collection(corpus_dir, name) if (corpus_dir / name).is_dir() else {}
        )
    store = settings.morth_dir(app_root)
    store.mkdir(parents=True, exist_ok=True)
    written: dict[str, int] = {}
    for name in ALL_COLLECTIONS:
        written[name] = _write_collection(store / name, documents[name])
    _write_manifest(store, documents, written)
    return LoadReport(
        enforcement_case=written[ENFORCEMENT_CASE],
        challan=written[CHALLAN],
        officer=written["officer"],
        case_action=written["case_action"],
        challan_payment=written["challan_payment"],
    )


def load_app(app_root: Path, settings: Settings | None = None) -> LoadReport:
    """Load `var/corpus/morth` into the provisioned morth store."""
    cfg = settings if settings is not None else load_settings(app_root)
    ensure(app_root, cfg)
    return load(app_root=app_root, settings=cfg, corpus_dir=app_root / CORPUS_RELATIVE)


def _read_collection(corpus_dir: Path, collection: str) -> dict[str, dict[str, Any]]:
    directory = corpus_dir / collection
    if not directory.is_dir():
        raise LoadError(f"morth corpus collection missing: {directory}")
    documents: dict[str, dict[str, Any]] = {}
    for path in sorted(directory.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise LoadError(f"{path} is not a JSON object")
        try:
            validate(collection, raw)
            doc_id = document_id(collection, raw)
        except SchemaError as exc:
            raise LoadError(f"{path}: {exc}") from exc
        if doc_id in documents:
            raise LoadError(f"{collection} document id {doc_id} appears twice")
        documents[doc_id] = raw
    if not documents and collection in COLLECTIONS:
        raise LoadError(f"morth corpus collection is empty: {directory}")
    return documents


def _write_collection(directory: Path, documents: dict[str, dict[str, Any]]) -> int:
    directory.mkdir(parents=True, exist_ok=True)
    for doc_id, document in documents.items():
        path = directory / f"{doc_id}.json"
        path.write_text(
            json.dumps(document, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    # A reload is a replace, not a merge: a document the corpus dropped must not
    # survive in the store, or the next load's counts stop matching the manifest.
    for stale in directory.glob("*.json"):
        if stale.stem not in documents:
            stale.unlink()
    return len(documents)


def _next_case_seq(cases: dict[str, dict[str, Any]]) -> int:
    """One past the highest seeded `case_ref` sequence, so `§17` never reuses an id."""
    highest = 0
    for document in cases.values():
        match = CASE_REF_RE.fullmatch(str(document["case_ref"]))
        if match is None:
            raise LoadError(f"case_ref is not MORTH/YYYY/NNNNNN: {document['case_ref']!r}")
        highest = max(highest, int(match.group(2)))
    return highest + 1


def _write_manifest(
    store: Path,
    documents: dict[str, dict[str, dict[str, Any]]],
    written: dict[str, int],
) -> None:
    manifest = {
        "source": "morth",
        "engine": "filesystem",
        "format": "json-documents",
        "schema_version": SCHEMA_VERSION,
        "collections": {
            name: {
                "count": written[name],
                "key_field": KEY_FIELD[name],
                "path": name,
            }
            for name in ALL_COLLECTIONS
        },
        # `§17` allocates from here rather than scanning the directory.
        "next_case_seq": _next_case_seq(documents[ENFORCEMENT_CASE]),
        "case_ref_format": "MORTH/YYYY/NNNNNN",
        "note": (
            "Isolated document directory. Seeded from var/corpus/morth; §17 appends "
            "enforcement_case documents here and is the only writer."
        ),
    }
    (store / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.sources.morth",
        description="Load the morth corpus slice into this source's JSON document store.",
    )
    parser.add_argument("--root", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument(
        "--corpus",
        type=Path,
        default=None,
        help="directory holding enforcement_case/ and challan/",
    )
    return parser


def main(argv: Sequence[str] | None = None, *, out: TextIO = sys.stdout) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    root = args.root.resolve() if args.root is not None else app_root_from_this_file()
    settings = load_settings(root)
    ensure(root, settings)
    corpus = args.corpus.resolve() if args.corpus is not None else root / CORPUS_RELATIVE
    report = load(app_root=root, settings=settings, corpus_dir=corpus)
    out.write(
        "morth loaded "
        f"enforcement_case={report.enforcement_case} "
        f"challan={report.challan} "
        f"officer={report.officer} "
        f"case_action={report.case_action} "
        f"challan_payment={report.challan_payment}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
