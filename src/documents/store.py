"""The document repository on disk: `var/db/documents/*.json`.

A directory of JSON files, one document each, owned by the host that runs the mediator.
`install_from_corpus` copies the generator's corpus slice into the store — the same
"corpus slice → owning store" step every source loader performs — and `load_documents`
reads it back. A store that does not exist is reported as such, never as an empty
repository: "no documents found" and "the repository is not installed" are different
facts (`§14.2`), and the context document says which one it is.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from documents.model import Document

STORE_RELATIVE = Path("var") / "db" / "documents"
CORPUS_RELATIVE = Path("var") / "corpus" / "documents"
type DocumentSignature = tuple[tuple[str, int, int, int, int], ...]


class RepositoryUnavailable(RuntimeError):
    """The document repository has not been installed on this host."""


@dataclass(frozen=True)
class InstallReport:
    documents: int


def store_path(app_root: Path) -> Path:
    return app_root / STORE_RELATIVE


def install_from_corpus(app_root: Path, corpus_dir: Path | None = None) -> InstallReport:
    """Replace the store with the corpus slice. Idempotent; validates every document."""
    source = corpus_dir if corpus_dir is not None else app_root / CORPUS_RELATIVE
    if not source.is_dir():
        raise RepositoryUnavailable(f"no document corpus at {source} — run: bin/setu seed")
    documents: dict[str, str] = {}
    for path in sorted(source.glob("*.json")):
        try:
            document = Document.model_validate_json(path.read_text(encoding="utf-8"))
        except ValidationError as exc:
            raise ValueError(f"{path.name}: {str(exc).splitlines()[0]}") from exc
        documents[document.doc_id] = path.read_text(encoding="utf-8")
    if not documents:
        raise RepositoryUnavailable(f"document corpus {source} is empty")
    target = store_path(app_root)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    for doc_id, text in documents.items():
        (target / f"{doc_id}.json").write_text(text, encoding="utf-8")
    return InstallReport(documents=len(documents))


def load_documents(app_root: Path) -> tuple[Document, ...]:
    """Every stored document, in id order. Raises if the repository is not installed."""
    found: list[Document] = []
    for path in _document_files(app_root):
        try:
            found.append(Document.model_validate(json.loads(path.read_text(encoding="utf-8"))))
        except (ValidationError, json.JSONDecodeError) as exc:
            raise RepositoryUnavailable(f"{path.name} is not a valid document: {exc}") from exc
        except (OSError, UnicodeError) as exc:
            raise RepositoryUnavailable(f"could not read document {path.name}: {exc}") from exc
    return tuple(found)


def _document_files(app_root: Path) -> list[Path]:
    target = store_path(app_root)
    try:
        if not target.is_dir():
            raise RepositoryUnavailable(f"the document repository is not installed at {target}")
        return sorted(path for path in target.iterdir() if path.suffix == ".json")
    except OSError as exc:
        raise RepositoryUnavailable(f"could not list the document repository: {exc}") from exc


def signature(app_root: Path) -> DocumentSignature:
    """Fingerprint every document. A missing store never shares the empty-store signature."""
    entries: list[tuple[str, int, int, int, int]] = []
    for path in _document_files(app_root):
        try:
            stat = path.stat()
        except OSError as exc:
            raise RepositoryUnavailable(f"could not inspect document {path.name}: {exc}") from exc
        entries.append((path.name, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
    return tuple(entries)
