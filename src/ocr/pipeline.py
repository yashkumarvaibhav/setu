"""Bounded contours, perspective deskew, text lines and deterministic OCR variants.

No plate truth/registry values enter this module. All bytes/TSV files are private and
request-local. The HTTP entry runs this in a killable worker with an outer deadline.
"""

from __future__ import annotations

import base64
import csv
import io
import os
import re
import subprocess
import tempfile
import time
import warnings
from collections import Counter
from pathlib import Path
from typing import Any, cast

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from ocr.models import (
    BUDGET_S,
    MAX_BYTES,
    MAX_CALLS,
    MAX_PIXELS,
    MAX_REGIONS,
    Hypothesis,
    OcrResult,
    Region,
    Word,
)

Array = np.ndarray[Any, Any]
WHITELIST = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def decode(data: bytes) -> Image.Image:
    if len(data) > MAX_BYTES:
        raise ValueError("Image exceeds 10 MiB")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as im:
                if im.format not in ("JPEG", "PNG"):
                    raise ValueError("Decode a JPEG or PNG image")
                if im.width * im.height > MAX_PIXELS:
                    raise ValueError("Image exceeds 20 million decoded pixels")
                im.load()
                # A new pixel buffer deliberately carries no EXIF/ICC/text metadata.
                oriented = ImageOps.exif_transpose(im).convert("RGB")
                return Image.frombytes("RGB", oriented.size, oriented.tobytes())
    except (
        UnidentifiedImageError,
        OSError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise ValueError("Cannot decode JPEG or PNG within pixel limits") from exc


def _quad(points: Array) -> Array:
    """Corners as top-left, top-right, bottom-right, bottom-left of the plate's text.

    Ordering by x+y and y-x collapses two corners at 45 degrees and picks a short edge
    as the top beyond it, which warped a tilted plate sideways. Walk the corners
    clockwise instead and start on the long edge that runs left to right.
    """
    points = points.reshape(4, 2).astype(np.float32)
    centre = points.mean(axis=0)
    clockwise = points[np.argsort(np.arctan2(points[:, 1] - centre[1], points[:, 0] - centre[0]))]
    edges = [float(np.linalg.norm(clockwise[(i + 1) % 4] - clockwise[i])) for i in range(4)]
    longest = max(edges)
    starts = [
        i for i in range(4) if edges[i] >= 0.999 * longest or edges[i] >= 1.15 * edges[(i + 1) % 4]
    ]
    rightward = [i for i in starts if clockwise[(i + 1) % 4][0] > clockwise[i][0]]
    pool = rightward or starts
    # Of the left-to-right long edges, the plate's top one has the smaller mean y.
    start = min(pool, key=lambda i: (float(clockwise[i][1] + clockwise[(i + 1) % 4][1]), i))
    return np.roll(clockwise, -start, axis=0)


def _warp(rgb: Array, q: Array) -> Array:
    q = _quad(q)
    w = int(max(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[3])))
    h = int(max(np.linalg.norm(q[3] - q[0]), np.linalg.norm(q[2] - q[1])))
    w, h = max(w, 8), max(h, 8)
    matrix = cv2.getPerspectiveTransform(
        q, np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    )
    return cv2.warpPerspective(rgb, matrix, (w, h), borderMode=cv2.BORDER_REPLICATE)


