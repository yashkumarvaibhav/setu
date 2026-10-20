# OCR correction layout regression

Reproduced through the final browser at `/match?read_id=900060`, with a stored
synthetic image, raw OCR retained, a separate correction `ZZ0ABA0060` and reason,
then **Find vehicles from selected reads**. At a 390 × 844 viewport the OCR grid's
implicit auto track expanded to 557 px; document width was 590 px. The saved
[before measurement](narrow-bounds-before.json) identifies the overflowing children.

The repair gives this existing grid a `minmax(0, 1fr)` track and allows its children
to shrink. No component, colour, font, score, result array or evidence was redesigned.
[After measurements](narrow-after.json): document width 375 at viewport 390, both
themes; expanded trace stays contained; visible 2 px focus ring on the search button.
Desktop document 1817 at viewport 1832. The corrected query still returned **9
candidates, 2 RTO anchors and 1583 evidence links**. Raw OCR and correction stay separate.

- [Before](narrow-before.png)
- [Dark narrow after](ocr-correction-dark-390-after.png)
- [Additional dark capture (saved with a light filename)](ocr-correction-light-390-after.png)

The second capture is visibly dark despite its saved filename. Use
`narrow-after.json` for the recorded light-theme width and focus observations.

The affected path was re-rendered in the actual browser and inspected. The unchanged
108-route matrix in [GUI QA](../gui/QA.md) is reused. Focused existing GUI checks:
45 passed in 23.98 s, two existing deprecation warnings. The final complete product
gate is recorded separately in the final rehearsal results.
