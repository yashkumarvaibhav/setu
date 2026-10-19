"""Immutable synthetic evidence owned by ANPR, not regenerated from edited text."""

from __future__ import annotations

import hashlib
import io
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from PIL import Image

from common.images import ImageEvidence
from common.records import content_hash
from sources.anpr.store import connect

REF = re.compile(r'ap1_[0-9a-f]{40}')
MAX_BYTES = 2 * 1024 * 1024
DDL = '''CREATE TABLE IF NOT EXISTS anpr_images (
    read_id INTEGER PRIMARY KEY REFERENCES plate_reads(read_id) ON DELETE CASCADE,
    image_ref TEXT NOT NULL UNIQUE,
    binding TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    generator_version TEXT NOT NULL,
    degradation TEXT NOT NULL
)'''


class ImageUnavailable(ValueError):
    """No current read-bound, intact synthetic image can be served."""


def migrate(conn: sqlite3.Connection) -> None:
    conn.execute(DDL)
    conn.execute('CREATE TABLE IF NOT EXISTS anpr_image_versions (version TEXT PRIMARY KEY)')


def _binding(row: sqlite3.Row) -> str:
    return content_hash({k: row[k] for k in ('read_id', 'camera_id', 'captured_at')})


def asset_dir(db: Path) -> Path:
    return db.parent / 'anpr-assets'


def attach_image(
    conn: sqlite3.Connection, db: Path, read_id: int, synthetic_truth: str,
    *, level: str | None = None,
) -> None:
    """Creation helper for a NEW synthetic read. Caller owns its SQLite transaction.

    Truth must come from the generator/operator's synthetic creation input, never
    from plate_text. Existing evidence is immutable. Future Insert calls this helper.
    Asset rename precedes the DB commit; interrupted installation can leave an orphan,
    never a partial file visible as committed evidence. No cross-source connection.
    """
    from sources.generator.plate_images import VERSION, image_ref, recipe, render_plate

    migrate(conn)
    row = conn.execute('SELECT * FROM plate_reads WHERE read_id=?', (read_id,)).fetchone()
    if row is None:
        raise KeyError('ANPR read not found')
    data = render_plate(synthetic_truth, read_id, level=level)
    ref, digest = image_ref(read_id), hashlib.sha256(data).hexdigest()
    old = conn.execute('SELECT * FROM anpr_images WHERE read_id=?', (read_id,)).fetchone()
    if old is not None:
        if (old['sha256'], old['binding'], row['image_ref']) != (digest, _binding(row), ref):
            raise ValueError('Original image evidence cannot be replaced')
        return
    directory = asset_dir(db)
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink():
        raise ValueError('Image directory must be source-owned')
    dest = directory / (ref + '.png')
    if dest.is_symlink():
        raise ValueError('Image asset cannot be a link')
    if dest.exists() and (dest.stat().st_size != len(data) or dest.read_bytes() != data):
        # A deleted read ID can be explicitly inserted again with new creation truth.
        # Keep the historical blob for audit/Undo; never overwrite its bytes. Existing
        # live associations were already refused above. Seed/golden refs stay unchanged.
        ref = 'ap1_' + hashlib.sha256(
            (ref + digest + _binding(row)).encode('ascii')
        ).hexdigest()[:40]
        dest = directory / (ref + '.png')
        if dest.is_symlink():
            raise ValueError('Image asset cannot be a link')
    if dest.exists():
        if dest.stat().st_size != len(data) or dest.read_bytes() != data:
            raise ValueError('Original image asset cannot be replaced')
    else:
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
            name = Path(temp.name)
            try:
                temp.write(data)
                temp.flush()
                os.fsync(temp.fileno())
                temp.close()
                name.replace(dest)
            finally:
                name.unlink(missing_ok=True)
    with Image.open(io.BytesIO(data)) as im:
        conn.execute('INSERT INTO anpr_images VALUES (?,?,?,?,?,?,?,?,?)',
                     (read_id, ref, _binding(row), digest, len(data), im.width, im.height,
                      VERSION, str(recipe(read_id, level)['level'])))
    conn.execute('UPDATE plate_reads SET image_ref=? WHERE read_id=?', (ref, read_id))