def locate(rgb: Array, manual: bool = False) -> tuple[list[tuple[Region, Array]], bool]:
    h, w = rgb.shape[:2]
    if manual:
        q = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
        return [
            (
                Region(
                    id="r1",
                    box=(0, 0, w, h),
                    quad=tuple(map(tuple, q.tolist())),
                    method="operator crop",
                    score=1,
                ),
                rgb,
            )
        ], False
    grey = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    masks = [
        cv2.threshold(grey, 155, 255, cv2.THRESH_BINARY)[1],
        cv2.inRange(hsv, np.array((15, 60, 40)), np.array((100, 255, 255))),
        cv2.threshold(grey, 65, 255, cv2.THRESH_BINARY_INV)[1],
    ]
    edges = cv2.Canny(grey, 60, 160)
    masks.append(cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((5, 15), np.uint8)))
    candidates = []
    for kind, mask in enumerate(masks):
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, bw, bh = cv2.boundingRect(contour)
            ratio, area = bw / max(bh, 1), bw * bh
            # Cheap rejections first: grainy photos yield thousands of tiny contours.
            if area < w * h * 0.001 or bh < 18:
                continue
            shaped = 1.3 <= ratio <= 7.5 and bw >= 65
            if not shaped and bw >= 18:
                # A tilted plate's axis-aligned box is squarer than the plate (about 1.25
                # at 35 degrees), so measure the rotated rectangle before rejecting it.
                # Only near-perfect rectangles qualify: a tilted plate fills about 0.98 of
                # it, while noise blobs this admits fill about 0.5 and cost a warp each.
                side_a, side_b = cv2.minAreaRect(contour)[1]
                long, short = max(side_a, side_b), min(side_a, side_b)
                shaped = (
                    1.3 <= long / max(short, 1) <= 7.5
                    and long >= 65
                    and short >= 18
                    and cv2.contourArea(contour) >= 0.8 * long * short
                )
            if not shaped:
                continue
            if area > w * h * 0.85 and w / h < 2:
                continue
            rect = cv2.minAreaRect(contour)
            rw, rh = rect[1]
            rectangularity = cv2.contourArea(contour) / max(rw * rh, 1)
            if rectangularity < 0.4:
                continue
            approx = cv2.approxPolyDP(contour, 0.025 * cv2.arcLength(contour, True), True)
            q = _quad(approx if len(approx) == 4 else cv2.boxPoints(rect))
            roi = _warp(rgb, q)
            g: Array = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY)
            contrast = float(np.std(g))
            if contrast < 20:
                continue
            # Count plausible glyph components, independent of spelling or jurisdiction.
            binary: Array = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
            if np.mean(binary) < 127:
                binary = 255 - binary
            _, _, stats, _ = cv2.connectedComponentsWithStats(255 - binary)
            chars = sum(
                0.22 * roi.shape[0] < sh < 0.92 * roi.shape[0] and 1 < sw < 0.22 * roi.shape[1]
                for _, _, sw, sh, _ in stats[1:]
            )
            score = min(chars, 12) * 2 + rectangularity + contrast / 100 + (2 if kind < 2 else 0)
            if chars < 3:
                continue
            candidates.append((score, x, y, bw, bh, q, roi, kind))
    candidates.sort(key=lambda c: (-c[0], c[1], c[2]))
    chosen: list[tuple[Region, Array]] = []
    truncated = False
    for score, x, y, bw, bh, q, roi, kind in candidates:

        def overlaps(region: Region, x: int = x, y: int = y, bw: int = bw, bh: int = bh) -> bool:
            a, b, c, d = region.box
            intersection = max(0, min(x + bw, a + c) - max(x, a)) * max(
                0, min(y + bh, b + d) - max(y, b)
            )
            return intersection / min(bw * bh, c * d) > 0.5

        if any(overlaps(r) for r, _ in chosen):
            continue
        if len(chosen) == MAX_REGIONS:
            truncated = True
            continue
        region = Region(
            id=f"r{len(chosen) + 1}",
            box=(x, y, bw, bh),
            quad=tuple(map(tuple, q.tolist())),
            method=f"contour-{kind}",
            score=score,
        )
        chosen.append((region, roi))
    return chosen, truncated


