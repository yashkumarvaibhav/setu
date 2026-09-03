"""`python -m src.sources.insurance` loads this source only (`SETU-0007`)."""

from __future__ import annotations

import sys
from pathlib import Path

# `python -m src.sources.insurance` puts `app/` on sys.path, not `src/`.
_SRC = Path(__file__).resolve().parents[2]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from sources.insurance.load import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
