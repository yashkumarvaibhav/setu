# Plate localisation and OCR — plate-ocr-v1

The operator can read a stored ANPR image or upload a full JPEG/PNG photo, select
several raw OCR hypotheses, crop by hand and re-read, or supply a separate correction.
Selected hypotheses feed the provisional RTO/ANPR matcher. Approximate candidates
require review and never write a source or establish identity. Five-source matching
continues in SETU-0067.

## Validation-only results

The same **30 validation vehicles across all five levels** from [image-v1](images.md)
were rendered again; all 150 image hashes matched. There are 30 independent entities,
not 150 independent vehicles. No held-out test image was OCRed. The full-frame baseline
was rerun with Tesseract PSM 6/7/11, English and the ASCII letter/digit whitelist.
Its ordered hypotheses are distinct ten-character alphanumeric windows in PSM order,
then left-to-right. Its any-window recall again matched 26/16/20/2/0 of 30.

Whole-plate accuracy means the first distinct hypothesis exactly equals the truth.
Recall@5 means the truth occurs in the first five distinct hypotheses, without fuzzy
credit or manual correction. In this sample recall@5 equals all-hypothesis recall in
both arms. The new pipeline retains variable-length reads (4–16 characters).

| Level | Before whole plate @1 | After whole plate @1 | Before recall@5 | After recall@5 | After p50 / p95 |
|---|---:|---:|---:|---:|---:|
| Clean | 86.7% (26/30) | 86.7% (26/30) | 86.7% (26/30) | 86.7% (26/30) | 1.46 / 2.01 s |
| Mild | 20.0% (6/30) | 80.0% (24/30) | 53.3% (16/30) | 80.0% (24/30) | 1.55 / 2.16 s |
| Moderate | 36.7% (11/30) | 80.0% (24/30) | 66.7% (20/30) | 83.3% (25/30) | 1.41 / 1.75 s |
| Hard | 6.7% (2/30) | 53.3% (16/30) | 6.7% (2/30) | 63.3% (19/30) | 1.56 / 2.79 s |
| Severe | 0.0% (0/30) | 10.0% (3/30) | 0.0% (0/30) | 16.7% (5/30) | 1.32 / 1.74 s |

Time includes decode, localisation, OCR, temporary-file cleanup, preview generation and
worker startup. It excludes upload/network transfer and the separate vehicle search.
Nearest-rank p95 is item 29 of 30. Maximum **2.832 s**; **0/150** time-budget hits.
These are descriptive local Linux x86_64 timings across a resumed run with normal host
activity. The final hand-written ordering was recomputed over retained TSV-derived
hypotheses after validation selection; pixels and raw strings were not changed.

Automatic plate-box localisation at IoU ≥ 0.5 succeeded on **30/30 per level**. Known
boxes were used only by the offline report to score detection, never by runtime OCR.
**0/150 manual crops** were used. Best-hypothesis character accuracy and all per-image
results are in [the JSON summary](ocr-validation.json) and the offline raw evidence.
The clean whole-plate rate was preserved. Severe images still lack an exact read in
25/30 cases. These synthetic observations do not estimate real-photo accuracy.

## Pipeline and limits

Intensity, HSV colour and edge/morphology contours propose at most three regions.
Perspective deskew, polarity normalization, upscaling, text-size connected components,
top-to-bottom line ordering and grey/Otsu/adaptive variants precede local Tesseract TSV.
Small IND/hologram components are ignored. Two lines are laid out in reading order for
line-oriented OCR. Six deterministic variants use PSM 7/13/6/11; for nearly full-frame
plates, the sixth preserves the original sampling grid to avoid degrading clean reads.

Raw words, variant-coordinate boxes, confidences, region boxes, region/variant IDs,
image origin/hash and transform chains are retained. Ordering prefers the common shape
`[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{4}`, then region-local variant agreement, engine
confidence and stable IDs/text. This is a **soft preference**, never a validation gate
or a character rewrite. Other layouts, including BH and damaged prefixes, stay
selectable unchanged. No ZZ/expected-text/source-record hint enters OCR. Confidence
is uncalibrated and often zero with the whitelist; it is not identity probability.

The inner budget is 4 s, each Tesseract call at most 0.8 s, at most 18 calls, round-robin
across regions. The parent enforces a 5 s worker wall deadline and one active OCR request;
busy requests return 429. Linux worker limits are 5 CPU seconds, 2 GiB address space,
16 MiB output file and 64 open files. A timeout reports **OCR time budget hit**, with
partial reads when available. Region truncation is explicit. The parent kills the
worker process group and cleans its private temporary tree even after a hard timeout.

