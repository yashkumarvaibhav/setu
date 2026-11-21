# Setu

**Setu** answers one question about a vehicle on the road — *is it insured right now?* — by
querying five autonomous, mutually inconsistent registries at the moment the question is asked,
rather than by copying them into a warehouse. It returns a single integrated Vehicle 360 view in
which every value still carries the source it came from, the mapping rule that produced it, and
the transforms it passed through. When the evidence does not support a verdict — because a
registry timed out, not because it held nothing — Setu says so instead of guessing.

*Setu* means *bridge*. Five registries were built in isolation by five authorities that never
agreed on a column name; this is the bridge, and it is built to show its working.

---

## The assignment

**CSE656 — Information Integration and Applications · Project 1 (identification of uninsured
vehicles) · Parts A and B.**

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | Member |
| Priyanshu | MT25077 | Member |
| Pinaksh Kumar Jha | MT25075 | Member |

---

## The five sources, and why they are five

Each source is a separate store on a separate engine, behind its own process on its own port,
owned by a different fictional authority. They disagree on the name of the registration number,
on how its value is spelled, on date format and on status vocabulary — which is the point. A
single database with five schemas would be simpler and would answer none of the questions the
project is about.

| Source | Authority | Store | Wire format | Port |
|---|---|---|---|---|
| `anpr` | State Traffic Police | SQLite | JSON | 7101 |
| `insurance` | Insurance Information Bureau | MariaDB | **XML** | 7102 |
| `rto` | Department of Transport | PostgreSQL | JSON | 7103 |
| `theft` | Crime Records & Scrappage | SQLite | **CSV** | 7104 |
| `morth` | Ministry of Road Transport & Highways | filesystem JSON | JSON | 7105 |

That is **four storage technologies across five isolated stores** — the isolation is what the
assignment asks for, and claiming a fifth engine would be padding.

The mediator holds **no database credentials at all**. It reaches every source through that
source's wrapper API, which is why "autonomous sources" is a fact about this codebase rather
than a claim in a report.

## Ports

The single-machine setup binds to `127.0.0.1`. In the four-laptop Docker demo a registry
publishes its wrapper port so its peers can reach it over the Wi-Fi; the operator console
stays on `localhost`, and the databases stay inside Docker with no published ports at all.
All wrapper reads expose synthetic data. All five registries support authenticated native
editing, cleansing Apply, audit and conditional Undo; main reaches them only over HTTP.

| | |
|---|---|
| GUI | 7200 |
| Mediator | 7100 |
| Wrappers | 7101 `anpr` · 7102 `insurance` · 7103 `rto` · 7104 `theft` · 7105 `morth` |
| PostgreSQL (native development host port) | 7106 |
| MariaDB (native development host port) | 7107 |

Native development publishes the two SQL engines on loopback 7106/7107. The portable
Compose demo leaves SQL unpublished; 5432/3306 are internal container ports only.

---

## Four-laptop demo — Windows, Linux or macOS with Docker

**Shortcut:** `bin\setu-demo.cmd` (Windows) and `bash bin/setu-demo.sh` (Linux/macOS) run
sections 1–4 below for you, one command per laptop, and attach every registry with its
write key. See [docs/demo-day-setup.md](docs/demo-day-setup.md). The manual runbook that
follows is what they automate, and remains the fallback.

