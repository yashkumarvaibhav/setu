"""ANPR native editor and legacy plate-text compatibility."""

from fastapi import FastAPI

from sources.anpr.images import attach_image
from sources.anpr.store import connect
from sources.editor import Editor
from wrappers.anpr import AnprSource
from wrappers.native_edit import add_routes as native_routes
from wrappers.source import WrapperSource


def add_routes(app: FastAPI, source: WrapperSource) -> None:
    assert isinstance(source, AnprSource)
    editor = Editor(
        source.descriptor(),
        lambda: connect(source.database),
        "sqlite",
        lambda conn, read_id, truth: attach_image(conn, source.database, read_id, truth),
    )
    native_routes(app, source, editor)