## Privacy, recovery and search

Operator session and CSRF are required. Uploads use a capped raw stream, without
multipart disk spooling. Decode verifies JPEG/PNG, 10 MiB encoded and 20 million pixels,
rejects decompression bombs, applies EXIF before coordinates and strips metadata.
Working/preview size is bounded at 1600 px. Generic filenames in private request-temporary
directories reach Tesseract. Success, exception and timeout clean up. No image/read is
logged, audited or written to a registry. Only the active browser retains the photo and
OCR history; **Start new search** and navigation clear them.

**Correct read** has actor/time/reason beside raw hypotheses; it searches the correction
without an ANPR write. Candidate evidence retains every matching query origin. One fresh
snapshot/index per source serves the selected-hypothesis union; every threshold candidate
is retained. No-response, answered-empty and row-cap incompleteness stay distinct. New
search/image requests clear older candidate results, so failures do not present them as
current. Source-owned synthetic image evidence remains separate and immutable.

[Practice fixtures](ocr-fixtures/) cover white, yellow commercial-style, green EV-style,
black/yellow rental-style, two-line, two-plate, rotated/blurred and no-plate scenes, all
from the fictional ZZ block. These procedural illustrations vary colour/layout from
the source renderer; they do not assert regulatory typography or photographic realism.
[No-network container smoke](ocr-container-smoke.json) covered eight variants, retained
both plate regions and returned within the deadline. The two-line near-read still
confuses O/0: exact recognition is not claimed, and the existing weighted matcher and
manual correction remain necessary.

The conservative classical detector can miss glare, tiny/occluded plates or unfamiliar
backgrounds/layouts. Cropping in the browser is axis-aligned; OpenCV handles deskew.
No neural detector, external service, new dependency or real photo was introduced.
No acceptance requirement was cut. Five-source matching, source correction/Undo and
the full visual overhaul keep their separately scheduled tasks.

## Reproduce

```sh
PYTHONPATH=src uv run python tools/generate_ocr_fixtures.py
PYTHONPATH=src uv run python tools/measure_ocr.py --output /tmp/setu-ocr-new-run
PYTHONPATH=src uv run python tools/report_ocr.py /tmp/setu-ocr-new-run
```

Use a fresh output directory for an independent measurement; an interrupted run can
resume the same directory. Input hashes, validation membership, recipes, raw words,
boxes/hypotheses and timing evidence live in `benchmarks/part-b/ocr-v1/host/`, excluded
from the runtime image. The summary pins source hashes and config digest
`4222ee6d1ec2719e25061bb33d9a4f1ba59b3c86c9c3266707633268cb708a2b`.
Host engine: Tesseract 5.3.4. Portable Bookworm image: 5.3.0 with the existing pinned
language data. The container check is a variant smoke, not another 150-image accuracy run.

## Cold operator check

1. Start the owned services, sign in and open `http://127.0.0.1:7200/match`. Viewing
   images and searching do not require a source write key.
2. Upload `docs/part-b/ocr-fixtures/white.png`, then **Read uploaded photo**. A labelled
   region and selectable hypotheses appear. Search them for ranked current candidates
   or an explicit no-match/incomplete result.
3. Upload `two-plates.png`. Both groups retain hypotheses. **Use region as crop**, adjust
   by dragging or the four percentage inputs, then **Crop and re-run OCR**. Read 1 stays
   beside Read 2.
4. Set **Correct read** to `ZZ0ABA0060`, give a synthetic-test reason and search. Expand
   **Search input, raw OCR and separate correction**: raw reads and actor/time/reason are
   separate. No registry row changed.
5. Preview an existing ANPR read, then **Read ANPR image** (`900060` in a fresh Part B
   installation; a legacy baseline can use `1`). Image and recorded text stay separate.
6. Upload `no-plate.png`: **No plate located** offers manual crop. Cropping its blank
   area returns **Region found but no text read**. A correction can still be searched.
7. Try an invalid/oversized file. Stop only ANPR and read a stored image: see **ANPR no
   response**, then restart it. Uploaded-image OCR remains local and usable.
8. Toggle both themes. Tab through crop fields and press Enter on **Crop and re-run OCR**;
   focus stays visible. **Start new search** clears image, raw reads, correction and
   results. **Read ANPR image** can still start a fresh read after reset.
