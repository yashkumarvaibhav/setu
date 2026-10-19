#!/usr/bin/env python3
"""Generate reserved synthetic operator practice photos; never a real dataset."""

import io
from pathlib import Path

from PIL import Image

from ocr.variants import synthetic_scene
from sources.generator.plate_images import render_plate


def main():
    out = Path("docs/part-b/ocr-fixtures")
    out.mkdir(parents=True, exist_ok=True)
    for style in ("white", "yellow", "green", "rental", "two-line"):
        (out / f"{style}.png").write_bytes(synthetic_scene("ZZ0ABA0060", style=style))
    (out / "two-plates.png").write_bytes(synthetic_scene("ZZ0ABA0060", second="ZZ0ABA0061"))
    (out / "rotated-blurred.png").write_bytes(synthetic_scene("ZZ0ABA0060", rotate=9, blur=0.5))
    (out / "stored-900060.png").write_bytes(render_plate("ZZ0ABA0060", 900060))
    buf = io.BytesIO()
    Image.new("RGB", (800, 500), "grey").save(buf, format="PNG")
    (out / "no-plate.png").write_bytes(buf.getvalue())


if __name__ == "__main__":
    main()
