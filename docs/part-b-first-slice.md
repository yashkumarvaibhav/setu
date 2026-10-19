# Typed ranked search and one ANPR edit

Historical first-slice instructions. Current matching covers all five registries; see
[matching in both directions](part-b/matching.md) for the current contract and controls.

This first Part B slice covers **RTO and ANPR only**. Use the shared image and the
existing [four-laptop startup commands](../README.md#four-laptop-demo--windows-linux-or-macos-with-docker).
Rebuild/re-export the image after upgrading, and load that same image on the source
laptops. Start main, RTO and ANPR; the other sources need not be attached for these pages.
The existing five-source schema review, 360 and enforcement gates still apply on their
own screens. These ranked results never establish identity or file a case.

## Attach with optional write access

1. On the **ANPR laptop**, display its independently generated private write key:

   ```bash
   docker compose -f compose.demo.yaml exec anpr python -m manage.container write-token anpr
   ```

   This explicit command prints the key to that source host's terminal. Do not paste it
   into a shell command, URL, chat, screenshot or log. The application never logs it.
   The key is created automatically when the ANPR wrapper first starts and survives
   normal restarts in `var/private/anpr.write-key` (mode 0600).
2. Sign in at <http://127.0.0.1:7200>, choose **Find vehicles → Sources**, choose `anpr`,
   enter its private IP and paste into the optional **Write key** password field.
   **Attach source** clears the field. Only **Write access configured** is returned.
3. Attach `rto` with its private IP and the key blank. Reads work without write access.
   Blank preserves a previously configured key only for the same source and endpoint.
   Replacing an endpoint drops its old key; a rejected supplied key leaves reads available
   with **Write key rejected: read-only**. Main stores only source API capabilities in
   its private `var/private/write-access.json`, never database passwords.

Source attachment uses the existing runtime attachment implementation. Addresses and
source capabilities are retained in main's volume across Compose down/up. Never remove
volumes with `down -v` unless discarding edits, audits and keys deliberately. The legacy
Demo reset replaces source data and discards plate corrections; do not reset to refresh.

This small GUI
form does not run the Part A all-five mapping/count bootstrap: the existing README
`connect` CLI workflow still owns that baseline. Read-only CLI attachment remains valid.

## Typed search and reviewed edit

1. Open `/match`, type `ZZOAAAOOO1` and choose **Find vehicles**. `ZZ0AAA0001` is among
   the ranked RTO candidates. Even a plausible exact plate runs approximate matching.
   Expand the evidence for raw plates, native keys/values, per-pair distance/similarity,
   source observation time/digest, mapping/transforms and configuration/completeness.
2. Open `/data`. The available relation is **ANPR / plate_reads**. Open an existing
   **Edit record**, note its `read_id` and original `plate_text`, and read its history.
3. Change **After plate_text** to `ZZ0AAA0001`, enter a reason, check the before/after
   confirmation, choose **Save plate_text**, and confirm the dialog. The current row
   and its audit reload. Search again: that read appears with the edited raw spelling.
4. Change it to `ZZ0AAA0002` and search again: the read's raw evidence changes. Restore
   the original value in the same reviewed way. Raw formatting/noise is preserved.

Only an existing ANPR `plate_text` is editable. Insert/Delete, context editing, Undo,
images/OCR, other-source matching/editors and benchmark-selected scoring land later.
The original row remains in the before/after audit; this edit is distinct from merely
changing query text. New OCR hypotheses/correction fields belong to the later OCR slice.

A stale row hash returns **Record changed; reload before saving**. The hash covers the
whole read, so a direct change to another read field also invalidates an editor. The
source commits the row and ordinary before/after audit in one SQLite transaction.
No automatic replay or exactly-once delivery guarantee exists. On a lost/error response,
**Write outcome unknown: reload the record before acting** retains the draft and disables
Save. Read **Reload current record and audit**; inspect both before making a fresh action.
Failure to read the audit keeps Save blocked. There is no operation/reconciliation endpoint.

## Independent direct SQLite edit (ANPR host only)

Open read `1` in the editor first and leave that form open. Run this on the source-owning
laptop, after noting its original spelling. Change `read_id` if using another existing read.
The command contains no database password or write key.

```bash
docker compose -f compose.demo.yaml exec -T anpr python - <<'PY'
from pathlib import Path
from sources.settings import load_settings
from sources.anpr.store import connect
root = Path('/opt/setu')
with connect(load_settings(root).anpr_file(root)) as conn:
    conn.execute('UPDATE plate_reads SET plate_text=? WHERE read_id=?', ('ZZ0AAA0002', 1))
print('Committed synthetic ANPR edit. Run the next search now; no restart or reseed.')
PY
```

The very next completed `/match` search sees that committed spelling. Save from the
older open editor fails with the stale-record message. Reload the row/history, inspect
it, and restore the noted original with the GUI. Alternatively repeat the source-local
command with that original string. Direct edits have no fabricated application audit.

## Completeness and method limits

`config/record-matcher.toml` is separate from the Part A schema matcher. This provisional
baseline uses exhaustive OCR-weighted Levenshtein: insertion/deletion and other substitutions
cost 1.0; O/0, I/1, S/5, B/8, Z/2 substitutions cost 0.3 in either direction; threshold is
distance ≤ 2.0. Similarity is `1 - distance / max(comparison lengths)`, not a probability.
Comparison uppercases and retains ASCII letters/digits; source raw values are retained.
No state-prefix gate, exact-input shortcut, top-8 or top-256 limit applies. Every threshold
RTO vehicle and its threshold ANPR evidence from the returned snapshots is offered.
Missing typed make/model/colour/jurisdiction is explicit and supplies no corroboration.
Method selection and accuracy claims wait for the later labelled benchmark.

Each search makes one fresh consistent snapshot/source and discards its working data.
RTO projects registration/owner/fitness/hypothecation under one repeatable-read transaction;
ANPR projects cameras/observed_vehicle/plate_reads under one SQLite read transaction.
Each source caps the **combined** projection at 10,000 rows, observing one extra row to
detect overflow. Capped data displays **Results incomplete: source row cap exceeded**;
a stopped/unattached RTO displays **Results incomplete** and **RTO no response**. Neither
becomes **No matching vehicles**. ANPR failure leaves any returned vehicle rankings
available with incomplete evidence. No globally simultaneous cross-laptop snapshot is claimed.

To check outage/recovery on the RTO laptop:

```bash
docker compose -f compose.demo.yaml stop rto
# Search again and inspect incomplete/no response; then:
docker compose -f compose.demo.yaml up -d --wait rto
```

Repeat search, data edit and source states in both themes, using the keyboard. Existing
loading feedback, token styles, focus rings and navigation remain. For regression checks:

```bash
uv run pytest tests/record_match
uv run pytest && uv run ruff check . && uv run mypy src
```
