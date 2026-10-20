"""Private subprocess entry; no image/identifier/exception details are logged."""

from __future__ import annotations

import json
import resource
import sys
import tempfile
import time

# The parent (`ocr.service`) kills this process 5 s after starting it and keeps nothing.
# Importing pydantic models and OpenCV alone takes about 1.5 s on a laptop, so a 4 s
# analysis budget counted from inside `analyse` overran that window and a slow image lost
# every read. Count from here and leave time for the preview and the JSON reply.
STARTED = time.monotonic()
WALL_S = 5.0
FINISH_S = 0.6  # interpreter start before STARTED, preview encoding and output


def analysis_budget(started: float, now: float, budget_s: float) -> float:
    return max(0.0, min(budget_s, WALL_S - FINISH_S - (now - started)))


def main() -> None:
    from ocr.models import BUDGET_S, MAX_BYTES
    from ocr.pipeline import analyse

    tempfile.tempdir = sys.argv[1]
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (16 * 1024 * 1024, 16 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
    try:
        data = sys.stdin.buffer.read(MAX_BYTES + 1)
        raw_crop = json.loads(sys.argv[2])
        result = analyse(
            data,
            crop=tuple(raw_crop) if raw_crop else None,
            budget_s=analysis_budget(STARTED, time.monotonic(), BUDGET_S),
            preview=True,
        )
        print(result.model_dump_json())
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
    except Exception:
        print(json.dumps({"error": "Local OCR failed; crop or try another JPEG or PNG"}))


if __name__ == "__main__":
    main()
