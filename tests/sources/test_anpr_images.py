"""Synthetic evidence binds to a read, never its later edited OCR text (SETU-0061)."""

import hashlib
import io
from pathlib import Path

import pytest
from PIL import Image

from common.records import PlateEdit
from sources.anpr.edit import migrate, patch, read
from sources.anpr.images import ImageUnavailable, attach_image, image_bytes, image_info
from sources.anpr.schema import apply_schema
from sources.anpr.store import connect
from sources.generator.plate_images import LEVELS, image_ref, render_plate

TRUTH = 'ZZ0ABA0060'


def test_all_levels_are_repeatable_real_pngs_with_opaque_names() -> None:
    hashes = set()
    for level in LEVELS:
        first = render_plate(TRUTH, 900060, level=level)
        assert first == render_plate(TRUTH, 900060, level=level)
        decoded = Image.open(io.BytesIO(first))
        assert decoded.format == 'PNG' and decoded.width <= 960 and decoded.height <= 540
        assert not decoded.info
        hashes.add(hashlib.sha256(first).hexdigest())
    assert len(hashes) == len(LEVELS)
    assert TRUTH not in image_ref(900060) and image_ref(900060) != image_ref(900061)
    with pytest.raises(ValueError):
        render_plate('DL8CAB1234', 1)


def seeded(path: Path) -> None:
    with connect(path) as conn:
        apply_schema(conn)
        conn.execute("INSERT INTO cameras(camera_id) VALUES ('SYNTHETIC')")
        for key in (900060, 900061):
            conn.execute(
                "INSERT INTO plate_reads VALUES (?, 'ZZOABA006O', .71, 'SYNTHETIC',"
                "'2026-09-03T12:00:00Z', 1, 45, NULL)", (key,)
            )
    migrate(path)


def test_edit_restart_and_delete_never_rewrite_or_reassociate_evidence(tmp_path: Path) -> None:
    db = tmp_path / 'anpr.sqlite'
    seeded(db)
    with connect(db) as conn:
        attach_image(conn, db, 900060, TRUTH, level='clean')
    info = image_info(db, 900060)
    original = image_bytes(db, 900060, info.image_ref)
    assert info.source_id == 'anpr' and info.sha256 == hashlib.sha256(original).hexdigest()
    patch(db, 900060, PlateEdit(expected_hash=read(db, 900060).content_hash,
                               plate_text='ZZ0ABA0061', reason='synthetic edit'))
    assert image_bytes(db, 900060, info.image_ref) == original
    with connect(db) as conn:
        # A second attachment cannot swap an existing immutable image.
        with pytest.raises(ValueError):
            attach_image(conn, db, 900060, 'ZZ0ABA0061', level='clean')
        # Pointing another read at a known valid image is not enough.
        conn.execute('UPDATE plate_reads SET image_ref=? WHERE read_id=900061', (info.image_ref,))
    with pytest.raises(ImageUnavailable):
        image_bytes(db, 900061, info.image_ref)
    with connect(db) as conn:
        conn.execute('DELETE FROM plate_reads WHERE read_id=900060')
        conn.execute("INSERT INTO plate_reads VALUES (900060, 'ZZ0ABA0061', .7, 'SYNTHETIC',"
                     "'2026-10-19T00:00:00Z', 1, 45, ?)", (info.image_ref,))
    with pytest.raises(ImageUnavailable):
        image_bytes(db, 900060, info.image_ref)


@pytest.mark.parametrize('bad', ['../anpr.sqlite', '%2e%2e%2f.env', '/etc/passwd', 'x' * 1000])
def test_bounded_pathless_reads_and_missing_evidence(tmp_path: Path, bad: str) -> None:
    db = tmp_path / 'anpr.sqlite'
    seeded(db)
    assert image_info(db, 900060).state == 'unavailable'
    with pytest.raises(ImageUnavailable):
        image_bytes(db, 900060, bad)


def test_tampered_content_and_symlinks_are_rejected(tmp_path: Path) -> None:
    db = tmp_path / 'anpr.sqlite'
    seeded(db)
    with connect(db) as conn:
        attach_image(conn, db, 900060, TRUTH, level='clean')
    info = image_info(db, 900060)
    asset = db.parent / 'anpr-assets' / (info.image_ref + '.png')
    asset.write_bytes(b'not the evidence')
    with pytest.raises(ImageUnavailable):
        image_bytes(db, 900060, info.image_ref)
    asset.unlink()
    other = tmp_path / 'private'
    other.write_bytes(b'private')
    asset.symlink_to(other)
    with pytest.raises(ImageUnavailable):
        image_bytes(db, 900060, info.image_ref)


def test_startup_only_reconstructs_exact_seed_rows_then_preserves_missing_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sources.anpr.images import initialize_images
    from sources.generator import plate_images

    db = tmp_path / 'anpr.sqlite'
    seeded(db)
    with connect(db) as conn:
        expected = dict(conn.execute('SELECT * FROM plate_reads WHERE read_id=900060').fetchone())
    # An independent seed answer, not the damaged plate_text, supplies the pixels.
    monkeypatch.setattr(plate_images, 'seed_inputs', lambda: [(900060, expected, TRUTH)])
    assert initialize_images(db) == 1
    info = image_info(db, 900060)
    assert image_bytes(db, 900060, info.image_ref) == render_plate(TRUTH, 900060)
    assert image_info(db, 900061).state == 'unavailable'
    (db.parent / 'anpr-assets' / (info.image_ref + '.png')).unlink()
    assert initialize_images(db) == 0
    assert image_info(db, 900060).state == 'unavailable'
    # Force applies only to NEW reconstructible rows, never repairs original evidence.
    assert initialize_images(db, force=True) == 0


def test_edited_legacy_row_is_never_given_a_fabricated_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sources.anpr.images import initialize_images
    from sources.generator import plate_images

    db = tmp_path / 'anpr.sqlite'
    seeded(db)
    with connect(db) as conn:
        expected = dict(conn.execute('SELECT * FROM plate_reads WHERE read_id=900060').fetchone())
        conn.execute("UPDATE plate_reads SET plate_text='EDITED' WHERE read_id=900060")
    monkeypatch.setattr(plate_images, 'seed_inputs', lambda: [(900060, expected, TRUTH)])
    assert initialize_images(db) == 0
    assert image_info(db, 900060).state == 'unavailable'


def test_fixed_artwork_and_encoded_images_match_the_shared_image_goldens() -> None:
    from sources.generator.plate_images import ARTWORK

    assert hashlib.sha256(ARTWORK.read_bytes()).hexdigest() == (
        '5c11fe89993d4aae7a974167ac4c041ce7051f0eb950d47747cabeda7485e246')
    assert hashlib.sha256(ARTWORK.with_name('advances.json').read_bytes()).hexdigest() == (
        '688ed06ef24e24a39fd41d0eb0bf6244e26c9d9b768ccb45f4ed6dcafe2747e5')
    expected = [
        '5d39c054a301e7e8778ccf7dd0f82bf9df076276e2ccf4ce04e10028d5e1dc9a',
        'c501cb3f78df8b3def240ad4aaee0a9ba90aa3d74ccda6676efda655327f8b0d',
        'd10db3c7247ff1812c51447b3dfef85832f4710b8d42f3dece45de337c642abb',
        '86003915c978ec52fa921418cfefedb999f10261f2299f5f2bc4b8bf54bc50df',
        '5210abae1a5fdef19355c0d107cb7ca402f12f23bcb315746a7da62dbe21c526',
    ]
    assert [hashlib.sha256(render_plate(TRUTH, 900060, level=level)).hexdigest()
            for level in LEVELS] == expected
