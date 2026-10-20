"""Named synthetic inputs; no source/filename/answer is supplied to OCR."""

import io
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from mediator.resolve import confusion_distance
from ocr.pipeline import _quad, analyse, decode
from ocr.variants import synthetic_scene
from sources.generator.plate_images import render_plate

TARGET = "ZZ0ABA0060"
OTHER = "ZZ0ABA0061"


@pytest.mark.parametrize("style", ["white", "yellow", "green", "rental", "two-line"])
def test_independent_plate_variants(style):
    result = analyse(synthetic_scene(TARGET, style=style))
    assert result.regions
    assert min(confusion_distance(TARGET, h.text) for h in result.hypotheses) <= 0.3, (
        result.model_dump()
    )
    assert result.elapsed_ms < 5000
    assert all(h.region_id and h.variant_id and h.words for h in result.hypotheses)


def test_full_scene_two_plates_and_manual_crop():
    data = synthetic_scene(TARGET, second=OTHER)
    result = analyse(data)
    assert len(result.regions) >= 2
    assert {TARGET, OTHER} <= {h.text for h in result.hypotheses}
    cropped = analyse(data, crop=(0.07, 390 / 620, 0.43, 470 / 620))
    assert cropped.manual_crop
    assert TARGET in {h.text for h in cropped.hypotheses}


def test_rotated_blurred_and_stored_image():
    for data in (
        synthetic_scene(TARGET, rotate=9, blur=0.5),
        render_plate(TARGET, 900060, level="hard"),
    ):
        result = analyse(data)
        assert TARGET in {h.text for h in result.hypotheses}, result.model_dump()


@pytest.mark.parametrize("degrees", [25, 35])
def test_steeply_tilted_plate_is_located_and_read(degrees):
    # The axis-aligned box of a 35-degree plate is squarer than any plate (about 1.25).
    result = analyse(synthetic_scene(TARGET, rotate=degrees))
    assert TARGET in {h.text for h in result.hypotheses}, result.model_dump()


def test_worker_budget_finishes_inside_the_parent_kill_window():
    from ocr.worker import FINISH_S, WALL_S, analysis_budget

    assert analysis_budget(0.0, 0.2, 4.0) == 4.0  # a fast start keeps the full budget
    # A 1.5 s import must not push analysis past the parent's 5 s kill, which keeps nothing.
    assert analysis_budget(0.0, 1.5, 4.0) == pytest.approx(WALL_S - FINISH_S - 1.5)
    assert analysis_budget(0.0, 6.0, 4.0) == 0.0


@pytest.mark.parametrize("degrees", [0, 10, 35, 45, 60])
def test_quad_starts_on_the_long_top_edge_at_any_tilt(degrees):
    corners = cv2.boxPoints(((500, 400), (360, 80), -degrees))
    for shift in range(4):
        q = _quad(np.roll(corners, shift, axis=0))
        assert len({tuple(p) for p in q.round(1).tolist()}) == 4
        top, side = q[1] - q[0], q[3] - q[0]
        assert np.linalg.norm(top) == pytest.approx(360, abs=1)
        assert np.linalg.norm(side) == pytest.approx(80, abs=1)
        assert top[0] > 0 and side[1] > 0  # left to right, then downwards


def test_no_plate_decode_and_limits():
    out = io.BytesIO()
    Image.new("RGB", (800, 500), "grey").save(out, format="PNG")
    result = analyse(out.getvalue())
    assert result.state == "no_region" and not result.hypotheses
    with pytest.raises(ValueError, match="JPEG or PNG"):
        decode(b"not an image")
    with pytest.raises(ValueError, match="10 MiB"):
        decode(b"x" * (10 * 1024 * 1024 + 1))
    for crop in ((0, 0, 0, 1), (-0.1, 0, 1, 1), (0, 0, 1.1, 1)):
        with pytest.raises(ValueError, match="crop"):
            analyse(out.getvalue(), crop=crop)


def test_timeout_cleans_private_files(monkeypatch):
    seen = []

    def timeout(args, **kwargs):
        path = Path(args[1])
        seen.append(path.parent)
        assert path.parent.stat().st_mode & 0o777 == 0o700
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setattr(tempfile, "tempdir", tmp)
        result = analyse(render_plate(TARGET, 900060))
        assert result.budget_hit and result.state == "budget"
        assert seen and not list(Path(tmp).iterdir())


def test_worker_reorients_strips_metadata_and_returns_no_paths():
    from ocr.service import run_image

    data = render_plate(TARGET, 900060)
    result = run_image(data)
    assert result.hypotheses and result.preview_base64 and result.elapsed_ms < 5200
    assert "/tmp/" not in result.model_dump_json()
    with pytest.raises(ValueError, match="JPEG or PNG"):
        run_image(b"not an image")


def test_exif_orientation_metadata_and_pixel_limit():
    im = Image.new("RGB", (100, 50), "white")
    exif = im.getexif()
    exif[274] = 6
    exif[315] = "synthetic metadata must disappear"
    out = io.BytesIO()
    im.save(out, format="JPEG", exif=exif)
    decoded = decode(out.getvalue())
    assert decoded.size == (50, 100) and not decoded.info and not decoded.getexif()
    out = io.BytesIO()
    Image.new("1", (5000, 4001)).save(out, format="PNG")
    with pytest.raises(ValueError, match="20 million"):
        decode(out.getvalue())


def test_worker_timeout_kills_group_and_parent_cleans(monkeypatch):
    import ocr.service as service

    seen = []

    class Stalled:
        pid = 123456789
        returncode = None

        def communicate(self, data=None, timeout=None):
            if timeout:
                raise subprocess.TimeoutExpired("synthetic worker", timeout)
            return b"", b""

    def start(args, **kwargs):
        path = Path(args[3])
        seen.append(path)
        assert path.stat().st_mode & 0o777 == 0o700
        (path / "synthetic-leftover.png").write_bytes(b"synthetic")
        return Stalled()

    killed = []
    monkeypatch.setattr(service.subprocess, "Popen", start)
    monkeypatch.setattr(service.os, "killpg", lambda pid, sig: killed.append(pid))
    result = service.run_image(b"synthetic pixels")
    assert result.budget_hit and killed == [123456789]
    assert all(not p.exists() for p in seen)


def test_soft_plate_shape_order_keeps_unusual_reads_unchanged():
    from ocr.models import Hypothesis, Word
    from ocr.pipeline import order_hypotheses

    def item(text, ident):
        return Hypothesis(
            id=ident,
            region_id="r1",
            variant_id="lines-grey-7",
            text=text,
            raw_text=text,
            confidence=0,
            words=(Word(text=text, confidence=0, box=(0, 0, 10, 5), line=(1, 1, 1)),),
            variant_size=(20, 10),
            transform_chain=("test",),
        )

    reads = [
        item("ZZOABA0060", "h1"),
        item("ZZOABA0060", "h2"),
        item("ZZ0ABA0060", "h3"),
        item("22BH1234AA", "h4"),
    ]
    result = order_hypotheses(reads)
    assert result[0].text == "ZZ0ABA0060"
    assert {h.id: h.text for h in result} == {h.id: h.text for h in reads}
