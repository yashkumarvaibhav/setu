"""The GUI process (`SETU-0038`, `§19`, `§19.6`).

This application is the shell every later screen inherits: brand-kit tokens,
both themes, skip-link, focus rings, and the shared components that keep
`§14.2` visible — empty and unavailable are different templates, not two
captions on one box.

It holds no database credential. When search and the 360 view land they will
call the mediator over HTTP (`ARCHITECTURE.md`); this module does not import
`mediator`, `sources`, or a driver.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

PACKAGE = Path(__file__).resolve().parent
STATIC = PACKAGE / "static"
TEMPLATES = PACKAGE / "templates"


def create_app() -> FastAPI:
    templates = Jinja2Templates(directory=str(TEMPLATES))
    app = FastAPI(
        title="Setu",
        description="Operator GUI. No database credentials; sources via the mediator.",
        version="1",
    )
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

    @app.get("/health")
    def health() -> JSONResponse:
        return JSONResponse({"status": "HEALTHY", "source_id": "gui"})

    @app.get("/")
    def home(request: Request) -> Response:
        return templates.TemplateResponse(
            request,
            "home.html",
            {"page": "search", "title": "Search — Setu"},
        )

    @app.get("/shell")
    def shell(request: Request) -> Response:
        return templates.TemplateResponse(
            request,
            "shell.html",
            {"page": "shell", "title": "Shell vocabulary — Setu"},
        )

    @app.get("/halt")
    def halt() -> None:
        os._exit(0)

    return app
