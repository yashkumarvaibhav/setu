#!/usr/bin/env python3
"""Offline validation-only Tesseract calibration, not the later OCR implementation.

Run PYTHONPATH=src uv run python tools/calibrate_plate_images.py --output <directory>.
Per-item truth/raw results stay offline in benchmarks, outside the shared image.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw
from PIL import __version__ as pillow_version

from sources.generator.part_b import _distance, generate_part_b
from sources.generator.plate_images import ARTWORK, LEVELS, VERSION, recipe, render_plate


def ocr(path: Path, mode: int) -> str:
    result = subprocess.run(
        ['tesseract', str(path), 'stdout', '-l', 'eng', '--psm', str(mode), '-c',
         'tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'],
        capture_output=True, text=True, timeout=10, check=True,
        env={**os.environ, 'OMP_THREAD_LIMIT': '1'},
    )
    return result.stdout.strip()


def hypotheses(raw: str) -> set[str]:
    # No expected-plate/prefix hint: every ten-character window is a hypothesis.
    text = re.sub('[^A-Z0-9]', '', raw.upper())
    return {text[i:i + 10] for i in range(max(0, len(text) - 9))}


def oracle_crop(data: bytes, read_id: int, level: str) -> Image.Image:
    im = Image.open(io.BytesIO(data))
    if recipe(read_id, level)['scene']:
        w = {'clean': 360, 'mild': 360, 'moderate': 310, 'hard': 250, 'severe': 155}[level]
        x, y = 480 - w // 2 + read_id % 23, 326 + read_id % 13
        # The known synthetic plate box is used ONLY for this explicitly oracle arm.
        im = im.crop((x + w * 42 // 640, y + w * 18 // 640,
                      x + w * 620 // 640, y + w * 118 // 640))
    else:
        im = im.crop((42, 18, 620, 118))
    # Fixed 3x upscale/padding, with no text-specific correction.
    im = im.resize((im.width * 3, im.height * 3), Image.Resampling.LANCZOS)
    padded = Image.new('L', (im.width + 32, im.height + 32), 255)
    padded.paste(im, (16, 16))
    return padded


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--per-level', type=int, default=30)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    selected = [e for e in generate_part_b().truth['entities'] if e['split'] == 'validation']
    selected.sort(key=lambda e: hashlib.sha256(e['id'].encode()).hexdigest())
    # The visible cornerstone is included; the rest use a fixed hash order.
    pinned = next(e for e in selected if e['fixture'] == 'FIXTURE_B_OCR_SUBSTITUTION')
    selected = ([pinned] + [e for e in selected if e != pinned])[:args.per_level]
    version = subprocess.check_output(['tesseract', '--version'], text=True).splitlines()[0]
    langs = subprocess.check_output(['tesseract', '--list-langs'], text=True)
    tessdir = Path(re.search(r'"([^"]+)"', langs)[1])
    samples = []
    contact = Image.new('RGB', (960, len(LEVELS) * 300), 'white')
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='setu-synthetic-calibration-') as tmp:
        for n, level in enumerate(LEVELS):
            for i, entity in enumerate(selected):
                read_id = next(r['key']['read_id'] for r in entity['records']
                               if r['source'] == 'anpr' and r['relation'] == 'plate_reads')
                truth = entity['clean']['plate']
                data = render_plate(truth, read_id, level=level)
                path = Path(tmp) / 'input.png'
                path.write_bytes(data)
                raw = {str(mode): ocr(path, mode) for mode in (6, 7, 11)}
                full = set().union(*(hypotheses(s) for s in raw.values()))
                oracle_crop(data, read_id, level).save(path)
                cropped_raw = ocr(path, 7)
                cropped = hypotheses(cropped_raw)
                samples.append({
                    'fixture': entity['fixture'], 'entity': entity['id'], 'read_id': read_id,
                    'truth': truth, 'level': level, 'recipe': recipe(read_id, level),
                    'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data),
                    'full_raw': raw, 'oracle_crop_raw': cropped_raw,
                    'full_exact': truth in full, 'oracle_crop_exact': truth in cropped,
                    'full_character_accuracy': 1 - min(
                        (_distance(truth, s) for s in full), default=10) / 10,
                    'oracle_crop_character_accuracy': 1 - min(
                        (_distance(truth, s) for s in cropped), default=10) / 10,
                })
                if i == 0:
                    im = Image.open(io.BytesIO(data))
                    im.thumbnail((940, 260))
                    contact.paste(im, (10, n * 300 + 30))
                    ImageDraw.Draw(contact).text((10, n * 300 + 8), level, fill='black')
            rows = [s for s in samples if s['level'] == level]
            print(level, 'full', sum(s['full_exact'] for s in rows), '/', len(rows),
                  'oracle crop', sum(s['oracle_crop_exact'] for s in rows), '/', len(rows),
                  flush=True)
    summary = {
        'generator_version': VERSION, 'pillow': pillow_version, 'engine': version,
        'eng_traineddata_sha256': hashlib.sha256(
            (tessdir / 'eng.traineddata').read_bytes()).hexdigest(),
        'artwork_sha256': hashlib.sha256(ARTWORK.read_bytes()).hexdigest(),
        'sample_unit': '30 fixed validation vehicles across five levels; no test use',
        'full_frame_protocol': 'psm 6,7,11 union; eng ASCII whitelist; no localisation/correction',
        'oracle_protocol': 'known synthetic box, 3x LANCZOS, 16px white pad, psm7',
        'whole_plate_metric': 'expected plate in all 10-character alphanumeric OCR windows',
        'seconds': round(time.perf_counter() - t0, 3),
        'levels': {},
    }
    for level in LEVELS:
        rows = [s for s in samples if s['level'] == level]
        summary['levels'][level] = {
            'n': len(rows), 'scenes': sum(s['recipe']['scene'] for s in rows),
            'full_exact': sum(s['full_exact'] for s in rows),
            'full_rate': statistics.mean(s['full_exact'] for s in rows),
            'oracle_crop_exact': sum(s['oracle_crop_exact'] for s in rows),
            'oracle_crop_rate': statistics.mean(s['oracle_crop_exact'] for s in rows),
            'full_character_accuracy': statistics.mean(s['full_character_accuracy'] for s in rows),
            'oracle_character_accuracy': statistics.mean(
                s['oracle_crop_character_accuracy'] for s in rows),
        }
    (args.output / 'raw.json').write_text(json.dumps(samples, indent=2) + '\n')
    (args.output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    contact.save(args.output / 'contact.png')


if __name__ == '__main__':
    main()