def variants(rgb: Array) -> list[tuple[str, Array, int]]:
    g: Array = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    # Remove the frame, then identify text-sized components; tiny IND/hologram is excluded.
    h, w = g.shape
    g = g[max(1, int(h * 0.07)) : int(h * 0.93), max(1, int(w * 0.025)) : int(w * 0.975)]
    scale = min(4, max(1, 900 / g.shape[1]))
    g = cv2.resize(g, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    binary: Array = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    if np.mean(binary) < 127:
        g, binary = 255 - g, 255 - binary
    n, _, stats, _ = cv2.connectedComponentsWithStats(255 - binary)
    gh, gw = g.shape
    comps = [
        (x, y, cw, ch)
        for x, y, cw, ch, _ in stats[1:n]
        if 0.19 * gh < ch < 0.94 * gh and 2 <= cw < 0.24 * gw and cw / ch < 2.5
    ]
    lines: list[list[tuple[int, int, int, int]]] = []
    for c in sorted(comps, key=lambda c: c[1] + c[3] / 2):
        center = c[1] + c[3] / 2
        if lines and abs(center - np.mean([v[1] + v[3] / 2 for v in lines[-1]])) < c[3] * 0.6:
            lines[-1].append(c)
        else:
            lines.append([c])
    lines = [line for line in lines if len(line) >= 3]
    if 1 <= len(lines) <= 2:
        crops: list[Array] = []
        for line in lines:
            x = max(0, min(c[0] for c in line) - 3)
            y = max(0, min(c[1] for c in line) - 4)
            right = min(gw, max(c[0] + c[2] for c in line) + 3)
            bottom = min(gh, max(c[1] + c[3] for c in line) + 4)
            crops.append(g[y:bottom, x:right])
        # Two-line reading order is top then bottom; lay lines side by side for PSM7.
        sh = max(c.shape[0] for c in crops)
        crops = [cv2.resize(c, (int(c.shape[1] * sh / c.shape[0]), sh)) for c in crops]
        strip = np.full((sh, sum(c.shape[1] for c in crops) + 20 * (len(crops) - 1)), 255, np.uint8)
        x = 0
        for piece in crops:
            strip[:, x : x + piece.shape[1]] = piece
            x += piece.shape[1] + 20
    else:
        strip = g

    def pad(a: Array) -> Array:
        return cv2.copyMakeBorder(a, 16, 16, 16, 16, cv2.BORDER_CONSTANT, value=255)

    otsu = cv2.threshold(strip, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    adaptive = cv2.adaptiveThreshold(
        strip, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 9
    )
    return [
        ("lines-grey-7", pad(strip), 7),
        ("lines-otsu-7", pad(otsu), 7),
        ("lines-adaptive-7", pad(adaptive), 7),
        ("plate-grey-6", pad(g), 6),
        ("lines-grey-13", pad(strip), 13),
        ("plate-otsu-11", pad(binary), 11),
    ]


def _words(tsv: str) -> tuple[Word, ...]:
    result = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        try:
            if row["level"] != "5" or not row["text"].strip():
                continue
            result.append(
                Word(
                    text=row["text"],
                    confidence=float(row["conf"]),
                    box=cast(
                        tuple[int, int, int, int],
                        tuple(int(row[k]) for k in ("left", "top", "width", "height")),
                    ),
                    line=cast(
                        tuple[int, int, int],
                        tuple(int(row[k]) for k in ("block_num", "par_num", "line_num")),
                    ),
                )
            )
        except (KeyError, ValueError, TypeError):
            continue
    return tuple(result)


def analyse(
    data: bytes,
    *,
    crop: tuple[float, float, float, float] | None = None,
    budget_s: float = BUDGET_S,
    preview: bool = False,
) -> OcrResult:
    started = time.monotonic()
    deadline = started + min(BUDGET_S, max(0, budget_s))
    cv2.setNumThreads(1)
    im = decode(data)
    original_w, original_h = im.size
    offset_x = offset_y = 0
    if crop is not None:
        left, top, right, bottom = crop
        if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
            raise ValueError("Invalid normalized crop rectangle")
        offset_x, offset_y = int(left * im.width), int(top * im.height)
        im = im.crop((offset_x, offset_y, int(right * im.width), int(bottom * im.height)))
        if min(im.size) < 8:
            raise ValueError("Invalid crop: select at least 8 pixels on each side")
    scale = min(1, 1600 / max(im.size))
    working = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))))
    regions, truncated = locate(np.array(working), crop is not None)
    regions = [
        (
            r.model_copy(
                update={
                    "box": (
                        int(r.box[0] / scale) + offset_x,
                        int(r.box[1] / scale) + offset_y,
                        int(r.box[2] / scale),
                        int(r.box[3] / scale),
                    ),
                    "quad": tuple((x / scale + offset_x, y / scale + offset_y) for x, y in r.quad),
                }
            ),
            a,
        )
        for r, a in regions
    ]
    hypotheses: list[Hypothesis] = []
    calls = 0
    budget = False
    engine_error = False
    with tempfile.TemporaryDirectory(prefix="setu-ocr-") as tmp:
        path = Path(tmp) / "pixels.png"
        jobs = [(r, variants(a)) for r, a in regions]
        # A nearly full-frame plate also gets the untouched sampling grid. Deskew /
        # resampling can turn a clean 0 into O; this arm preserves that evidence.
        if crop is None and len(jobs) == 1:
            region, choices = jobs[0]
            if region.box[2] * region.box[3] > original_w * original_h * 0.7:
                native = cv2.cvtColor(np.array(working), cv2.COLOR_RGB2GRAY)
                choices[-1] = ("native-frame-7", native, 7)
        # Round robin: each region receives its first variant before extra variants.
        for index in range(6):
            for region, choices in jobs:
                if time.monotonic() >= deadline or calls >= MAX_CALLS:
                    budget = True
                    break
                variant_id, pixels, psm = choices[index]
                Image.fromarray(pixels).save(path)
                try:
                    calls += 1
                    proc = subprocess.run(
                        [
                            "tesseract",
                            str(path),
                            "stdout",
                            "-l",
                            "eng",
                            "--psm",
                            str(psm),
                            "-c",
                            f"tessedit_char_whitelist={WHITELIST}",
                            "tsv",
                        ],
                        capture_output=True,
                        text=True,
                        check=True,
                        timeout=max(0.001, min(0.8, deadline - time.monotonic())),
                        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
                    )
                    words = _words(proc.stdout)
                except subprocess.TimeoutExpired:
                    budget = True
                    continue
                except (subprocess.CalledProcessError, OSError):
                    engine_error = True
                    continue
                raw = " ".join(w.text for w in words)
                text = "".join(c for c in raw.upper() if c in WHITELIST)
                # IND is a plate marker, not registration text. No jurisdiction correction.
                if text.startswith("IND"):
                    text = text[3:]
                if 4 <= len(text) <= 16:
                    confidence = sum(w.confidence * len(w.text) for w in words) / sum(
                        len(w.text) for w in words
                    )
                    hypotheses.append(
                        Hypothesis(
                            id=f"h{len(hypotheses) + 1}",
                            region_id=region.id,
                            variant_id=variant_id,
                            text=text,
                            raw_text=raw,
                            confidence=confidence,
                            words=words,
                            variant_size=(pixels.shape[1], pixels.shape[0]),
                            transform_chain=(
                                "EXIF reorientation",
                                region.method,
                                "perspective deskew",
                                "polarity normalization",
                                "upscale",
                                variant_id,
                                "Tesseract eng TSV",
                                "uppercase ASCII alphanumeric",
                                "remove leading IND marker",
                            ),
                        )
                    )
            if budget and time.monotonic() >= deadline:
                break
    # Stable, published heuristic ordering; confidence is not a probability.
    hypotheses = order_hypotheses(hypotheses)
    encoded = ""
    if preview:
        clean = decode(data)
        clean.thumbnail((1600, 1600))
        out = io.BytesIO()
        clean.save(out, format="JPEG", quality=85)
        encoded = base64.b64encode(out.getvalue()).decode()
    return OcrResult(
        state="budget"
        if budget
        else "engine_error"
        if engine_error
        else "ok"
        if hypotheses
        else "no_text"
        if regions
        else "no_region",
        width=original_w,
        height=original_h,
        regions=tuple(r for r, _ in regions),
        hypotheses=tuple(hypotheses),
        manual_crop=crop is not None,
        budget_hit=budget,
        truncations=("region cap: 3",) if truncated else (),
        elapsed_ms=(time.monotonic() - started) * 1000,
        calls=calls,
        preview_base64=encoded,
    )


def order_hypotheses(hypotheses: list[Hypothesis]) -> list[Hypothesis]:
    """Soft common plate shape, then region-local votes and engine confidence.

    This never corrects, drops or validates a read. Other layouts (including BH,
    damaged prefixes, short plates) remain selectable and searchable unchanged.
    """
    votes = Counter((h.region_id, h.text) for h in hypotheses)
    return sorted(
        hypotheses,
        key=lambda h: (
            -bool(re.fullmatch(r"[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{4}", h.text)),
            -votes[h.region_id, h.text],
            -h.confidence,
            h.region_id,
            h.variant_id,
            h.text,
        ),
    )
