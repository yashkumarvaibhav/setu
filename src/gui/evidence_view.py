"""`/match/evidence`: why the live search uses its matching method (SETU-0068).

Renders docs/part-b/match-evidence.json, a summary that tools/match_benchmark.py publishes
from the offline results. This module never reads the offline label directory.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.templating import Jinja2Templates

SUMMARY = Path("docs/part-b/match-evidence.json")


def install(app: FastAPI, templates: Jinja2Templates, root: Path) -> None:
    def load() -> dict[str, Any] | None:
        try:
            value = json.loads((root / SUMMARY).read_text())
        except (OSError, ValueError):
            return None
        return value if isinstance(value, dict) else None

    @app.get("/match/evidence")
    def evidence(request: Request) -> Response:
        summary = load()
        response = templates.TemplateResponse(
            request,
            "match_evidence.html",
            {"title": "Matching evidence — Setu", "page": "evidence", "e": summary},
            status_code=200 if summary else 503,
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/match/evidence.json")
    def evidence_json() -> Response:
        summary = load()
        if summary is None:
            return JSONResponse({"detail": "Benchmark evidence is not published"}, 503)
        return JSONResponse(summary, headers={"Cache-Control": "no-store"})
