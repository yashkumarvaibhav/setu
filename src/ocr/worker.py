"""Private subprocess entry; no image/identifier/exception details are logged."""

from __future__ import annotations

import json
import resource
import sys
import tempfile

from ocr.models import MAX_BYTES
from ocr.pipeline import analyse


def main() -> None:
    tempfile.tempdir = sys.argv[1]
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (16 * 1024 * 1024, 16 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
    try:
        data = sys.stdin.buffer.read(MAX_BYTES + 1)
        raw_crop = json.loads(sys.argv[2])
        result = analyse(data, crop=tuple(raw_crop) if raw_crop else None, preview=True)
        print(result.model_dump_json())
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
    except Exception:
        print(json.dumps({"error": "Local OCR failed; crop or try another JPEG or PNG"}))


if __name__ == "__main__":
    main()
