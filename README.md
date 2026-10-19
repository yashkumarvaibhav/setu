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
vehicles) · Part A.**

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
Part A wrapper reads expose synthetic data; ANPR now also supports an authenticated,
audited plate-text edit (see [Part B first slice](docs/part-b-first-slice.md)). Read access is a
registry's public API and nothing else.

| | |
|---|---|
| GUI | 7200 |
| Mediator | 7100 |
| Wrappers | 7101 `anpr` · 7102 `insurance` · 7103 `rto` · 7104 `theft` · 7105 `morth` |
| PostgreSQL (container) | 7106 |
| MariaDB (container) | 7107 |

The two database containers use Setu's own port band rather than 5432 and 3306 so they cannot
collide with anything else on the host.

---

## Four-laptop demo — Windows, Linux or macOS with Docker

For the new two-source typed search and audited ANPR edit, follow the
[Part B first-slice demo](docs/part-b-first-slice.md) after starting main/RTO/ANPR.
It includes the Sources form, source-host key display, direct SQLite edit and outage checks.

[Live native editors](docs/part-b/editing.md) at `/data` now cover ANPR, RTO and
insurance, including reviewed RTO plate-key/child changes, source-local audits and
stale-save rejection. [Direct host SQL/SQLite examples](docs/part-b/direct-edits.md)
include insert, modify, restore, delete and rollback without typing credentials.

Current [five-source matching in both directions](docs/part-b/matching.md) extends
that first slice with OCR agreement groups, independent fuzzy context, all native
alternatives and compact local display pages. The [performance report](docs/part-b/matching-performance.json)
publishes dense-query size and timing.

The pure Part B [similarity measures](docs/part-b/measures.md) document the lecture
examples, exact conventions and discrepancies. The [matching benchmark](docs/part-b/benchmark.md)
(SETU-0068) compares every measure and four hand-set combinations on entity-disjoint
validation/test splits and freezes the live method; `/match/evidence` explains it in two
minutes, and `uv run python tools/match_benchmark.py reproduce --out var/match-repro`
re-runs it.
[Lossless course blocking](docs/part-b/blocking.md) now indexes both vehicle retrieval
and ANPR evidence, with exhaustive equality tests, typed traces and latency evidence.
[Cleansing preview and Ripple Down Rules](docs/part-b/cleansing.md) (`/cleanse`) previews
make/model/colour/body corrections with plate-linked witnesses and acquires versioned
rule exceptions on main; it never writes to a registry.


Everyone runs the same Linux image, so every command below is identical in Windows
PowerShell, a Linux terminal and macOS Terminal. Python and uv run inside the image;
you install neither.

The demo deliberately **starts empty**. The console comes up reporting five registries
that did not answer, and you attach them one at a time while it stays open. That opening
is the argument the project is making: a source that did not answer is not a source that
answered nothing (`§14.2`), and a system that was already complete when the examiner
arrived cannot show the difference.

Who hosts what is yours to choose — the commands take registry names, so one laptop can
host one registry or several.

| Laptop | Hosts | Tells the console laptop |
|---|---|---|
| Yash | the console (`main`), `anpr`, `theft` | — |
| Pinaksh | `insurance` | their Wi-Fi IP |
| Harsha | `rto` | their Wi-Fi IP |
| Priyanshu | `morth` | their Wi-Fi IP |

### 1. Install Docker, once per laptop

