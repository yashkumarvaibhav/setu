"""Versioned synthetic Indian-style plates, independent of observed text.

Only installation/offline tooling calls this module. Fixed raster glyphs avoid host
fonts/FreeType. Pillow does all rendering; no SIMD OpenCV/host drawing primitives.
Seeded integer geometry, fixed PNG encoding and golden hashes pin cross-image output.
"""

from __future__ import annotations

import hashlib
import io
import json
from functools import lru_cache
from pathlib import Path
from typing import Literal, cast

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from .plates import Plate

VERSION = 'plate-image-v1'
LEVELS = ('clean', 'mild', 'moderate', 'hard', 'severe')
Level = Literal['clean', 'mild', 'moderate', 'hard', 'severe']
CHARS = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'
MAX_BYTES = 2 * 1024 * 1024
ARTWORK = Path(__file__).with_name('artwork') / 'glyphs.png'


def image_ref(read_id: int) -> str:
    return 'ap1_' + hashlib.sha256(f'{VERSION}:anpr:read:{read_id}'.encode()).hexdigest()[:40]


def level_for(read_id: int) -> str:
    # Visual degradation is unrelated to the corpus's recorded-string noise/cohort.
    if read_id == 900060:
        return 'clean'
    bucket = int(hashlib.sha256(f'visual:{read_id}'.encode()).hexdigest()[:8], 16) % 100
    return LEVELS[0 if bucket < 45 else 1 if bucket < 75 else 2 if bucket < 90
                  else 3 if bucket < 98 else 4]


@lru_cache(maxsize=36)
def _glyph(c: str) -> Image.Image:
    with Image.open(ARTWORK) as atlas:
        widths = json.loads(ARTWORK.with_name('advances.json').read_text())
        x = CHARS.index(c) * 96
        return cast(Image.Image, atlas.crop((x, 0, x + int(widths[c]), 84)))


def _plate(canon: str) -> Image.Image:
    Plate(canon)  # strict reserved synthetic block, never render a real registration
    plate = Image.new('L', (640, 136), 243)
    draw = ImageDraw.Draw(plate)
    draw.rounded_rectangle((3, 3, 636, 132), radius=9, fill=250, outline=30, width=3)
    # A physical registration plate silhouette: mounting bolts and a small IND strip.
    for x in (18, 621):
        draw.ellipse((x - 3, 13, x + 3, 19), fill=110, outline=45)
    draw.rectangle((19, 47, 24, 52), fill=80)
    # Small IND label uses the same shipped artwork, no system font.
    for n, c in enumerate('IND'):
        mask = ImageOps.invert(_glyph(c).resize((8, 13), Image.Resampling.LANCZOS))
        plate.paste(12, (12 + n * 8, 75), mask)
    widths = [int(_glyph(c).width) for c in canon]
    line = Image.new('L', (sum(widths) + 3 * 24, 84), 255)
    x = 0
    for n, c in enumerate(canon):
        line.paste(_glyph(c), (x, 0))
        x += widths[n] + (24 if n in (1, 3, 5) else 0)
    line = line.crop((0, 0, line.width, 68)).resize((548, 68), Image.Resampling.LANCZOS)
    plate.paste(12, (52, 34), ImageOps.invert(line))
    return plate


def recipe(read_id: int, level: str | None = None) -> dict[str, str | int | float | bool]:
    level = level or level_for(read_id)
    if level not in LEVELS:
        raise ValueError('Unknown visual degradation level')
    rank = LEVELS.index(level)
    # About a fifth of ordinary images, and every hard/severe one, is a full scene.
    scene = rank >= 3 or (rank > 0 and read_id % 5 == 0)
    return {
        'version': VERSION, 'level': level, 'scene': scene,
        'blur_radius': (0, .35, .65, 1.1, 1.8)[rank],
        'skew_pixels': (0, 4, 8, 14, 22)[rank],
        'perspective_inset': (0, 3, 8, 15, 23)[rank],
        'light_falloff': (0, 20, 45, 85, 125)[rank],
        'sample_width': (640, 580, 420, 260, 125)[rank],
    }


