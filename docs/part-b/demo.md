# Part B deployment and live-mutation gate

Use the [README four-laptop runbook](../../README.md#four-laptop-demo--windows-linux-or-macos-with-docker)
for Windows PowerShell, Linux and macOS commands. It covers a new clone, existing Part A
volumes, each laptop's roles, source-owned keys, GUI attachment and direct mutations.
[Native hosting](../distributed-hosting.md#native-part-b-upgrade) retains the existing
uv-managed installation; `bin/setu demo-data <source>` is now an insert-only native command.

## What this gate proves

The test deployment runs real wrappers, PostgreSQL, MariaDB, separate SQLite stores and
MoRTH JSON in containers with independent role volumes. Main joins a synthetic campus
bridge, has only scoped HTTP write capabilities and receives no database credential.
Each SQL engine has a separate private network. Test role addresses stay fixed across
container recreation, modelling laptop host IPs. SQL and mediator ports are unpublished;
the local test driver uses only loopback 7101–7105/7200. No Docker socket is mounted.

The GUI mutation path signs in, submits the actual CSRF-protected `/data/review` and
`/data/save` forms and follows current-record/history readback. The direct path commits
native SQL/SQLite or a lock-cooperating, validated atomic JSON replacement in the owning
source container. This is real GUI-form HTTP integration, not a claim that 30 browser
click sequences were performed. A separate browser smoke checks dense result rendering.

The machine-readable [deployment evidence](deployment-evidence.json) records the final
revision, matrix cells, lifecycle checks, source payloads and measured samples. Historical
Part A-to-Part B upgrade results are separate from final-image repeat migration/install
checks. Earlier failed driver trials and the initial gzip mock/header failure are not
counted as passing final runs. Frozen matcher `setu-0068-mix3-1` retains similarity 0.8;
no matches, evidence arrays or source rows below the declared cap are cut for performance.

## Reproduce on a developer checkout

The demo-day commands need only Docker/Git/browser. The complete automated developer gate
also uses the repo's existing uv development environment. Use a separate clean checkout;
`setup` refuses to overwrite an existing gate configuration. Test volumes are named
`setu-gate-0071-*`, separately from both native `setu_*` and demo `setu-demo_*` state.

```sh
uv sync
docker build -t setu-demo:local .
uv run python tools/deployment_fresh.py --project setu-gate-final-fresh-0071
uv run python tools/deployment_gate.py setup
uv run python tools/deployment_gate.py matrix
uv run python tools/deployment_lifecycle.py
uv run python tools/deployment_metrics.py
uv run python tools/deployment_gate.py stop
```

For the historical upgrade trial, build a disposable Part A image from commit `e53eebe`
(the old portable runtime) in a separate checkout, tag it `setu:part-a-gate`, then use
`uv run python tools/deployment_gate.py setup --legacy-image setu:part-a-gate` instead of
plain setup. This starts legacy stores, makes a named legacy edit and custom MoRTH
document, then upgrades in place and installs Part B fixtures. The old checkout belongs
outside this app directory; do not reset or switch a teammate's working installation.

After the gate is running, all direct commands below execute **inside the owning registry**.
Remove `--pause` for unattended insert/modify/delete plus exact projection restoration:

```sh
docker compose -f compose.demo.yaml exec anpr python -m manage.part_b_verify mutations --source anpr --path direct --pause
docker compose -f compose.demo.yaml exec insurance python -m manage.part_b_verify mutations --source insurance --path direct --pause
docker compose -f compose.demo.yaml exec rto python -m manage.part_b_verify mutations --source rto --path direct --pause
docker compose -f compose.demo.yaml exec theft python -m manage.part_b_verify mutations --source theft --path direct --pause
docker compose -f compose.demo.yaml exec morth python -m manage.part_b_verify mutations --source morth --path direct --pause
```

These are production-demo service names. The developer gate instead uses
`docker compose -p setu-gate-0071 -f var/gate-0071/compose.json exec ...`.
The probe prints `search_plate` after every commit. Search that value in both directions
at `/match` and `/match/records`; after Delete its named row is absent, while independent
approximate matches may remain. `PARTB-GATE-0071`, ANPR read `990071` and RTO
`ZZ0PBA0071`/`ZZ9PBA9971` are disposable probe keys. The probe stops on collisions or an
independent change; inspect before another action. Its noisy raw plate can fall below
0.8 against a different canonical query, so use the printed value for visibility checks.

For literal editable statements, see [raw SQL, SQLite and locked JSON](direct-edits.md).
Those advanced shell examples use POSIX syntax; the shipped commands above work in
PowerShell too and need no host Python or database client. Direct writes have no invented
application audit. To demonstrate the authenticated owning-wrapper path without the GUI,
replace `--path direct` with `--path api`; it uses the source's private key locally.

## Expected visible behavior

A new main starts before its peers and reports five **no response** states. Attach a
registry by name/private IP and optional **Write key** once in Sources. A blank key gives
read-only access on a new endpoint; a blank field on the same endpoint retains the stored
key. A rejected key leaves reads available. Keys clear after submission, remain server-side
and are never echoed, prefilled or placed in browser storage. Endpoint replacement clears
an old key unless a new one is supplied.

Every completed search fetches one new snapshot from each wrapper and rebuilds its
request-local projections/indexes/TF-IDF. Save/Delete/Apply/Undo read the current owning row
and history; Refresh results reads direct changes without restart, reattachment, reseed,
count/profile recapture, TTL or manual index rebuild. The source metadata carries current
observation time, digest, native locator, hash and completeness. Sources do not share a
single global instant across laptops.

The matrix covers five sources × insert/modify/delete × GUI/direct, in both matching
directions. Value-only edits retain row counts; the direct MoRTH replacement retains file
size too. Separate lifecycle checks cover all-source stale Save and Undo conflicts after
direct edits, normal inverses, current cleansing snapshots and request-local TF-IDF refits.
Stored ANPR image HTTP, local OCR, correction search, reviewed cleansing Apply and audited
Undo are exercised with synthetic data. Restart/recreation compares rows/cases, audit,
images, keys, attachments and main knowledge; transfer guidance is in
[state-transfer.md](state-transfer.md).

Stop insurance alone and refresh: **Results incomplete**, insurance **no response**.
Restart it without reattaching. An answered-empty theft store is a separate `empty` state.
A 10,001-row theft store returns at most 10,000 rows with `row_cap`, incomplete results in
both directions and partial score-distribution/TF-IDF coverage. Restoration is checked.

A dropped acknowledgement after a real committed write yields **Write outcome unknown**,
one source write and explicit current-record/audit readback before a compensating action.
There is no automatic resend. MoRTH's observed audit append failure yields **Record
changed; audit failed — reload and inspect**. Its changed document has no new audit and no
automatic inverse; the test inspects it and removes only its disposable fixture manually.
Atomic document replacement plus later audit append is not crash-atomic data-and-audit.

## Measurement boundary

The JSON publishes three fresh-snapshot samples per query locally and under a 10 Mbit/s
aggregate compressed-ingress / 40 ms response-delay model, plus three full GUI HTTP samples
per query on final code. This model paces real HTTP bytes in a test transport; it is **not a
physical Wi-Fi measurement**. Timings include actual source scans and current index/statistic
construction. Source snapshot bytes cross the simulated campus link; GUI response bytes
travel over console loopback. The earlier GUI baseline has one sample per query and is
labelled accordingly, so before/after differences are descriptive, not a statistical claim.

### Final observed results

Final runtime `7cff54d` passed **30/30 mutation cells in both directions**, all five source
upgrade/install retention checks, all five stale-save/direct-edit Undo conflicts, 15 normal
insert/modify/delete inverses, current cleansing/TF-IDF checks and the full lifecycle gate.
Ten owning-container direct/API probe runs restored their baselines. All 31 nonempty role
combinations passed Compose graph checks; representative combinations and cold starts ran
in real containers. The final image contained 202 Python files identical to the checkout.

Complete verification: **1,675 pytest tests passed in 1,164.06 s**, with two existing
deprecation warnings; Ruff passed; mypy passed for 202 source files. The full test receipt
names its exact revision; subsequent edits are documentation/evidence only. Native state
was restored afterward: **4,428 files/.env exact**, five PostgreSQL COPY blocks and three
MariaDB INSERT groups equal, source credentials reading 500 registrations and 620 policies.

Full GUI HTTP timings (body receipt/JSON parsing included), same frozen threshold and
candidate counts. Earlier measurements have **n=1** per query; final measurements have
**n=3** per query. This is a descriptive before/after comparison:

- `ZZOABA006O`: 2.634 s before → **1.576 s median** after (1.409–2.085 s), 4 candidates retained.
- `ZZ0AAA0001`: 25.670 s before → **15.373 s median** after (15.090–16.334 s), 153 candidates retained.

The dense final GUI response is 16.255 MB decoded and approximately 1.592 MB gzipped;
it remains on console loopback and is paged locally. Its 153 candidates, 151 RTO anchors
and 255,565 evidence links remain complete. No threshold, score weights or result set was
reduced for these timings. The earlier single dense GUI sample was 16.255 MB / 1.592 MB too.

Fresh-snapshot/scoring medians (n=3 each, actual scans/statistic builds included):

- `ZZOABA006O`: **1.401 s local**, **1.996 s** with the 10 Mbit/s / 40 ms constrained-link model.
- `ZZ0AAA0001`: **13.792 s local**, **14.237 s** with the 10 Mbit/s / 40 ms constrained-link model.

All five wrapper snapshots total **4,815,414 decoded bytes → 901,304 wire bytes** (81.3% smaller). Each measured search received exactly one complete response per source, all with `Content-Encoding: gzip` and `Vary: Accept-Encoding`. A representative final dense-query sample:

- `anpr`: 8,421 rows; **3,455,626 → 677,047 bytes**; snapshot HTTP 712.5 ms.
- `insurance`: 754 rows; **343,713 → 55,170 bytes**; snapshot HTTP 210.0 ms.
- `rto`: 1,830 rows; **796,302 → 131,652 bytes**; snapshot HTTP 267.1 ms.
- `theft`: 241 rows; **105,498 → 18,304 bytes**; snapshot HTTP 27.6 ms.
- `morth`: 257 rows; **114,275 → 19,131 bytes**; snapshot HTTP 57.6 ms.

The snapshots are query-independent projections, so the noisy query transfers the same
source data; timestamp encoding causes only small byte variations, retained in the JSON.
The frozen combination uses exhaustive verification with exact rejection bounds rather
than an unproved blocking shortcut. Request-local TF-IDF is rebuilt; index/statistic cost
is included. These n=3 samples are not a production SLA or physical network acceptance.

## Physical and platform acceptance

Local Linux x86-64 containers and the local browser were exercised. Windows/macOS/ARM
hardware, real four-laptop radio conditions, OS firewall behavior and physical cross-OS
volume transfer were not exercised by this gate. The literal runbook is ready for an owner
rehearsal; these physical checks remain separate acceptance work. No real photograph or
real registry data was used. No requested functional capability is excluded by this gate.
