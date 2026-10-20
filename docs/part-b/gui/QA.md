# Operator-console verification

The existing GUI branch was continued without rebasing either cloud commit. Finished
main was merged into it before implementation. Integration into main remains the owner's
review step. The source boundary is unchanged: GUI HTTP endpoints, source-local writes,
authentication/CSRF, matching measures/configuration/threshold, dictionaries, compression,
fresh snapshots and startup behavior retain the completed deployment baseline.

## Browser evidence

Actual Brave browser automation against the seven native services, Docker PostgreSQL
and MariaDB, SQLite, filesystem sources and installed Tesseract. All data and the uploaded
photo were synthetic. This is local integration evidence, not physical multi-laptop,
Windows/macOS/ARM, Wi-Fi/firewall or real-photo acceptance. No screen-reader or video
recording was performed. No functional capability was cut.

`route-matrix.json` records 27 representative route/state surfaces, each at CSS viewports
1440×900 and 390×844, in light and dark: **108 captures**. Each was captured after fonts,
finite transitions and browser paint settled, then visually inspected in contact sheets.
There is no measured document overflow or visible control/label target below 44px in
this final matrix. Checkbox/radio targets include their clickable enclosing label.
The browser screenshot API proportionally scales captures when scrollbars are present;
CSS viewport and actual JPEG dimensions are both recorded rather than claiming identical
pixel sizes. A capture can retain its keyboard scroll position. The matrix is a route
matrix; individual failure examples below are representative states, not every failure
crossed with every width/theme.

The static header/shell, token-only styles, self-hosted Newsreader/Arial, both theme
triggers, pre-paint choice, accent focus, first skip link, reduced-motion rules, compact
dense surfaces and bounded evidence tables are also pinned by the GUI tests. This is not
a claim of a full external accessibility-tool certification.

## Workflows and failure states actually exercised

- Keyboard input, reviewed native edit, explicit Apply, source audit and conditional Undo
  at desktop and 390px in both themes. `keyboard-runs.json` and the matching screenshots
  preserve the four runs. The light/390px typed-search focus was rechecked after its fix;
  `theme-motion.json` records the final visible ring. The driver used Tab, arrow keys,
  Enter, Space and text entry rather than mouse clicks for these workflows.
- Synthetic read **900072** inserted, reviewed/updated and deleted through the GUI.
  `live-readback.json` confirms the current committed value in both fresh matching
  directions, then absence in both after deletion. No restart/reseed/index rebuild was
  used to make a committed edit visible.
- Read **900060**: raw image, six-of-six OCR agreement, manual crop retaining both runs,
  a separate manual correction/reason and ranked results. The same synthetic PNG passed
  through Upload photo as well as Use ANPR image. Reset cleared raw inputs/correction
  and the photo, then typed search worked again in the retained output container.
  A deferred-response regression additionally pins Reset during a typed request: the old
  real dense response completed without repainting cleared input/output, and a new search
  succeeded. See `reset-race.json` and the two pending/post-reset captures.
- Supported colour/model/plate corrections were reviewed and applied to two owning ANPR
  transactions. Undo ran in reverse order, appended linked inverse entries and restored
  every original native value, including **BLU** and **ZZOABA006O**. RDR/dictionary/plate
  witness evidence and competing values remained visible; published knowledge stayed v1.
- A concurrent direct ANPR edit produced **Conflict — Record changed; reload before
  saving** with the typed draft retained and focused error. No stale overwrite occurred.
- ANPR stopped: reverse results showed **no response · count unknown** and **Results
  incomplete**. A failed schema read before a write was correctly Unavailable.
- For a committed unknown outcome, a private test-only ANPR runner discarded one PATCH
  acknowledgement after the real transaction committed. The UI showed **Outcome unknown**,
  retained the draft, offered no resubmit form and required record/audit readback. The
  owning row had the committed value and exactly one audit entry for the test reason.
  The ordinary wrapper was restored immediately. No fault runner or injection is shipped.
- Theft's owning SQLite projection was temporarily emptied, then given **10001** synthetic
  rows. The live UI separately showed **answered, nothing found · 0 matching records**
  and **row cap exceeded · 10000 matching records (partial)**. Its private QA snapshot
  was restored without restarting the wrapper (241 projection rows).
- Insurance stopped: 360 displayed **Insufficient evidence**, completeness 0.80 and
  **Insurance registry did not respond**, not an empty policy list; degraded trace also
  rendered. Insurance recovered normally. No approximate match filed a case.
- Dense forward query returned **153 candidates / 151 anchors** in this mutable QA state.
  Display pages showed 12 vehicle cards; lazy evidence appeared only on expansion.
  `paging-network.json` records **zero network requests** during page/evidence changes.
  Counts/links remain complete; neither source retrieval nor result arrays were cut.
