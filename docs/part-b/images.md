# Synthetic ANPR image evidence — plate-image-v1

Each newly installed synthetic ANPR read owns a real PNG in its registry's source
volume. The image depicts independently generated clean truth. Read `900060`, for
example, shows `ZZ0ABA0060` while its recorded `plate_text` is `ZZOABA006O`.
Changing that text does not redraw the evidence. References are opaque `ap1_…`
tokens, with no registration number or filesystem path in a served URL.

![Five visual levels of the synthetic fixture](image-levels.png)

## Rendering and reproducibility

White private-vehicle-style plates have black characters, a dark border, mounting
bolts, a small IND label and a 640×136 silhouette (approximately 520:110 physical
proportions). They use the project's reserved fictional ZZ block, not legal issued
registrations. These are procedural synthetic illustrations, not photographic
captures or a claim of exact regulatory plate typography. Full scenes are 960×540
and include a drawn car front, road, lamps and grille that compete with the plate.

The generator reads committed, licensed Liberation Sans Bold raster glyphs and
advances. It never looks up a host font or calls FreeType while generating assets.
Pillow 11.3.0 performs deterministic raster operations and metadata-free PNG
encoding. No random OS seed, timestamp, external image, host drawing library or
model download enters generation. The one Docker image carries all artwork,
Pillow 11.3.0, OpenCV-headless 4.12.0.88 (NumPy 2.2.6 transitively), Debian
Tesseract 5.3.0-2 and eng/osd data 1:4.1.0-2. Generation does not use OpenCV SIMD
operations. Five encoded-image and artwork goldens pin the bytes; local and
no-network image checks compare those same hashes. Build the same shared image
on each laptop. Different CPUs/OSs outside that image are not a supported host
rendering dependency; physical ARM and Windows laptop verification belongs to
the distributed rehearsal.

Visual levels are selected by a stable hash of read ID, independent of recorded
text corruption, source cohort, OCR confidence or benchmark split. The visible
fixture `900060` is pinned clean for inspection. Default proportions are 45%
clean, 30% mild, 15% moderate, 8% hard, 2% severe. Blur radius progresses
0/0.35/0.65/1.1/1.8; skew 0/4/8/14/22 pixels; trapezoid inset 0/3/8/15/23;
light falloff 0/20/45/85/125; pre-upsample widths 640/580/420/260/125.
One fifth of mild/moderate reads and every hard/severe read is placed in a
larger scene, with plate width 360/310/250/155 pixels respectively. The recipe
is published in `sources.generator.plate_images`; no per-read oracle crop box
is returned by a wrapper or used in matching.

## Measured Tesseract 5.3.4 calibration

[Machine-readable summary](image-calibration.json) records versions, model/artwork
hashes and character accuracy. The offline raw outputs, recipes, sample IDs and
truth are in `benchmarks/part-b/image-v1/host/`, excluded from the shared image.
Reproduce with:

```sh
PYTHONPATH=src uv run python tools/calibrate_plate_images.py --output /tmp/image-calibration
```

Thirty fixed **validation** vehicles were rendered at every level. Vehicles are
repeated across levels within validation; no held-out-test OCR was run. The
full-frame baseline unions Tesseract PSM 6, 7 and 11 outputs with English language
and an ASCII letter/digit whitelist, without localisation or text correction.
Exact success means the true ten-character plate occurs among all ten-character
alphanumeric output windows, without a jurisdiction or truth-specific OCR hint.
This is bounded hypothesis recall, not unique top-1 accuracy.

- Clean: **26/30, 86.7%** full frame; **17/30, 56.7%** oracle crop.
- Mild: **16/30, 53.3%** full frame; **23/30, 76.7%** oracle crop.
- Moderate: **20/30, 66.7%** full frame; **26/30, 86.7%** oracle crop.
- Hard: **2/30, 6.7%** full frame; **23/30, 76.7%** oracle crop.
- Severe: **0/30, 0%** full frame; **0/30, 0%** oracle crop.

The separate oracle arm knows only the synthetic plate box, crops its interior,
upscales 3× and pads 16 pixels before one PSM 7 call. It measures a controlled
localisation opportunity, not implemented automatic localisation. It can also
hurt clean images through sampling/segmentation changes. Mild/moderate results
are not monotonic: Tesseract can read a resampled edge better, and scene mix and
small sample size matter. Do not relabel these measurements as increasing
recognition difficulty or as SETU-0062 localisation success. Severe images still
retain substantial character evidence but defeat exact whole-plate reads in this
sample. The implemented localisation, correction and failure paths are described in
[ocr.md](ocr.md); this calibration is not the final matching benchmark.
Font/layout calibration used validation only. These are synthetic observations,
not real-photo accuracy guarantees or the final SETU-0068 benchmark.

The laptop executable is Tesseract 5.3.4; Bookworm's pinned shared-image executable
is 5.3.0. The [no-network container calibration](image-calibration-container.json) repeated the same
150 images and 600 OCR calls: every PNG hash and every raw OCR output matched
the laptop run. Raw evidence is in `benchmarks/part-b/image-v1/container/`.
Their versions remain identified separately. Neither version downloads
language data at runtime. Language-data SHA-256 is recorded because matching
version numbers alone is insufficient to reproduce OCR.

