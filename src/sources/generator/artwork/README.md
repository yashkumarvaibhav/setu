# Fixed plate glyph artwork

`glyphs.png` is the runtime artwork: 36 grayscale 96×84 cells in
`0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ` order. Liberation Sans Bold 2.1.5 was
rasterised once at 86 px, origin (0, -16), using Pillow 11.3.0. Per-character
rounded advances are committed in `advances.json`; the renderer preserves their
relative widths/baselines. The included SIL Open Font License covers this artwork.
This is synthetic number-plate artwork; the UI retains Newsreader/Arial.

No font lookup, FreeType call, OS text renderer or model download occurs when
creating registry images. The committed raster/advances are the authority; their
SHA-256 values are pinned in tests and recorded in the calibration evidence.
