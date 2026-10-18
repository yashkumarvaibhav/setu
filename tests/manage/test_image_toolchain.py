"""The shared image carries the approved offline OCR tools (SETU-0061)."""

import tomllib
from pathlib import Path

APP = Path(__file__).resolve().parents[2]


def test_approved_image_dependencies_are_exactly_locked() -> None:
    project = tomllib.loads((APP / 'pyproject.toml').read_text())
    deps = project['project']['dependencies']
    assert any(d.startswith('pillow==') for d in deps)
    assert any(d.startswith('opencv-python-headless==') for d in deps)
    assert not any('pytesseract' in d for d in deps)
    docker = (APP / 'Dockerfile').read_text()
    assert 'tesseract-ocr=' in docker
    assert 'tesseract-ocr-eng=' in docker
    assert 'tesseract-ocr-osd=' in docker


def test_approved_packages_import_without_extra_python_ocr_package() -> None:
    import cv2
    from PIL import Image

    assert cv2.cvtColor(__import__('numpy').zeros((2, 2, 3), dtype='uint8'),
                        cv2.COLOR_BGR2GRAY).shape == (2, 2)
    assert Image.new('RGB', (32, 16), 'white').size == (32, 16)
