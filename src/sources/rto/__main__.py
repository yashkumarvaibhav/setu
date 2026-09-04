"""`python -m src.sources.rto` loads this source only (`SETU-0008`)."""

from __future__ import annotations

import sys
from pathlib import Path

# `python -m src.sources.rto` puts `app/` on sys.path, not `src/`.
_SRC = Path(__file__).resolve().parents[2]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from sources.rto.load import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
