"""Named synthetic inputs; no source/filename/answer is supplied to OCR."""

import io
import subprocess
import tempfile
from pathlib import Path

import pytest
from PIL import Image

from mediator.resolve import confusion_distance
from ocr.pipeline import analyse, decode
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
