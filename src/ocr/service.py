"""Killable local OCR worker; parent owns temporary files even after a hard timeout."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ocr.models import MAX_BYTES, OcrResult


def run_image(data: bytes, crop: tuple[float, float, float, float] | None = None) -> OcrResult:
    if len(data) > MAX_BYTES:
        raise ValueError("Image exceeds 10 MiB")
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="setu-ocr-request-") as scratch:
        env = {
            **os.environ,
            "OMP_THREAD_LIMIT": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
        }
        proc = subprocess.Popen(
            [sys.executable, "-m", "ocr.worker", scratch, json.dumps(crop)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            start_new_session=True,
        )
        try:
            output, _ = proc.communicate(data, timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            return OcrResult(
                state="budget",
                width=0,
                height=0,
                budget_hit=True,
                truncations=("worker wall-clock budget: 5 seconds",),
                elapsed_ms=(time.monotonic() - started) * 1000,
            )
        if proc.returncode != 0:
            raise ValueError("Local OCR worker failed; crop or try a smaller image")
        payload = json.loads(output)
        if "error" in payload:
            raise ValueError(payload["error"])
        return OcrResult.model_validate(payload).model_copy(
            update={"elapsed_ms": (time.monotonic() - started) * 1000}
        )
