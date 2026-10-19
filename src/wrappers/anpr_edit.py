"""ANPR native editor and legacy plate-text compatibility."""

from fastapi import FastAPI

from sources.anpr.images import attach_image
from sources.anpr.store import connect
from sources.editor import Editor
from wrappers.anpr import AnprSource
from wrappers.native_edit import add_routes as native_routes
from wrappers.source import SourceUnavailable, WrapperSource


def add_routes(app: FastAPI, source: WrapperSource) -> None:
    assert isinstance(source, AnprSource)

    def existing_connection() -> object:
        if not source.database.is_file():
            raise SourceUnavailable("ANPR store unavailable")
        return connect(source.database, must_exist=True)

    editor = Editor(
        source.descriptor(),
        existing_connection,
        "sqlite",
        lambda conn, read_id, truth: attach_image(conn, source.database, read_id, truth),
    )
    native_routes(app, source, editor, initialize=source.database.is_file())