- Rule exception: unchanged-outcome refusal retained the entered label/rationale. A
  changed-outcome draft began with Publish disabled; a real cornerstone regression kept
  it disabled. The draft was discarded; no knowledge publication or source edit occurred.
- Menu wraps Tab/Shift+Tab inside the sheet, covered content is inert, Escape restores
  Menu focus, and desktop resize closes it. Theme follows OS until a manual choice wins.
  Reduced-motion media and loaded Newsreader were verified. The session ended signed out:
  a fresh protected `/search` navigation redirected to login. Dark preference and normal
  viewport/network/media settings were restored; temporary tabs were closed.

## Ten original failures

The original targeted run reproduced exactly these ten failures. None of its new target
assertions was relaxed:

1. Bare glyph states → shared decorative SVG plus text in templates and four scripts.
2. Raw OCR-region radius → existing radius token.
3. Outage notice → warning/Unavailable with icon and label.
4. Refused request → danger/Request refused, using the actual render status code.
5. Missing three-input tabs/live label → Type plate, Upload photo, Use ANPR image;
   shared context/workspace remains after the panels.
6. ANPR deep link → its tab is selected and image-unavailable evidence remains visible.
7. Historical benchmark label → explicit distinction from current live data.
8. Noisy-record workflow position → Step 2 of 5 plus current-data scope.
9. Missing current evidence destination → evidence route supplies its shell page identity.
10. Obsolete demo navigation assertion → checks the new rail's exact active destination.

Additional demonstrated fixes were committed separately: OCR reset container, native
before-value diff, server-navigation keyboard position, request-trigger focus, phone-menu
containment, native digest wrapping/menu icon, regression-table overflow and touch targets.
`window.SetuMatches.groups` and its registered-vehicles-first ordering remain intact.

## Verification and restoration receipts

Run from the branch checkout:

```sh
uv run pytest -ra
uv run ruff check .
uv run mypy src
```

Final complete gate: **1702 passed, two existing warnings, 826.89 seconds**; Ruff passed;
mypy passed all **202** source files. All three commands exited **0**. Exact command
exits/timings and the immutable runtime digest are in `verification.json`. An earlier run stopped
near 29%, and a later run was deliberately interrupted to add the pending-reset
regression; both are explicitly excluded from the passing gate. The final runtime code is frozen
before the complete run; later receipt publication changes documentation/evidence only.
Native state was protected by an original private runtime archive, file manifest and two
owning SQL dumps. `restoration.json` records the final exact comparison and original
source-credential readback: **4432 files/config entries equal**, exact `.env`, five
PostgreSQL COPY blocks and three MariaDB INSERT groups equal, original source logins
reading **500 RTO registrations / 620 insurance policies**. Original backup hashes are
unchanged; seven applications are stopped and both owned SQL engines are healthy.
Private credentials, dumps and test fault scripts are excluded.

The literal owner check is ready after the existing Part B `demo-data`/write-capability
preconditions in [the demo runbook](../demo.md). The review branch is intentionally not
merged and SETU-0073 is not started. Physical rehearsal remains separate. The accepted
MoRTH document-replacement/audit-append crash gap still exists and can leave no automatic
Undo; no GUI change promises otherwise.

## Screenshots

Each surface below links light desktop, dark desktop, light 390px and dark 390px. The
checked synthetic rule draft shown in its capture was subsequently discarded.

- **landing**: [light desktop](landing_light_desktop.jpg), [dark desktop](landing_dark_desktop.jpg), [light 390px](landing_light_390.jpg), [dark 390px](landing_dark_390.jpg).

- **search**: [light desktop](search_light_desktop.jpg), [dark desktop](search_dark_desktop.jpg), [light 390px](search_light_390.jpg), [dark 390px](search_dark_390.jpg).

- **match**: [light desktop](match_light_desktop.jpg), [dark desktop](match_dark_desktop.jpg), [light 390px](match_light_390.jpg), [dark 390px](match_dark_390.jpg).

- **anpr**: [light desktop](anpr_light_desktop.jpg), [dark desktop](anpr_dark_desktop.jpg), [light 390px](anpr_light_390.jpg), [dark 390px](anpr_dark_390.jpg).

- **records**: [light desktop](records_light_desktop.jpg), [dark desktop](records_dark_desktop.jpg), [light 390px](records_light_390.jpg), [dark 390px](records_dark_390.jpg).

- **cleanse**: [light desktop](cleanse_light_desktop.jpg), [dark desktop](cleanse_dark_desktop.jpg), [light 390px](cleanse_light_390.jpg), [dark 390px](cleanse_dark_390.jpg).