def _info(db: Path, read_id: int) -> ImageEvidence:
    with closing(connect(db)) as conn:
        row = conn.execute('SELECT * FROM plate_reads WHERE read_id=?', (read_id,)).fetchone()
        if row is None:
            raise KeyError('ANPR read not found')
        meta = conn.execute('SELECT * FROM anpr_images WHERE read_id=?', (read_id,)).fetchone()
        if (meta is None or meta['binding'] != _binding(row)
                or meta['image_ref'] != row['image_ref']):
            raise ImageUnavailable('Image unavailable: no reconstructible read-bound evidence')
        ref = str(meta['image_ref'])
        if not REF.fullmatch(ref):
            raise ImageUnavailable('Image unavailable: invalid reference')
        return ImageEvidence(
            read_id=read_id, state='available', image_ref=ref,
            captured_at=str(row['captured_at']), record_hash=content_hash(dict(row)),
            wrapper_reference=f'/images/{ref}?read_id={read_id}',
            proxy_url=f'/anpr-images/{read_id}/{ref}',
            sha256=meta['sha256'], byte_size=meta['byte_size'],
            width=meta['width'], height=meta['height'],
            generator_version=meta['generator_version'], degradation=meta['degradation'],
            transform_chain=('reserved synthetic truth at creation', 'fixed raster glyph artwork',
                             'Indian-style bordered plate',
                             'versioned blur/skew/perspective/light/resolution/scene recipe',
                             'metadata-free PNG', 'immutable SHA-256 evidence'),
        )


def image_bytes(db: Path, read_id: int, ref: str) -> bytes:
    if not REF.fullmatch(ref):
        raise ImageUnavailable('Image unavailable: invalid reference')
    info = _info(db, read_id)
    if info.image_ref != ref:
        raise ImageUnavailable('Image unavailable: foreign reference')
    directory = asset_dir(db)
    if directory.is_symlink():
        raise ImageUnavailable('Image unavailable: invalid asset directory')
    path = directory / (ref + '.png')
    try:
        # O_NOFOLLOW plus a bounded descriptor read: no traversal/symlink/large-file read.
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'rb') as stream:
            data = stream.read(MAX_BYTES + 1)
    except OSError as exc:
        raise ImageUnavailable('Image unavailable: original asset missing') from exc
    if (len(data) > MAX_BYTES or len(data) != info.byte_size
            or hashlib.sha256(data).hexdigest() != info.sha256):
        raise ImageUnavailable('Image unavailable: original asset integrity failed')
    return data


def image_info(db: Path, read_id: int) -> ImageEvidence:
    try:
        info = _info(db, read_id)
        assert info.image_ref is not None
        image_bytes(db, read_id, info.image_ref)
        return info
    except ImageUnavailable as exc:
        return ImageEvidence(read_id=read_id, state='unavailable', reason=str(exc))


def initialize_images(db: Path, *, force: bool = False) -> int:
    """First applicable start only: strict reconstruction of known untouched seed rows.

    Import offline construction locally at startup, never in a matching/OCR request.
    A legacy/custom/edited row must match every original native field to qualify.
    Existing associations/files are never regenerated, including missing/tampered ones.
    """
    from sources.generator.plate_images import VERSION, seed_inputs

    with closing(connect(db)) as conn, conn:
        migrate(conn)
        if not force and conn.execute(
            'SELECT 1 FROM anpr_image_versions WHERE version=?', (VERSION,)
        ).fetchone():
            return 0
        inputs = seed_inputs()
        count = 0
        conn.execute('BEGIN IMMEDIATE')
        for read_id, expected, truth in inputs:
            row = conn.execute('SELECT * FROM plate_reads WHERE read_id=?', (read_id,)).fetchone()
            if row is None or conn.execute(
                'SELECT 1 FROM anpr_images WHERE read_id=?', (read_id,)
            ).fetchone():
                continue
            if any(row[k] != v for k, v in expected.items()):
                continue
            attach_image(conn, db, read_id, truth)
            count += 1
        conn.execute('INSERT OR IGNORE INTO anpr_image_versions VALUES (?)', (VERSION,))
        return count
