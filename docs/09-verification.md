**Not a rubric item — the check script for the team.**

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

Nine changes landed on 2026-09-16 after a stress test of Part A against the brief.
This file is how you check each one yourself, and what to say about it if a TA asks.
Every command here was run on a clone with nothing but this repository.

Run the three gates first. They must all pass before anything below matters.

```sh
uv run pytest && uv run ruff check . && uv run mypy src
```

Expect **1170 passed**, `All checks passed!`, `no issues found in 132 source files`.

---

## Bring it up from cold

This is the sequence, and `baseline` is the new step. Do this once on the demo
machine, well before evaluation day.

```sh
uv sync
bin/setu configure          # asks for an operator username + password (14+ chars)
bin/setu provision
bin/setu seed
bin/setu baseline           # NEW — without it the system answers nothing
bin/setu up
uv run python -m src.mediator.matview --rebuild    # ~2 min, fills the dashboard
bin/setu status             # all seven HEALTHY, both engines healthy
```

---

## 1 · Cold start now reaches a working demo

**Was:** after `seed && up`, every `/lookup` returned an HTTP error — "Mapping
review incomplete" — because only accepted correspondences compile (`§8.3`) and a
fresh clone accepts none. Reaching a working system took 127 review clicks, one of
which was not clickable at all.

**Check it:**

```sh
rm -rf var/correspondences        # back to a fresh clone's review state
bin/setu baseline
```

```
declared pairings   52
already accepted    0
newly accepted      52
re-targeted         1
  MR-064  theft.scrappage.facility_name → Adverse.detail
accepted set        3e91df258884
```

Restart the mediator (`bin/setu stop mediator && bin/setu start mediator`), then:

```sh
curl -s 'http://127.0.0.1:7100/lookup?vrn=ZZ0AAA0001' | grep verdict
```

**Say this:** the gate is not bypassed. `baseline` accepts only pairings the declared
GAV rules already name, attributes them to `committed-demo-baseline` rather than a person,
and leaves the matcher's own verdicts untouched — open `/review` afterwards and the
three `H13` false friends are still rejected, 317 rows are still in the rejected band,
and only 52 are accepted. The `re-targeted` line is the honest part: `MR-064` is a
pairing the matcher only ever proposes against `Owner.owner_name`, so no amount of
clicking Accept would have produced it.

## 2 · The documented quickstart matches reality

**Check it:** [`README.md`](../README.md) and [`08-gui-demo.md`](08-gui-demo.md) both
now list `baseline` and the `matview --rebuild` step, and both explain why they exist.
Follow either verbatim from a fresh clone; you land on a working Vehicle 360.

## 3 · A timeout can no longer become a fine

**Was:** an item queued as `INSUFFICIENT_EVIDENCE` while `insurance` was down could
later be filed as an `UNINSURED` MoRTH case — even after the registry came back
holding a live policy. That is exactly what innovation claim 1 says cannot happen.

**Check it:**

```sh
bin/setu stop insurance
curl -s 'http://127.0.0.1:7100/lookup?vrn=ZZ0AAA0001' | grep verdict   # INSUFFICIENT_EVIDENCE
bin/setu start insurance
TOKEN=$(uv run python -c "from pathlib import Path;from common.apitoken import api_token;print(api_token(Path('.')))")
curl -s -X POST http://127.0.0.1:7100/stp/file -H "Content-Type: application/json" \
  -H "X-Setu-Token: $TOKEN" \
  -d '{"vrn":"ZZ0AAA0001","sighting_window":"<the queued window>","verdict":"INSUFFICIENT_EVIDENCE","actor":"operator"}'
```

Expect **HTTP 400** and:

> `INSUFFICIENT_EVIDENCE does not support an enforcement case (§17.1): refusing to file …`

**Say this:** `apply_stp` always refused to *auto*-file missing evidence. The hole was
the human path — the queue row is a snapshot, and filing it later stamped the
fall-through category `UNINSURED` on it. A reviewer may still overrule a *confidence*
hold (that is what the queue is for); they may not convert absent evidence into a
penalty. `FILEABLE_VERDICTS` in `src/mediator/stp.py` is the whole rule.

## 4 · OCR-damaged plates resolve instead of crashing

**Was:** `§12.1` stage-1 identity resolution was fully built and fully tested, and
`resolve_and_fetch` had **zero callers** in `src/`. `/lookup` called
`resolve_identity(fusion.vrn)` with no candidates, so only the exact path ever ran
and a damaged plate (H12) returned HTTP 500.

**Check it — this is the best new demo moment:**

```sh
curl -s 'http://127.0.0.1:7100/lookup?vrn=ZZOAOI15O8'                    # refuses
curl -s 'http://127.0.0.1:7100/lookup?vrn=ZZOAOI15O8&body_type=TRUCK'    # resolves
```

| Query | Result |
|---|---|
| `ZZOAOI15O8` | `not_found`, `UNRESOLVED` — *"unique candidate ZZ0AOI1508 at distance 0.6 is not corroborated — not silently accepted (§12.1)"* |
| `ZZOAOI15O8&body_type=TRUCK` | `found`, `RESOLVED` → `ZZ0AOI1508`, verdict `INSURED` |
| `ZZOAOI15O8&jurisdiction=ZZ0A` | same, corroborated by jurisdiction instead |
| `NOTAPLATE` | `not_found` — *"rto answered /candidates with no identities in the block"* |