Docker Desktop runs Linux containers on Windows and macOS; Linux uses Docker Engine with
Compose. These commands are verified on Compose v2.27 — install the current Docker release
rather than reusing an old one. No Ubuntu terminal is needed on Windows.
Installers: [Windows](https://docs.docker.com/desktop/setup/install/windows-install/) ·
[macOS](https://docs.docker.com/desktop/setup/install/mac-install/) ·
[Linux](https://docs.docker.com/engine/install/).

**Windows — PowerShell.** If it offers to install or update WSL, or to reboot, finish that
first and reopen PowerShell.

```powershell
winget install --exact --id Git.Git
winget install --exact --id Docker.DockerDesktop
docker compose version
```

**Ubuntu Linux — terminal.** Skip the Docker block if `docker compose version` already
works; other distributions use their own steps from the Linux link above.

```bash
sudo apt-get update && sudo apt-get install -y git curl ca-certificates
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
sudo tee /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl start docker
sudo usermod -aG docker "$USER" && newgrp docker
```

Docker must work as your own login. Follow
[Docker's post-installation steps](https://docs.docker.com/engine/install/linux-postinstall/)
if it does not, rather than running Setu as root.

**macOS — Terminal.** Install Docker Desktop from the link above (Apple silicon or Intel)
and open it.

```bash
xcode-select --install
open -a Docker
docker compose version
```

### 2. Everyone: clone and build

The repository is private, so use your own GitHub access when asked. On an existing
checkout, stop it first (section 8) and `git pull --ff-only` instead of cloning.

```sh
git clone https://github.com/yashkumarvaibhav/setu.git
cd setu
docker build -t setu-demo:local .
```

If a native Setu installation is running on this laptop, stop it with `bin/setu down`
first — the same ports cannot serve two installations.

### 3. Registry laptops: one command

Name the registries this laptop hosts. Nothing else: no addresses, no passwords, no
configuration file, and no waiting for the rest of the team. The first start generates
that registry's own synthetic store and its own database password inside its own volume;
later starts keep both.

```sh
docker compose -f compose.demo.yaml up -d --wait insurance
```

Harsha runs the same line with `rto`, Priyanshu with `morth`. Hosting two registries is
the same command with two names — they stay separate stores on separate ports:

```sh
docker compose -f compose.demo.yaml up -d --wait insurance morth
```

Then read this laptop's Wi-Fi IP and send it to whoever runs the console:

| | |
|---|---|
| Windows | `ipconfig` — IPv4 Address under **Wireless LAN adapter Wi-Fi** |
| Linux | `ip -4 address` — the `inet` on `wlan0`/`wlp…`, without the `/24` |
| macOS | `ipconfig getifaddr en0` (try `en1` if that is empty) |

Ignore Docker, WSL and loopback addresses. Allow the connection if the OS firewall asks.

### 4. Console laptop: choose a login, then start

Once, to set the operator username and a password of at least 14 characters (typed twice,
hidden). This laptop's login is the one the demo uses.

**Windows — PowerShell:**

```powershell
mkdir .demo
docker run --rm -it -v "${PWD}/.demo:/output" setu-demo:local configure
```

**Linux/macOS — Terminal** (your own user id, so the file belongs to you):

```bash
mkdir .demo
docker run --rm -it --user "$(id -u):$(id -g)" -v "${PWD}/.demo:/output" setu-demo:local configure
```

Start any registries this laptop hosts, then the console:

```sh
docker compose -f compose.demo.yaml up -d --wait anpr theft
docker compose --env-file .demo/runtime.env -f compose.demo.yaml up -d --wait main
```

`.demo/runtime.env` holds the operator login and this install's API secret. It never holds
a database password — the console is not allowed to reach a registry's store (`§4.7`), only
its wrapper. Keep it private; it is gitignored, and every laptop generates its own.

**Open <http://localhost:7200> and log in now, before attaching anything.** Go to
**Sources**: all five registries are listed, and every one reads **no response**. That is
the demo's starting position, not a fault — the console knows the federation has five
members and knows it has heard from none of them.

Searching `ZZ0AAA0001` at this point answers **"Mapping review incomplete"** rather than a
verdict. That is correct and worth pointing at: no registry has been profiled yet, so
there are no mappings to compile, and the console will not manufacture an answer out of a
schema it has never seen. A *verdict* of Insufficient evidence needs mappings first — you
will see the real one in section 6, when a registry that was answering stops.

### 5. Console laptop: attach the registries one at a time

One command per registry, with its name and that laptop's Wi-Fi IP. Reload the GUI between
them: each one turns its own chip to answering and leaves the rest alone.

```sh
docker compose -f compose.demo.yaml exec main python -m manage.container connect insurance 10.20.30.12
docker compose -f compose.demo.yaml exec main python -m manage.container connect rto 10.20.30.13
docker compose -f compose.demo.yaml exec main python -m manage.container connect morth 10.20.30.14
docker compose -f compose.demo.yaml exec main python -m manage.container connect anpr 10.20.30.11
docker compose -f compose.demo.yaml exec main python -m manage.container connect theft 10.20.30.11
```

Replace the example addresses with the real ones. Each command reports what answered and
what is still missing:

```
  insurance  10.20.30.12:7102  answering (MARIADB)
  still to attach: anpr, morth, rto, theft
```

The console stays open throughout and no container is recreated. Attaching refuses a
loopback or public address, an address nothing answers on, and — the one that saves a demo
— an address whose wrapper says it is a *different* registry, which is what two laptops
swapping IPs looks like.

The fifth one does the remaining work by itself: it captures the profiling snapshot,
installs the mapping baseline and rebuilds the dashboard counts. That takes about two
minutes and prints its progress:

```
  rto  10.20.30.13:7103  answering (POSTGRESQL)
  all five registries attached — building mappings...
  mappings installed; reloading the mediator
  rebuilding dashboard counts (about two minutes)
  dashboard ready
```

The mediator reloads once here, because the mapping baseline was installed while it was
already running. It takes a second or two, the GUI stays up, and it happens before anyone
has searched for anything.

Reload and search `ZZ0AAA0001` again: **Insured**, with all five registries answering.
To see the whole federation at any point:

```sh
docker compose -f compose.demo.yaml exec main python -m manage.container sources
```

### 6. Show what an outage does

This is the point of the project, so run it. The insurance laptop stops its registry:

```sh
docker compose -f compose.demo.yaml stop insurance
```

Search `ZZ0AAA0001` again on the console. The verdict falls back to **Insufficient
evidence**, the insurance chip reads **no response**, and no MoRTH case is filed —
the system refuses to call a vehicle uninsured on the strength of a registry that never
answered. Start it again and the verdict returns to **Insured**; nobody re-runs `connect`.

```sh
docker compose -f compose.demo.yaml start insurance
```

If a registry never answers from the console but works locally, check that laptop's
firewall for its wrapper port (7101–7105). That is a host firewall question, not a campus
Wi-Fi restriction — peer connections on this network are known to work.

### 7. Taking over a registry

Any laptop can host any registry (`D-046`). If Pinaksh's machine dies, Priyanshu starts
insurance beside MoRTH and the console is pointed at the new address — one command each:

```sh
docker compose -f compose.demo.yaml up -d --wait insurance        # on Priyanshu's laptop
docker compose -f compose.demo.yaml exec main python -m manage.container connect insurance 10.20.30.14
```

Priyanshu's existing MoRTH store is untouched; the newly taken insurance role starts from
a fresh synthetic baseline in its own volume. Filed cases and review history live on the
laptop that held them — re-pointing an address is not a backup, and the system does not
pretend otherwise.

To drop a registry without replacing it, `... exec main python -m manage.container
disconnect insurance`. It returns to no response.

### 8. Stop, restart, update and read logs

Everyone stops their own laptop's containers. **Do not add `-v`** — that deletes this
demo's stores, filed cases and review decisions.

```sh
docker compose -f compose.demo.yaml --profile "*" down
```

`--profile "*"` is required: a plain `down` leaves profiled containers running. If an older
Compose rejects the wildcard, name the profiles you started instead, for example
`--profile insurance --profile morth down`.

For the next demo, keep `.demo/` and the volumes, then repeat from section 3 — the console
remembers which registries were attached, and only addresses that changed need attaching
again. For a code update: stop, `git pull --ff-only`, rebuild with
`docker build -t setu-demo:local .`, start again. Do not re-run `configure`; it refuses
anyway, because regenerated secrets would no longer match the stores you kept.

```sh
docker compose -f compose.demo.yaml ps
docker compose -f compose.demo.yaml logs --tail 50
```

A registry whose store exists but whose `var/<name>.initialized` marker is missing refuses
to start rather than silently reseeding over real demo history.

On the project VM the existing tunnel still forwards `setu.yashkumarvaibhav.me` to its own
loopback 7200. Running the console on a laptop gives you `localhost`; it does not move that
domain.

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
bin/setu seed           # rebuild the five source stores from generated data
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

For Yash (GUI/mediator + ANPR/theft), Pinaksh (insurance), Harsha (RTO) and
Priyanshu (MoRTH), follow [the per-person commands](docs/distributed-hosting.md).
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
