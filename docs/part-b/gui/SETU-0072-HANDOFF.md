# SETU-0072 GUI overhaul — handoff (work in progress)

Branch `part-b/setu-0072-gui`, cut from `main` at 3ee3ee2. **Unfinished: do not merge yet.**

## Done
- `test(SETU-0072)` commit: new tests that pin the target design.
  - `tests/gui/test_shell.py`: workflow navigation (Investigate 1–5 → Federation → System),
    exactly one current destination per screen, and a phone menu sheet that replaces the old 7-tab bar.
  - `tests/gui/test_console.py`: no glyph statuses (✓ ⚠ ⓘ ✕ ○). Every state uses an SVG icon plus a text label.
    Also: no gradients, token-only radius/shadow/font, registry "Unavailable" (5xx) vs "Request refused" (4xx)
    notices, Find vehicles has three tabs (Type plate / Upload photo / Use ANPR image),
    and the "Current live data" / "Historical benchmark" labels.
  - `tests/cleanse/test_cleanse_gui.py`: nav assertion updated to the new rail markup.
- `templates/base.html`: new console shell. Left rail on desktop, one menu sheet at ≤960px,
  skip link first, pre-paint theme script (also adds `html.js`). Site and login chrome unchanged.
- `templates/macros.html`: `icon()`, `notice()`, `registry_problem()`, `registry_label()`, `page_head()`,
  `scope_chip()`, `diff_table()`, `show_value()`, and new chip states (registered, unresolved,
  incomplete, conflict, tied, agree, missing; source state `incomplete`).
- `static/navigation.js`: menu open/close (Escape, link click, desktop resize). `static/theme.js`: syncs
  every toggle and follows OS changes.
- `static/shell.css`: full rewrite (20 sections, tokens only). Skeleton uses a pulse instead of a gradient.
  Section 20 (cleansing) must stay token-only to the end of the file (see `test_cleanse_styles_use_tokens_only`).

## Remaining (GUI tests currently failing until these land)
1. Rebuild Part B templates with the new macros. Keep these exact strings and markup, because tests pin them:
   - `part_b.html`: sources, match (three ARIA tabs, context fieldset after the panels, `scope_chip('live')`,
     eyebrow "Step 1 of 5"), records (eyebrow "Step 2 of 5" + live chip), legacy `/data/{id}`.
     Use `registry_problem(error, status_code)`, which needs `part_b.render` to pass `status_code` into the context.
   - `cleanse.html`: keep `class="card cleanse-proposal"`, `Recorded <code>X</code> → proposed <strong><code>Y</code>`,
     `Inference stopped at <strong>…</strong>`, `<strong>else</strong> child`,
     `<button type="submit" class="btn" disabled …>Publish rule`, "Not checked yet", and the audit link/form patterns.
   - `registry_editor.html`: keep `<legend>reported_by</legend>` (no attributes), hidden inputs written as
     `type="hidden" name=".." value=".."`, "{source} no response", "Retained draft".
   - `match_evidence.html`: add `scope_chip('historical')` and the text "not current live data";
     pass `page="evidence"` from `evidence_view.py`.
   - `match_summary.html`: replace the glyphs with chips and notices.
2. Replace the glyph statuses in `match_results.js`, `ocr.js`, `cleanse.js`, `part_b.js` with SVG icon + text.
   Keep `window.SetuMatches.groups` unchanged; `tests/record_match/test_forward_groups.py` evals it under node.
   `ocr.js` reset should empty `[data-typed-results]` rather than remove it (existing bug).
3. `test_component_css_uses_tokens_for_radius_and_shadow`: fix the one offending value in `shell.css`
   (likely `border-radius: 2px` on `.ocr-region`).
4. `tests/gui/test_demo.py::test_demo_is_a_distinct_primary_navigation_destination` pins the old nav. Update it.
5. Page heads (`page_head`) on the Part A screens, then screenshots of every route in light and dark at desktop
   and 390px into `docs/part-b/gui/`. Global node Playwright plus `/opt/pw-browsers` worked in the session sandbox.
   `sources.demo.install_demo` can seed real ANPR/theft/MoRTH stores for a preview harness.

## Notes
- Baseline before any change: every `tests/gui` and `tests/cleanse` test passed. Without a `.env`,
  Tesseract or the DB containers, about 147 tests (all needing the DB, Tesseract or docker) fail on `main` too.
- Commits use the user's git identity, are unsigned, and carry no AI trailer.
