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

The single-machine setup binds to `127.0.0.1`. For the four-laptop Docker demo,
wrappers use the specified laptop Wi-Fi IP; GUI remains on localhost and the
databases stay inside Docker with no published ports.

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

Use this section for the team demo. Everyone clones the same repository; **Python
and uv run inside the image**. Docker Desktop uses Linux containers on Windows and
macOS; Linux uses Docker Engine with Compose v2. These commands are verified on
Compose v2.27; install the current Docker release rather than reusing an old one, because
section 4 needs `--wait` and section 7 needs `--profile "*"`. No Ubuntu terminal is needed on Windows
for this Docker setup. Docker installation: [Windows](https://docs.docker.com/desktop/setup/install/windows-install/),
[macOS](https://docs.docker.com/desktop/setup/install/mac-install/),
[Linux](https://docs.docker.com/engine/install/).

### 1. Install tools and find each laptop's Wi-Fi IP

**Windows — PowerShell:** install Git and Docker Desktop if absent, then launch
Docker Desktop and finish its setup. If it asks to install/update WSL or reboot,
complete that before continuing. Reopen PowerShell after installation.

```powershell
winget install --exact --id Git.Git
winget install --exact --id Docker.DockerDesktop
docker version
docker compose version
ipconfig
```

Read **IPv4 Address** under the active **Wireless LAN adapter Wi-Fi**, e.g.
`10.20.30.11`. Ignore Docker/WSL virtual adapters and loopback addresses.

**Ubuntu Linux — terminal:** install Git/curl if absent:

```bash
sudo apt-get update
sudo apt-get install -y git curl ca-certificates
```

On a fresh Ubuntu laptop without Docker, use the
[official Ubuntu repository](https://docs.docker.com/engine/install/ubuntu/):

```bash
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
sudo usermod -aG docker "$USER"
newgrp docker
```

Skip that installation block if Docker already works. Other Linux distributions,
including Debian, use their own steps from the Linux link above. `docker version`
must show a working server, and Docker must be usable by your login without sudo; follow
[Docker's post-installation steps](https://docs.docker.com/engine/install/linux-postinstall/)
if necessary. Do not run the Setu commands as root just to bypass socket permissions.

```bash
docker version
docker compose version
ip -4 address
```

Read the `inet` address on the active Wi-Fi interface (`wlan0`/`wlp...`), excluding
the subnet suffix `/24`.

**macOS — Terminal:** install Git tools if absent, install Docker Desktop from the
macOS link above (choose Apple silicon or Intel), and open Docker. `en0` is common
for Wi-Fi; the command below lists the actual interface if yours differs.

```bash
xcode-select --install
open -a Docker
docker version
docker compose version
networksetup -listallhardwareports
ipconfig getifaddr en0
```

If the Wi-Fi device listed is `en1`, use `ipconfig getifaddr en1` instead.
Allow incoming connections to the Setu Python process/Docker backend if your OS
firewall asks. Keep the four laptops awake and on institute Wi-Fi during the demo.
We use its private IPs directly; this setup does not require a VPN.

Record all four actual addresses before continuing:

| Laptop | Hosted roles | IP example — replace it |
|---|---|---|
| Yash | `main`, `anpr`, `theft` | `10.20.30.11` |
| Pinaksh | `insurance` | `10.20.30.12` |
| Harsha | `rto` | `10.20.30.13` |
| Priyanshu | `morth` | `10.20.30.14` |

### 2. Everyone clones and builds

Run these in PowerShell on Windows or Terminal on Linux/macOS. The repository is
private, so use your own GitHub access when asked. On an existing checkout, stop
its deployment first and run `git pull --ff-only` instead of cloning again.

```sh
git clone https://github.com/yashkumarvaibhav/setu.git
cd setu
mkdir .demo
docker build -t setu-demo:local .
```

If a native Setu installation is running on this laptop, stop it with `bin/setu down`
in its original Linux/macOS/WSL terminal before starting these containers. The same
ports cannot serve two installations. Docker demo volumes are independent of native
Setu stores; this first setup creates a new synthetic baseline.

### 3. Everyone configures their own login and the same five source addresses

Run this **once per laptop**. Configure asks for an operator username and a password
of at least 14 characters (twice, hidden). Yash's chosen login is the website login.
Each laptop generates independent secrets; do not copy `runtime.env` between laptops.

**Windows — PowerShell:**

```powershell
docker run --rm -it -v "${PWD}/.demo:/output" setu-demo:local configure
docker run --rm -it -v "${PWD}/.demo:/output" setu-demo:local peers
```

**Linux/macOS — Terminal:** use your own user ID so the output files belong to you.

```bash
docker run --rm -it --user "$(id -u):$(id -g)" -v "${PWD}/.demo:/output" setu-demo:local configure
docker run --rm -it --user "$(id -u):$(id -g)" -v "${PWD}/.demo:/output" setu-demo:local peers
```

The `peers` command prompts in this order. **Everyone enters the same addresses**:

| Prompt | Enter |
|---|---|
| `anpr laptop Wi-Fi IP:` | Yash's IP |
| `insurance laptop Wi-Fi IP:` | Pinaksh's IP |
| `rto laptop Wi-Fi IP:` | Harsha's IP |
| `theft laptop Wi-Fi IP:` | Yash's IP again |
| `morth laptop Wi-Fi IP:` | Priyanshu's IP |

Generated files are `.demo/runtime.env` (private credentials) and `.demo/peers.env`
(addresses); both are gitignored. Keep the credentials file private. Skip these
two setup commands on later demos when the files already exist. If Wi-Fi assigns
new IPs, stop your containers and edit `.demo/peers.env` on every laptop first.

### 4. Each member starts their roles

These commands are identical in Windows PowerShell, Linux and macOS terminals.
Start the three other members first, then Yash. Initial source startup generates
and loads **only that source's fresh synthetic store**. Subsequent starts retain
data and filed cases. Initial main startup captures the five wrappers' schema/profile
snapshot and installs the committed demo mapping baseline; later starts retain reviews.

**Pinaksh — insurance + its MariaDB:**

```sh
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml --profile insurance up -d --wait
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml ps
```

**Harsha — RTO + its PostgreSQL:**

```sh
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml --profile rto up -d --wait
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml ps
```

**Priyanshu — MoRTH:**

```sh
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml --profile morth up -d --wait
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml ps
```

**Yash — ANPR/theft first, then the main website:**

```sh
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml --profile anpr --profile theft up -d --wait
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml --profile main up -d --wait
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml exec main python -m manage.container sources
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml exec main python -m manage.container counts
```

Wait for all five Sources to report healthy before rebuilding counts (several
minutes). Open **http://localhost:7200** on Yash's laptop, use Yash's configured
login, and search **`ZZ0AAA0001`**. Expected verdict: **Insured**. The Sources page
shows SQLite, MariaDB, PostgreSQL, SQLite and filesystem JSON at the chosen hosts.
Mediator/database ports are not published by this Compose file; GUI is published
only on host loopback. Wrapper ports 7101–7105 use their assigned Wi-Fi IP.

On the project's already configured VM, the existing tunnel still forwards
`setu.yashkumarvaibhav.me` to loopback 7200. Running main on a laptop gives localhost;
it does not move that domain away from the VM.

### 5. Prove peer connectivity and insurance failure

From Yash, replace the three example IPs below with actual peer IPs. Use `curl.exe`
in Windows PowerShell and `curl` in Linux/macOS. A successful response can be XML
for insurance; that is expected.

```sh
curl --fail --max-time 5 http://10.20.30.12:7102/health
curl --fail --max-time 5 http://10.20.30.13:7103/health
curl --fail --max-time 5 http://10.20.30.14:7105/health
```

Windows PowerShell equivalent:

```powershell
curl.exe --fail --max-time 5 http://10.20.30.12:7102/health
curl.exe --fail --max-time 5 http://10.20.30.13:7103/health
curl.exe --fail --max-time 5 http://10.20.30.14:7105/health
```

Pinaksh runs:

```sh
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml stop insurance
```

Yash repeats the lookup: **Insufficient evidence**, insurance **no response**.
Pinaksh restores it; the next lookup returns **Insured**:

```sh
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml start insurance
```

If a health check times out, check that owner's logs/status and allow the wrapper
port through that laptop's firewall for the team IPs. This does not imply a campus
Wi-Fi restriction. Optional native/network troubleshooting is in the
[distributed guide](docs/distributed-hosting.md).

### 6. Any member can take several roles

For example, Priyanshu takes insurance while keeping MoRTH:

1. Stop the old insurance container if Pinaksh's machine is reachable.
2. On every laptop, stop the Docker demo using the command below, then change
   **only `SETU_INSURANCE_IP`** in `.demo/peers.env` to Priyanshu's IP. Keep credentials.
3. Priyanshu starts both profiles:

```sh
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml --profile insurance --profile morth up -d --wait
```

Yash restarts ANPR/theft and main using section 4, then checks Sources and refreshes
counts. Other active members restart their profiles with the updated file.
Priyanshu's existing MoRTH volume is retained; the newly taken insurance role gets
a fresh synthetic baseline on its first startup. To retain Pinaksh's latest insurance
history, transfer a stopped database backup and its role state/initialization marker
instead. Network address changes alone cannot recover an absent laptop's unbacked data.

Choose any combination of `--profile main`, `--profile anpr`, `--profile theft`,
`--profile insurance`, `--profile rto`, `--profile morth`. Each locally hosted source
must have this laptop's IP in `peers.env`; only one active owner per source.

### 7. Stop, restart, update and see logs

Everyone stops their own containers after the demo. **Do not add `-v`**: it would
delete this Docker demo's saved databases, cases and review state.

```sh
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml --profile "*" down
```

`--profile "*"` is required here: a plain `down` leaves profiled containers running.
If an older Compose rejects the wildcard, repeat the `--profile` flags you started
with instead — for example `--profile anpr --profile theft --profile main down`.

For the next demo, keep `.demo/` and volumes; verify the Wi-Fi IPs, then repeat
section 4. For code updates: stop, `git pull --ff-only`, rebuild with
`docker build -t setu-demo:local .`, then start your profiles. Do not rerun configure.

```sh
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml ps
docker compose --env-file .demo/runtime.env --env-file .demo/peers.env -f compose.demo.yaml logs --tail 50
```

If a container keeps restarting, logs explain the error. On first main startup,
all five source APIs must be reachable. Existing stores lacking their corresponding
`var/<source>.initialized` backup marker are refused rather than silently reseeded.
The GUI's whole-install Demo reset is unavailable for remote sources; Docker restarts
preserve data. Use fresh demo volumes only for a deliberate new synthetic baseline.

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