## Source state and first start

[Generation measurements](image-generation.json): a fresh source initialization,
including schema/load, Part B installation and generation, took **75.85 seconds**
on this Linux x86_64 laptop while tests/calibration were also running. A repeat
initialization took **0.0018 seconds**. The independent
[no-network shared-image run](image-container-runtime.json) took **71.70 seconds**
and retrieved and hashed all 4,204 images, then preserved an edit, audit,
capability and original PNG across restart (**0.0056 seconds**). Image build time is excluded. All **4,204**
reads had associations: 1,860 clean, 1,271 mild, 642 moderate, 346 hard, 85 severe.
The PNG payloads total **62,803,297 bytes (59.89 MiB)**, **6,564–22,499 bytes** per
image; the directory occupies **70,524,928 bytes (67.26 MiB)** with
filesystem allocation on this laptop. Database/audit size is additional. Local ANPR
readiness allows 180 seconds for the first generation instead of the ordinary
8-second process startup budget. Slow hardware may need investigation if that
bounded budget is exceeded; no health response is fabricated while initializing.

The adjacent `anpr-assets/` directory, source SQLite file, audits and capabilities
must move together when transferring a registry. Compose's existing owning `var`
volume already includes them. First applicable startup reconstructs known seed
images only if **every** original native row field matches the independently
regenerated seed. Custom/edited legacy rows are **Image unavailable**. Later
starts never redraw lost/tampered original assets, even if a corrected text would
make it convenient. Explicit destructive reseeding remains distinct from restart.
Orphan files after a deleted read are inert; source migration never treats them
as permission to associate a newly inserted row with old evidence.

Private image metadata records the capture/read binding, generator/level, byte
size, dimensions and SHA-256. It is not a sixth registry or a matcher projection.
`attach_image(conn, db, read_id, synthetic_truth, level=...)` is the source-owned
creation helper for the later Insert adapter. The caller must insert a reserved
synthetic read and call it in the same owning SQLite transaction. Existing
associations and mismatching existing assets cannot be replaced. A failed data
transaction can leave an inert PNG, never a committed row pointing to a partial
file; do not infer application audit success from asset existence.

## Operator preview and owner check

Sign in at `http://127.0.0.1:7200/match`, expand **Use ANPR image**, enter a read
ID and choose **Preview ANPR image**. No write key is needed for viewing. The
preview shows the original PNG beside current recorded text, capture time, level,
size and expandable source/rule/transform/hash evidence. Loading, missing image,
unknown read and source-unavailable states retain explicit text/icon feedback.
Image bytes use the operator-only `/anpr-images/<read>/<ref>` proxy; the signed
mediator fetches from the attached ANPR wrapper, bounds PNG bytes at 2 MiB, checks
reference/hash/size and follows no redirect. The private wrapper accepts a read ID
plus an opaque reference, never a filename/path. Integrity failures and foreign
references fail explicitly; the browser cannot ask for arbitrary source files.

1. Start the owned source(s) with the normal Compose command and attach ANPR in
   **Sources**. Open `http://127.0.0.1:7200/match` and sign in.
2. Open **Use ANPR image**, enter `900060`, then **Preview ANPR image**. The plate
   visibly reads `ZZ 0A BA 0060`; **Recorded text** reads `ZZOABA006O`.
3. Expand **Image provenance and content hash** and retain its SHA-256. Toggle
   both themes; use Tab/Enter through the picker and preview button. Focus stays
   visible and the white plate remains photographic evidence in either theme.
4. If ANPR is attached read-only, supply its source write key in **Sources**
   before this edit check. Open `http://127.0.0.1:7200/data/900060`, enter
   `ZZ0ABA0061` in **After plate_text**, give a synthetic-test reason, check the
   before/after confirmation, and **Save plate_text**. Confirm the dialog.
5. Choose **View original ANPR image**. Recorded text now reads `ZZ0ABA0061`;
   image/reference/hash still show the original evidence. Return to `/data/900060`
   and restore `ZZOABA006O` with a reason. Both edits appear in Change history.
6. Restart only ANPR using the existing Compose/manager command. Reopen the
   preview: same original image and SHA-256, with the restored recorded value.
7. Stop only ANPR and reload the preview. **ANPR no response** appears; it does
   not claim the registry answered without an image. Restart the source.

Viewing the source image is complete here. [Localisation/OCR, crop and correction
search](ocr.md) are implemented by SETU-0062; Insert/Delete/context editing and Undo retain their later
task boundaries. The creation helper is ready for that Insert adapter.

Character scores in the JSON use the best Levenshtein agreement among the same
ten-character OCR windows, divided by ten; no complete window scores zero. They
are hypothesis-window accuracy, not an unrestricted whole-output CER. The raw OCR
strings are retained so SETU-0062/0068 can compute richer shortened/partial-read
and localisation metrics without hiding these failures.
