"""Offline synthetic challenges, not input hints; never called by the OCR pipeline."""

import io

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from sources.generator.plate_images import _glyph
from sources.generator.plates import Plate


def synthetic_scene(
    canon: str,
    *,
    style: str = "white",
    second: str | None = None,
    rotate: float = 0,
    blur: float = 0,
) -> bytes:
    def plate(text: str) -> Image.Image:
        Plate(text)
        bg, fg = {
            "white": ("#f0f0e8", "#151515"),
            "yellow": ("#edc629", "#171717"),
            "green": ("#126831", "#f8f5e0"),
            "rental": ("#181818", "#f5ce28"),
            "two-line": ("#efc630", "#181818"),
        }[style]
        two = style == "two-line"
        im = Image.new("RGB", (520, 230 if two else 115), bg)
        draw = ImageDraw.Draw(im)
        draw.rectangle((2, 2, im.width - 3, im.height - 3), outline=fg, width=2)
        draw.rectangle((8, 26, 30, 50), fill="#266cc4")
        draw.text((7, 60), "IND", fill=fg)
        for n, line in enumerate((text[:4], text[4:]) if two else (text,)):
            glyphs = [_glyph(c).crop((0, 0, _glyph(c).width, 68)) for c in line]
            mask = Image.new("L", (sum(g.width + 6 for g in glyphs), 68), 255)
            x = 0
            for g in glyphs:
                mask.paste(g, (x, 0))
                x += g.width + 6
            mask = mask.resize(
                (len(line) * 65 if two else 440, 70 if two else 65), Image.Resampling.LANCZOS
            )
            im.paste(fg, (52, 25 + n * 103), ImageOps.invert(mask))
        if rotate:
            im = im.rotate(
                rotate, resample=Image.Resampling.BICUBIC, expand=True, fillcolor="#4b4540"
            )
        return im.filter(ImageFilter.GaussianBlur(blur))

    scene = Image.new("RGB", (1000, 620), "#8d9288")
    d = ImageDraw.Draw(scene)
    d.rectangle((0, 380, 1000, 620), fill="#514b46")
    for x in (35, 530) if second else (235,):
        d.rounded_rectangle((x, 140, x + 440, 570), radius=40, fill="#45423d")
        d.rectangle((x + 70, 180, x + 370, 255), fill="#999c91")
        for y in range(300, 345, 8):
            d.line((x + 80, y, x + 360, y), fill="#232421", width=3)
    for text, x in ((canon, 70 if second else 320), (second, 565)):
        if text:
            p = plate(text)
            p.thumbnail((360, 180))
            scene.paste(p, (x, 390))
    out = io.BytesIO()
    scene.save(out, format="PNG")
    return out.getvalue()