def render_plate(canon: str, read_id: int, *, level: str | None = None) -> bytes:
    settings = recipe(read_id, level)
    rank = LEVELS.index(str(settings['level']))
    im = _plate(canon)
    # QUAD maps output to the original quadrilateral: trapezoid + camera skew.
    skew, inset = int(settings['skew_pixels']), int(settings['perspective_inset'])
    if skew or inset:
        im = im.transform(im.size, Image.Transform.QUAD,
                          (-inset, -skew, inset, 136 + skew, 640 - inset, 136 - skew,
                           640 + inset, skew), Image.Resampling.BICUBIC, fillcolor=80)
    falloff = int(settings['light_falloff'])
    if falloff:
        # Integer shading avoids architecture-dependent random generators/floats.
        shade = Image.new('L', (640, 1))
        shade.putdata([falloff * abs(x - 130) // 640 for x in range(640)])
        im = ImageChops.subtract(im, shade.resize(im.size, Image.Resampling.NEAREST))
    if rank:
        width = int(settings['sample_width'])
        im = im.resize((width, max(10, width * 136 // 640)), Image.Resampling.BOX)
        im = im.resize((640, 136), Image.Resampling.BILINEAR)
        im = im.filter(ImageFilter.GaussianBlur(float(settings['blur_radius'])))
    if settings['scene']:
        scene = Image.new('L', (960, 540), 124)
        d = ImageDraw.Draw(scene)
        # Synthetic roadside/car front, with edges/grille/lamps competing with plate.
        d.rectangle((0, 0, 959, 170), fill=174)
        d.polygon(((0, 330), (960, 270), (960, 540), (0, 540)), fill=90)
        for x in (40, 850):
            d.rectangle((x, 25, x + 12, 265), fill=65)
        d.rounded_rectangle((145, 120, 825, 490), radius=60, fill=63, outline=40, width=4)
        d.polygon(((250, 130), (365, 63), (632, 63), (741, 130)), fill=55)
        d.polygon(((280, 125), (375, 75), (625, 75), (712, 125)), fill=115)
        for x in (195, 698):
            d.rounded_rectangle((x, 208, x + 90, 261), radius=15, fill=215, outline=95, width=4)
        d.rectangle((322, 216, 660, 285), fill=26)
        for y in range(223, 285, 10):
            d.line((328, y, 654, y), fill=87, width=3)
        d.rectangle((215, 439, 760, 457), fill=31)
        # Full-scene plate stays small; no crop coordinates in runtime provenance.
        w = (360, 360, 310, 250, 155)[rank]
        im = im.resize((w, w * 136 // 640), Image.Resampling.BILINEAR)
        scene.paste(im, (480 - w // 2 + read_id % 23, 326 + read_id % 13))
        im = scene
    out = io.BytesIO()
    im.save(out, format='PNG', compress_level=3, optimize=False)
    data = out.getvalue()
    assert len(data) <= MAX_BYTES
    return data


def seed_inputs() -> list[tuple[int, dict[str, object], str]]:
    """Independent offline answers + original native rows; no labels in served metadata."""
    from .build import generate_corpus
    from .part_b import generate_part_b

    baseline = generate_corpus()
    inputs = [(int(str(row['read_id'])), row, baseline.image_truth[int(str(row['read_id']))])
              for row in baseline.plate_reads]
    part_b = generate_part_b()
    native = {row['read_id']: row for row in part_b.datasets['anpr']['plate_reads']}
    for entity in part_b.truth['entities']:
        for record in entity['records']:
            if record['source'] == 'anpr' and record['relation'] == 'plate_reads':
                read_id = record['key']['read_id']
                inputs.append((read_id, native[read_id], entity['clean']['plate']))
    return inputs