**Say this:** two `O`↔`0` misreads cost 0.6 in confusion distance, and the anchor's
candidate block finds exactly one vehicle that close. The system still refuses it,
because closeness alone is not identity. Give it what the camera saw besides the
characters — the body type, or the capturing jurisdiction — and it accepts. That is
`§12.1` step 3, and it is the difference between matching and guessing. The wrapper
`/candidates` endpoints were already live; they are now actually called.

## 5 · The mediator's writes are operator-only

**Was:** the GUI had a login; the mediator on `:7100` had nothing. Any local process
could file a MoRTH case with one unauthenticated POST.

**Check it:**

```sh
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:7100/stp/file \
  -H 'Content-Type: application/json' -d '{"vrn":"ZZ0AAA0004","sighting_window":"x"}'
# 401

curl -s -o /dev/null -w '%{http_code}\n' 'http://127.0.0.1:7100/lookup?vrn=ZZ0AAA0001'
# 200 — reads stay open on purpose
```

**Say this:** reads are loopback-only and they *are* the demonstration, so gating them
buys nothing. Writes change what the Ministry holds. The token is **derived**, not
stored: `HMAC(GUI_OPERATOR_SECRET, "setu-mediator-api-v1")`, so there is no second
secret to distribute and holding the API token tells you nothing about the
cookie-signing key. That is key separation, and it means installs that already ran
`configure` get the gate without reconfiguring.

## 6 · The review screen can reach "complete"

**Was:** `completeness()` counted every global attribute, including `Adverse.kind` —
a constant chosen by the branch a row arrived on (`MR-057`/`MR-062`), with no column
to pair and no correspondence to accept. The panel could never read complete, no
matter what a reviewer did.

**Check it:**

```sh
curl -s http://127.0.0.1:7100/match/completeness | head -3
```

Expect `"complete": true`, `"unmapped_count": 0`.

**Say this:** the compile gate was always right — it exempts `requires_accepted=False`
rules. Only the *display* was wrong. `STRUCTURAL_ATTRIBUTES` in
`src/match/global_schema.py` names the exemption, and a test in
`tests/mapping/test_compile.py` recomputes it from `GAV_VIEWS` so it cannot drift.

## 7 · Nothing returns HTTP 500 any more

**Was:** `NeedsIdentityResolution` — a *designed* routing signal — escaped `/lookup`
uncaught as HTTP 500, filing bad input under "a source broke".

**Check it:**

```sh
for v in ZZ0AAA0001 ZZOAOI15O8 NOTAPLATE 123456 '%27%20OR%201' '<script>' 'ZZ' '9'; do
  for ep in lookup trace; do
    printf '%-14s %-7s %s\n' "$v" "$ep" \
      "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:7100/$ep?vrn=$v")"
  done
done
```

No `500` for any input. Two different mechanisms produce that, and the distinction
is worth knowing:

* **`/lookup`** mostly no longer *reaches* the malformed path at all. Fix 4 routes
  every non-exact plate through `§12.1` stage 1, which asks the anchor and answers
  `not_found` (rto answered, nothing matched) or `unavailable` (rto was silent) —
  information either way, and `200`.
* **`/trace`** has no identity stage, so a plate that will not invert is a `400`
  carrying `"kind": "malformed"`. The exception handler in `src/mediator/app.py` is
  what makes it a bad request rather than a server fault.

No SQL injection ever succeeded — every source is parameterised, and `rto` still
reports 500 registrations after the sweep — but a 500 said the wrong thing about why.

## 8 · The ablation now states its decision

[`05-matching-mapping.md`](05-matching-mapping.md) always showed that names alone
recall more than the hybrid (0.714 → 0.667, precision 1.000 throughout) and explained
the mechanism. It now also answers the question a grader will actually ask — *so why
keep the hybrid?* — in the course's own terms: the four pairs it gives up land in
`needs_review`, where a reviewer recovers them; the two `morth` shared-key pairings it
uniquely proposes would otherwise never be surfaced at all. **Trust over
completeness** (`§1.3`): a reviewer can correct an under-proposal and cannot correct a
correspondence nobody showed them.

## 9 · `PROJECT_CONTEXT.md` §9 is filled in

The brief asks for it and it was still the empty template. It now records the stack,
where each of the five stores lives, the target schema, the shared key, cold-start
commands, and what Part B inherits.

---

## Five minutes before a demo

```sh
bin/setu status                                    # seven HEALTHY, two engines healthy
bin/setu inspect ZZ0AAA0009                        # five names, five spellings
bin/setu heterogeneity | head -30                  # H1..H13 against live stores
uv run python -m src.match.report | head -12       # precision 1.000 recall 0.667
curl -s 'http://127.0.0.1:7100/lookup?vrn=ZZ0AAA0001' | grep verdict
```

If `status` shows anything but seven `HEALTHY`, run `bin/setu up` again. If a lookup
returns "Mapping review incomplete", someone deleted `var/correspondences` — run
`bin/setu baseline`. If the dashboard is empty, run the `matview --rebuild` line.

`var/` is rebuildable and gitignored; `bin/setu seed` does **not** destroy the accepted
correspondences, so re-seeding before a demo is safe.
