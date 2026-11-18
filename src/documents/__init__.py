"""The unstructured side of Part C: a document repository and a context-driven retriever.

Structured sources answer with rows; this package holds the free text an authority writes
beside them — FIR narratives, surveyor reports, notices, bulletins — and finds the documents
that bear on a *context*, not just on a keyword. It is deliberately a small, deterministic,
dependency-free retriever (a positional inverted index with BM25 weighting): every score is
reproducible from the atoms that matched, which is what lets the mediator explain why a
document was integrated with a structured answer.

It is not a database and holds no credential. The repository is a directory of JSON files
owned by the host that runs the mediator, seeded by `bin/setu seed` from the generator.
"""

from __future__ import annotations