This is the **Part B runbook**. Each laptop needs the Git and Docker/Compose already
used for Part A, plus a browser on the console laptop. Python 3.12, uv, Tesseract,
OpenCV, Pillow and the SQL clients run inside the one image; install none on the host.
Windows uses PowerShell and Docker Desktop in Linux-container mode; macOS uses Terminal
and Docker Desktop; Linux uses its terminal and Docker Engine with Compose. Start Docker
first. `git --version` and `docker compose version` must work. Setup links if needed:
[Windows](https://docs.docker.com/desktop/setup/install/windows-install/),
[macOS](https://docs.docker.com/desktop/setup/install/mac-install/),
[Linux](https://docs.docker.com/engine/install/).

### 1. Everyone clones or updates, then builds the same image

Fresh checkout, using your existing GitHub access:

```sh
git clone https://github.com/yashkumarvaibhav/setu.git
cd setu
docker build -t setu-demo:local .
```

Existing Part A checkout: **keep the same directory, project name, `.demo/` and Docker
volumes**. Stop, pull and rebuild. Never add `-v`, run `seed`, delete a marker, or run
`configure` again during an upgrade. Native users stop `bin/setu down` before Docker
uses these ports; native and Docker stores are separate installations.

```sh
docker compose -f compose.demo.yaml --profile "*" down
git pull --ff-only
docker build -t setu-demo:local .
```

One image serves every role and any nonempty registry combination. First start creates
only the named sources, their private keys/audits and synthetic images. A populated
volume is migrated in place, never automatically reseeded. Cold ANPR image generation
may take several minutes; its health check allows four minutes before counting failures.
Main allows three minutes for initial health, with up to 60 seconds for each main service
to finish cold imports.

### 2. Commands by host role, including Part A volume upgrades

The example deployment uses one console host and three additional registry hosts.
Move or combine roles as needed; each registry remains isolated.
All command blocks in this section work unchanged in PowerShell, Linux and macOS.
For **new volumes**, just run the first `up` command: Part B fixtures install automatically.
For **existing Part A volumes**, run the complete block once: `up` migrates, `stop` pauses
only the owning wrapper, `run --rm ... demo-data` adds synthetic Part B rows, and the last
`up` resumes it. SQL engines remain available during the insert-only install. Repeating
an untouched install inserts zero rows. If a demo key was edited, installation refuses
the collision and preserves it; inspect that record rather than resetting the volume.

**Console host — main, ANPR and theft.** Keep the existing `.demo/runtime.env`. On a new console
only, create it with section 3 first.

```sh
docker compose --env-file .demo/runtime.env -f compose.demo.yaml up -d --wait main anpr theft
docker compose -f compose.demo.yaml stop anpr theft
docker compose -f compose.demo.yaml run --rm anpr demo-data anpr
docker compose -f compose.demo.yaml run --rm theft demo-data theft
docker compose --env-file .demo/runtime.env -f compose.demo.yaml up -d --wait main anpr theft
```

**Insurance host.**

```sh
docker compose -f compose.demo.yaml up -d --wait insurance
docker compose -f compose.demo.yaml stop insurance
docker compose -f compose.demo.yaml run --rm insurance demo-data insurance
docker compose -f compose.demo.yaml up -d --wait insurance
```

**RTO host.**

```sh
docker compose -f compose.demo.yaml up -d --wait rto
docker compose -f compose.demo.yaml stop rto
docker compose -f compose.demo.yaml run --rm rto demo-data rto
docker compose -f compose.demo.yaml up -d --wait rto
```

**MoRTH host.**

```sh
docker compose -f compose.demo.yaml up -d --wait morth
docker compose -f compose.demo.yaml stop morth
docker compose -f compose.demo.yaml run --rm morth demo-data morth
docker compose -f compose.demo.yaml up -d --wait morth
```

To host a different combination, name it in the same command, for example
`docker compose -f compose.demo.yaml up -d --wait insurance morth`. They retain separate
stores, processes, keys and ports. A source host needs no peer address or operator login.

### 3. New console only: choose the existing operator login mechanism

Skip this on a console that already has `.demo/runtime.env`. The password is typed twice,
hidden, and must have at least 14 characters. The resulting file contains only the GUI
login verifier and main's signing secret, never a registry database credential.

**Windows PowerShell:**

```powershell
mkdir .demo
docker run --rm -it -v "${PWD}/.demo:/output" setu-demo:local configure
```

**Linux/macOS:**

```sh
mkdir -p .demo
docker run --rm -it --user "$(id -u):$(id -g)" -v "${PWD}/.demo:/output" setu-demo:local configure
```

Now use the console host's `up` command in section 2. Open <http://127.0.0.1:7200>, log in and open
**Find vehicles → Sources**. A new main starts with five **no response** states and can
open before the other laptops start. Part B `/match` works independently of Part A schema
review: before attachment it says **Results incomplete**, not an insured/uninsured verdict.

### 4. Each registry host displays its own write key and Wi-Fi address

Run only the lines for registries this laptop owns. Share keys privately with the console
operator; do not paste them into URLs, shell arguments, screenshots, source files or logs.

```sh
docker compose -f compose.demo.yaml exec anpr python -m manage.container write-token anpr
docker compose -f compose.demo.yaml exec theft python -m manage.container write-token theft
docker compose -f compose.demo.yaml exec insurance python -m manage.container write-token insurance
docker compose -f compose.demo.yaml exec rto python -m manage.container write-token rto
docker compose -f compose.demo.yaml exec morth python -m manage.container write-token morth
```

Read the host's Wi-Fi IPv4: Windows `ipconfig` (**Wireless LAN adapter Wi-Fi**), Linux
`ip -4 address` (`wlan…`/`wlp…`), macOS `ipconfig getifaddr en0` (try `en1` if empty).
Ignore Docker/WSL/loopback addresses. On the console's Sources page, select the registry,
enter that private IP and its key in the optional **Write key** password field, then
**Attach source**. Repeat for all five, including ANPR/theft at the console host's own Wi-Fi IP.
Wrapper ports are chosen automatically: 7101–7105. GUI stays on loopback 7200;
mediator and SQL ports are unpublished in this Compose deployment.

Expected result: **Write access configured**, with that source answering. The key field
clears; reload shows configured/not-configured, never the key. Empty means read-only on a
new endpoint and preserves the existing key for the same endpoint. A wrong key shows
**Write key rejected: read-only** while reads still work. Replacing an endpoint clears
its old key unless a new one is supplied. No separate terminal authorization is required.
If attach fails, check the owning host's wrapper health and private firewall rule; campus
Wi-Fi can block peers. Do not disable the whole firewall or assume a ping proves HTTP.

### 5. Run the Part B demonstration

The [Part B walkthrough](docs/part-b/rehearsal.md) covers inputs, matching, source
mutations, cleansing and verification. Recorded results and limits are in
[rehearsal-results.md](docs/part-b/rehearsal-results.md).

At **Find vehicles**, type `ZZOABA006O` and inspect raw alternatives and completeness.
Use ANPR read `900060` for stored-image OCR, or upload a transient JPEG/PNG, retain raw
hypotheses and optionally enter a manual correction with its reason. Image evidence
travels from the owning ANPR wrapper over HTTP; OCR runs locally on main. Edited legacy
reads without reconstructible images say unavailable rather than receiving invented evidence.

Open **Registry data** (`/data`) and select any of the five sources. Insert a synthetic
row, review the before/after and save; modify it, then delete it. Keep required FK values
from the owning registry. `/audit` shows source-local history and **Undo change**.
At `/cleanse`, scan current data, review supported corrections, Apply explicitly, then
Undo from the audit. A later direct edit makes an old Save/Undo conflict. A timeout says
**Write outcome unknown**: reload that record and its audit before another action.
MoRTH additionally discloses **Record changed; audit failed — reload and inspect**:
its atomic document replacement and later audit append are separate operations, so that
gap has no automatic Undo. Approximate matches never merge identities or file cases.

Each source host can demonstrate direct committed edits while its wrapper keeps serving:

```sh
docker compose -f compose.demo.yaml exec anpr python -m manage.part_b_verify mutations --source anpr --path direct --pause
docker compose -f compose.demo.yaml exec insurance python -m manage.part_b_verify mutations --source insurance --path direct --pause
docker compose -f compose.demo.yaml exec rto python -m manage.part_b_verify mutations --source rto --path direct --pause
docker compose -f compose.demo.yaml exec theft python -m manage.part_b_verify mutations --source theft --path direct --pause
docker compose -f compose.demo.yaml exec morth python -m manage.part_b_verify mutations --source morth --path direct --pause
```

Each command uses only its owning store, prints the exact plate to search after each
insert/modify/delete, and reports `baseline_restored: true` at the end. Search that raw
plate at `/match` and `/match/records`, then **Refresh results** at each pause. After Delete,
its named row disappears; independent approximate matches can remain. Probe keys are
reserved (`PARTB-GATE-0071`, read `990071`, RTO `ZZ0PBA0071`/`ZZ9PBA9971`); collision or an
independent modification stops the probe for inspection. Direct writes create no fictitious
application audit. [Literal native SQL/SQLite/locked JSON](docs/part-b/direct-edits.md) and
[reproducible container evidence](docs/part-b/demo.md) explain both paths and restoration.

Stop insurance on its host, refresh both directions and see **Results incomplete**, insurance
**no response**. Start it again without reattachment:

```sh
docker compose -f compose.demo.yaml stop insurance
docker compose -f compose.demo.yaml up -d --wait insurance
```

An answered-empty snapshot is separate from that outage. A 10,000-row cap hit says
**Results incomplete: source row cap exceeded** and cannot claim exhaustive matches.
Every refresh reads one new compressed snapshot from each source and builds current
request-local indexes/statistics. No reseed, restart, cache expiry or manual rebuild is needed.
Dense `ZZ0AAA0001` uses the frozen live threshold and keeps all evidence behind local display
pages. [Measurements and physical-acceptance status](docs/part-b/demo.md) state what was run.

Part A schema review, Vehicle 360, counts and case filing remain available. On a new main,
after all five GUI attachments, this one-time command installs its initial mappings/counts
(replace the example with the console host's Wi-Fi IP). It preserves the already attached write key:

```sh
docker compose -f compose.demo.yaml exec main python -m manage.container connect anpr 10.20.30.11
```

It can take a few minutes and reloads the mediator once for those initial mappings. This
is not a prerequisite for Part B matching/editing, and is never a refresh step after data
changes. See the [Part A walkthrough](docs/08-gui-demo.md) for the original federation views.

### 6. Stop, restart, inspect and move state

```sh
docker compose -f compose.demo.yaml ps
docker compose -f compose.demo.yaml logs --tail 50
docker compose -f compose.demo.yaml --profile "*" down
```

Do not add `-v`: that deletes source rows, cases, audits, images and capabilities, and main's
review/rules/configuration. On restart, use the same section 2 `up` line, without repeating
demo installation. Attachments and keys persist. [State transfer](docs/part-b/state-transfer.md)
lists each source's complete volumes and archive/restore commands. Starting an empty registry
on another laptop creates a fresh synthetic store; pointing main at it does not move history.

Native installation remains supported below and in [distributed hosting](docs/distributed-hosting.md).
Its new `bin/setu demo-data <registry>` command migrates/adds Part B data only to a stopped,
locally owned source. Docker is the supported demo-day path on all three host OS families.

---

## Running it

### Prerequisites

For the native single-machine commands below, install Git, uv and Docker with Compose.
PostgreSQL and MariaDB run as
containers under the compose project `setu`; you do not install either. Python is not a
prerequisite either — [`uv`](https://docs.astral.sh/uv/) fetches its own CPython 3.12, so the
system Python is never used.

```sh
docker compose version     # v2.x
curl -LsSf https://astral.sh/uv/install.sh | sh    # if uv is not present
```

### Commands

```sh
uv sync                 # create the environment from uv.lock
bin/setu configure      # choose the operator login; generate this install's secrets
bin/setu provision      # create the five isolated stores (idempotent)
bin/setu seed           # NEW install only: replace the five synthetic source stores
bin/setu demo-data anpr # add Part B fixtures to a stopped owned store, without reseeding
bin/setu demo-data theft
bin/setu demo-data insurance
bin/setu demo-data rto
bin/setu demo-data morth
bin/setu baseline       # accept the declared GAV pairings (required — see below)
bin/setu up             # start all seven services: 5 wrappers + mediator + GUI
uv run python -m src.mediator.matview --rebuild   # counts for the dashboard (~2 min)
bin/setu status         # health of each, with the engine and database it owns
bin/setu inspect ZZ0AAA0009   # five column names and five spellings, unnormalized
bin/setu stop <name>    # kill one source, to watch the mediator degrade honestly
bin/setu start <name>   # bring that source back (§21 step 9)
bin/setu down           # stop services; engine volumes survive
```

`configure` prompts for the operator username and password without echoing the password. It
stores only a salted password verifier, generates independent database and cookie-signing
secrets, and creates the gitignored `.env` with mode `0600`. There is no bundled login or
database password. `provision` and `up` fail closed with a configure-first message if the file is
missing, incomplete, or readable by another user.

`baseline` is not optional, and the reason is the design rather than an oversight. Only
**accepted** correspondences compile into mappings (`§8.3`), so a fresh clone — whose
accepted set is empty — refuses every relation and the mediator answers nothing at all.
That refusal is the gate working.

`baseline` restores the committed demonstration catalog, and it is the same
`restore_demo_mapping_baseline` the GUI's demo control calls — one implementation, two
entry points, because a clone that cannot yet reach a browser still has to get there.
It accepts only pairings the declared GAV rules name (56 of them, `MR-001`…`MR-071`), so
it cannot enlarge the mapping; it leaves the `H13` rejections and the `needs_review` band
untouched; and it attributes every row to `committed-demo-baseline` rather than to a
person, so `/review` still shows the matcher saying no and the ledger still tells a
shipped baseline from a reviewer's own decision. One pairing (`MR-064`) is never proposed
against its target at all and is reached by an attributed edit — which is why clicking
Accept through the whole queue does not finish the job by hand.

`matview --rebuild` fills the counts table the enforcement dashboard reads. Skip it and
the dashboard correctly reports that it has never been built — honest, but empty.

### Stop Setu and release its ports

Always stop Setu from the same checkout before deleting, moving or recloning its directory:

```sh
bin/setu down
bin/setu status
ss -ltnp '( sport >= :7100 and sport <= :7107 ) or sport = :7200'
```

`down` stops the seven Python services and the two database containers. It is silent on success
and preserves the PostgreSQL and MariaDB volumes and all five stores for the next `up`. In the
following `status`, the seven services should be `down` and both engines should be `stopped`; the
`ss` command should print only its header because ports 7100–7107 and 7200 are free.

If the directory was deleted or recloned while Setu was still running, its old Python processes
can outlive the PID files that let `bin/setu down` identify them. Inspect every remaining listener
before terminating it; never use a broad `pkill` or kill an unverified process:

```sh
ss -ltnp '( sport >= :7100 and sport <= :7107 ) or sport = :7200'
stale_pid=652035  # replace with one PID reported by ss
ps -fp "$stale_pid"
kill "$stale_pid"  # only if ps identifies a Setu service from the old checkout
```

Repeat the inspection for each remaining Setu listener, then run `bin/setu down` and the `ss`
check once more. Do not use `bin/setu teardown`, `bin/setu provision --reset`, or
`docker compose down -v` merely to stop the app: those commands remove Setu data or volumes.

Then open <http://127.0.0.1:7200> or <https://setu.yashkumarvaibhav.me>. The
public page explains the project. Search, Vehicle 360, federation trace,
schema-match review and the enforcement dashboard sit behind the single
operator login. The Part A report is [`docs/README.md`](docs/README.md).

### Verifying

```sh
uv run pytest && uv run ruff check . && uv run mypy src
bin/secret-scan        # redacted Gitleaks scan of every reachable commit
```

The history scan uses a version-and-digest-pinned Gitleaks container, extends its provider rules
with Setu's generic credential names, and always redacts matched values. Do not paste credentials
into issues, commits, command-line flags, test fixtures, or documentation; run `configure` on
each clone instead.

### What is in this repository

Seven services on loopback: five wrappers, the mediator, the GUI. Five isolated
stores across four technologies. A seeded synthetic corpus (`bin/setu seed`).
A hybrid matcher with published precision and recall. GAV mapping. Federated
Q1–Q4. A verdict engine that will not confuse a timeout with an empty answer.
Screenshots of every GUI screen in both themes live under `docs/screenshots/`.

---

## Notes

All data in this repository is **synthetic**. Plates come from a reserved test block declared in
the generator; no real plate, person, policy, FIR, chassis number or mobile number appears here
or ever will. It is coursework modelling a government system, not a government system.

Part A is deterministic end to end: no LLM, no embeddings, no learned weights inside the
product. The matcher's weights are hand-set and published in the UI, so that Part A is the
baseline the later parts are measured against.

## Alternative native distributed deployment

For a console/ANPR/theft host and separate insurance, RTO and MoRTH hosts,
follow [the native host-role guide](docs/distributed-hosting.md).
`bin/setu join <role> --yash <IP> --pinaksh <IP> --harsha <IP> --priyanshu <IP>`
records the address list in gitignored `config/services.local.toml`; all-local remains
the default. `bin/setu seed-local --yes` initializes only owned stores;
`bin/setu up`/`status`/`down` then manage that role. The main host can refresh
Dashboard with `bin/setu rebuild-counts` after the peer wrappers are ready.

Assignments are transferable: `bin/setu deploy --host <IP> --run <roles...>` plus
all five registry IP options hosts any combination, including `main` alone or all
services. Follow [the takeover example](docs/distributed-hosting.md#7-anyone-can-take-one-or-several-roles).
Use `seed-local --sources <new-source> --yes` to initialize a newly hosted registry
while preserving existing hosted stores. Seeding restores the synthetic baseline;
retaining filed cases or review history requires a state transfer/backup.

Generated ANPR image evidence, preview steps, reproducibility and measured OCR rates:
[Part B synthetic images](docs/part-b/images.md).

## Part C — context discovery and unstructured documents

Every registry has five linked tables or collections. The extension relations use Part A keys and
migrate in place. A query is federated to every registry's `GET /context`. Each database walks its **own**
primary-key/foreign-key graph from the query and returns the rows it reached with the path, a relevance
score, the entities they mention and any *neighbouring vehicle* they point at. The mediator accumulates
that context (round 2 follows the strongest neighbours into every database, so context crosses databases
through the plate), keeps it highly related to the query, and searches the unstructured document
repository with it. Registries run wherever `config/services.local.toml` / `bin/setu deploy` places them;
a registry that does not answer is named, never read as holding nothing.

```sh
bin/setu seed                                  # new stores only, includes the 339-document repository
bin/setu context --q "ZZ0AAA0005 stolen vehicle"
bin/setu context --q "Qanzuk Syvdor"           # a name alone: the databases find the vehicles
bin/setu documents                             # (re)install only the repository (console host)
```

To add Part C fixtures to an existing Part A/B deployment, run `context-data` for each registry
on its owning machine while that wrapper is stopped. The command adds the schema and inserts
missing fixtures whose parent rows still match their seed evidence. It preserves existing rows,
counts skipped fixtures with missing or changed parents, and refuses a conflicting fixture key
before inserting any rows. An unchanged store reports zero inserts on subsequent runs.

For an existing Docker deployment, rebuild the shared image and use the following on the insurance
host. Repeat with the registry's own name and Compose file on the other hosts.

```sh
docker compose -f compose.demo.yaml stop insurance
docker compose -f compose.demo.yaml run --rm insurance context-data insurance
docker compose -f compose.demo.yaml up -d --wait insurance
```

For native deployment, keep the backing SQL engine running and replace those steps with
`bin/setu stop insurance`, `bin/setu context-data insurance`, and `bin/setu start insurance`.

GUI: **Federation → Context & documents** (`/context`). The Docker `main` container installs the
repository on first start. Design, scoring, deployment and verification: [`docs/10-context.md`](docs/10-context.md).