- **data**: [light desktop](data_light_desktop.jpg), [dark desktop](data_dark_desktop.jpg), [light 390px](data_light_390.jpg), [dark 390px](data_dark_390.jpg).

- **audit**: [light desktop](audit_light_desktop.jpg), [dark desktop](audit_dark_desktop.jpg), [light 390px](audit_light_390.jpg), [dark 390px](audit_dark_390.jpg).

- **vehicle**: [light desktop](vehicle_light_desktop.jpg), [dark desktop](vehicle_dark_desktop.jpg), [light 390px](vehicle_light_390.jpg), [dark 390px](vehicle_dark_390.jpg).

- **trace**: [light desktop](trace_light_desktop.jpg), [dark desktop](trace_dark_desktop.jpg), [light 390px](trace_light_390.jpg), [dark 390px](trace_dark_390.jpg).

- **review**: [light desktop](review_light_desktop.jpg), [dark desktop](review_dark_desktop.jpg), [light 390px](review_light_390.jpg), [dark 390px](review_dark_390.jpg).

- **dashboard**: [light desktop](dashboard_light_desktop.jpg), [dark desktop](dashboard_dark_desktop.jpg), [light 390px](dashboard_light_390.jpg), [dark 390px](dashboard_dark_390.jpg).

- **sources**: [light desktop](sources_light_desktop.jpg), [dark desktop](sources_dark_desktop.jpg), [light 390px](sources_light_390.jpg), [dark 390px](sources_dark_390.jpg).

- **evidence**: [light desktop](evidence_light_desktop.jpg), [dark desktop](evidence_dark_desktop.jpg), [light 390px](evidence_light_390.jpg), [dark 390px](evidence_dark_390.jpg).

- **guide**: [light desktop](guide_light_desktop.jpg), [dark desktop](guide_dark_desktop.jpg), [light 390px](guide_light_390.jpg), [dark 390px](guide_dark_390.jpg).

- **demo**: [light desktop](demo_light_desktop.jpg), [dark desktop](demo_dark_desktop.jpg), [light 390px](demo_light_390.jpg), [dark 390px](demo_dark_390.jpg).

- **editor anpr**: [light desktop](editor_anpr_light_desktop.jpg), [dark desktop](editor_anpr_dark_desktop.jpg), [light 390px](editor_anpr_light_390.jpg), [dark 390px](editor_anpr_dark_390.jpg).

- **editor rto**: [light desktop](editor_rto_light_desktop.jpg), [dark desktop](editor_rto_dark_desktop.jpg), [light 390px](editor_rto_light_390.jpg), [dark 390px](editor_rto_dark_390.jpg).

- **editor insurance**: [light desktop](editor_insurance_light_desktop.jpg), [dark desktop](editor_insurance_dark_desktop.jpg), [light 390px](editor_insurance_light_390.jpg), [dark 390px](editor_insurance_dark_390.jpg).

- **editor theft**: [light desktop](editor_theft_light_desktop.jpg), [dark desktop](editor_theft_dark_desktop.jpg), [light 390px](editor_theft_light_390.jpg), [dark 390px](editor_theft_dark_390.jpg).

- **editor morth**: [light desktop](editor_morth_light_desktop.jpg), [dark desktop](editor_morth_dark_desktop.jpg), [light 390px](editor_morth_light_390.jpg), [dark 390px](editor_morth_dark_390.jpg).

- **rule draft**: [light desktop](rule_draft_light_desktop.jpg), [dark desktop](rule_draft_dark_desktop.jpg), [light 390px](rule_draft_light_390.jpg), [dark 390px](rule_draft_dark_390.jpg).

- **trace idle**: [light desktop](trace_idle_light_desktop.jpg), [dark desktop](trace_idle_dark_desktop.jpg), [light 390px](trace_idle_light_390.jpg), [dark 390px](trace_idle_dark_390.jpg).

- **records idle**: [light desktop](records_idle_light_desktop.jpg), [dark desktop](records_idle_dark_desktop.jpg), [light 390px](records_idle_light_390.jpg), [dark 390px](records_idle_dark_390.jpg).

- **legacy editor**: [light desktop](legacy_editor_light_desktop.jpg), [dark desktop](legacy_editor_dark_desktop.jpg), [light 390px](legacy_editor_light_390.jpg), [dark 390px](legacy_editor_dark_390.jpg).

- **audit entry**: [light desktop](audit_entry_light_desktop.jpg), [dark desktop](audit_entry_dark_desktop.jpg), [light 390px](audit_entry_light_390.jpg), [dark 390px](audit_entry_dark_390.jpg).

- **login**: [light desktop](login_light_desktop.jpg), [dark desktop](login_dark_desktop.jpg), [light 390px](login_light_390.jpg), [dark 390px](login_dark_390.jpg).
