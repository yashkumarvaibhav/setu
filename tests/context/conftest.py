"""Fixtures shared by the Part C tests: one corpus, one in-process fleet, one document store."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from corpus_fleet import Fleet

from documents.store import install_from_corpus
from sources.generator import emit_corpus
from sources.generator.build import Corpus, generate_corpus


@pytest.fixture(scope="session")
def corpus() -> Corpus:
    return generate_corpus()


@pytest.fixture()
def fleet(corpus: Corpus) -> Iterator[Fleet]:
    yield Fleet(corpus)


@pytest.fixture(scope="session")
def app_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A root holding an installed document repository (and nothing else)."""
    root = tmp_path_factory.mktemp("context-root")
    emit_corpus(root / "var" / "corpus")
    install_from_corpus(root)
    return root
