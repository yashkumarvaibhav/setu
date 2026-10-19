"""Bounded synthetic reads; private-LAN read policy, no write key needed (B§2.3)."""

import sqlite3
from typing import Annotated

from fastapi import FastAPI, HTTPException, Path, Query
from fastapi.responses import Response

from common.images import ImageEvidence
from sources.anpr.images import ImageUnavailable, image_bytes, image_info
from wrappers.anpr import AnprSource
from wrappers.source import WrapperSource

ReadKey = Annotated[int, Path(gt=0, le=2**63 - 1)]


def add_routes(app: FastAPI, source: WrapperSource) -> None:
    assert isinstance(source, AnprSource)
    held = source

    @app.get('/records/plate_reads/{read_id}/image')
    def info(read_id: ReadKey) -> ImageEvidence:
        if not held.database.is_file():
            raise HTTPException(503, "ANPR image store unavailable")
        try:
            return image_info(held.database, read_id)
        except KeyError as exc:
            raise HTTPException(404, 'ANPR read not found') from exc
        except sqlite3.Error as exc:
            raise HTTPException(503, 'ANPR image store unavailable') from exc

    @app.get('/images/{image_ref}')
    def image(image_ref: str, read_id: Annotated[int, Query(gt=0, le=2**63 - 1)]) -> Response:
        if not held.database.is_file():
            raise HTTPException(503, "ANPR image store unavailable")
        try:
            data = image_bytes(held.database, read_id, image_ref)
            return Response(data, media_type='image/png', headers={
                'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
            })
        except (KeyError, ImageUnavailable) as exc:
            raise HTTPException(404, 'Image unavailable for this ANPR read/reference') from exc
        except sqlite3.Error as exc:
            raise HTTPException(503, 'ANPR image store unavailable') from exc
