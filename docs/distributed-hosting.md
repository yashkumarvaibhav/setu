# Run Setu on four machines

For the demo on **Windows, Linux or macOS**, use the
[complete Docker setup in README](../README.md#four-laptop-demo--windows-linux-or-macos-with-docker).
It builds the application into Linux containers, so Python/uv and native process
tools need not be installed on each laptop. Each source retains its own volume,
and insurance/RTO have their own private engine containers. The commands below
describe the alternative native installation; do not mix native and Docker
deployments on the same ports.

All hosts clone the same repository and use the same main revision. Each
machine keeps its own database credentials and source data. Only wrapper HTTP
requests cross the network; no database password or database port is shared.

| Host / example native profile | Local services | Local store | Wrapper ports |
|---|---|---|---|
| Console host / `yash` | GUI, mediator, ANPR, theft | Two separate SQLite files | 7101, 7104 |
| Insurance host / `pinaksh` | Insurance wrapper | MariaDB container | 7102 |
| RTO host / `harsha` | RTO wrapper | PostgreSQL container | 7103 |
| MoRTH host / `priyanshu` | MoRTH wrapper | JSON filesystem | 7105 |

The existing native profile IDs (`yash`, `pinaksh`, `harsha`, `priyanshu`) are example
aliases for these service combinations. They do not assign a physical machine to a person.

GUI stays at `http://127.0.0.1:7200` on the console host's machine; mediator stays on
`127.0.0.1:7100`. PostgreSQL 7106 and MariaDB 7107 also stay on loopback.
The source wrappers bind to the owner's specified private interface IP.

## Native Part B upgrade

The Docker demo-day route is in the README. Existing native installs keep `.env`, `var/`
and their owned SQL volumes. Stop the old processes before pulling, so `up` cannot retain a still-running
old interpreter. On each native host:

```sh
bin/setu down
git pull --ff-only
uv sync
bin/setu up
```

The last command starts owned SQL engines and new wrappers with idempotent migrations. Stop each owned wrapper with
`bin/setu stop theft` (substitute its name), run `bin/setu demo-data theft`, then
`bin/setu start theft`. Repeat only for owned registries; remote and running sources are
refused. SQL engines must remain running during their demo-data install. Repeating an
untouched install inserts zero rows; edited demo-key collisions are refused. Never use
`seed`, `seed-local --yes` or `provision --reset` as an upgrade: these replace data.
Existing edits, cases, audit, keys, images and main rules are retained. Native Windows
continues to mean WSL2; the Docker route uses PowerShell without host Python/SQL tools.

## 1. Make the machines reachable

Use a shared LAN with peer traffic allowed, or a private VPN. Being connected to
the same campus Wi-Fi does not guarantee peer connectivity (client isolation can
block it). A hostname published for the website does not connect the source hosts.

For separate networks, one option is [Tailscale](https://tailscale.com/docs/install).
Install its client on each participating Linux environment, sign in to the same
team network or arrange device sharing, then record each device's address:

```bash
sudo tailscale up
tailscale ip -4
tailscale status
```

Use those private addresses in the commands below. Each member has a different IP;
localhost and wildcard addresses are rejected. See Tailscale's
[device connection guide](https://tailscale.com/docs/how-to/connect-to-devices).
Setu neither installs a VPN nor authenticates anyone to it.

Run native Setu from Linux, macOS, or Ubuntu inside WSL2 on Windows. Install `git` and
`uv`; the insurance and RTO hosts also need working Docker Compose. The native launcher uses
Linux ss/proc inspection or macOS ps/lsof. On WSL2 the private IP must belong to the **Linux environment
running the wrapper**. Follow the [official WSL2 network setup](https://tailscale.com/docs/install/windows/wsl2)
if using Tailscale there, including its simultaneous Windows/WSL client limitations.

Allow the console host's private IP to reach the insurance host on 7102, the RTO host on 7103 and the MoRTH host on 7105.
Allow the participating hosts to reach the console host:7101/7104 when testing wrapper health. Wrappers are
intended for the trusted team network; MoRTH's write API must stay private.
Do not expose 7100–7107 publicly or disable a whole firewall. Allow only the needed
wrapper traffic on the private interface. HTTP checks below prove application
reachability; a VPN ping alone does not prove the wrapper port is accessible.

## 2. Everyone clones and records the same address list

```bash
git clone https://github.com/yashkumarvaibhav/setu.git
cd setu
uv sync
bin/setu configure
```

The private repository requires your GitHub access. Configure creates an independent
private `.env` and asks for an operator username/password. Only the console host's login is
used by the website; each member keeps their own generated secrets. Never copy
`.env` between members. On an existing clone skip configure if `.env` already exists.

In each terminal set the **same four addresses**, replacing these example values
with your actual addresses:

```bash
export SETU_YASH_IP=100.80.0.1
export SETU_PINAKSH_IP=100.80.0.2
export SETU_HARSHA_IP=100.80.0.3
export SETU_PRIYANSHU_IP=100.80.0.4
```

If a clone already runs the old all-local system, run `bin/setu down` **before**
joining. Existing volumes and stores are retained. Do not delete `.env` or reset
volumes to switch deployments.

## 3. Each person runs their own commands

### Insurance host — insurance

```bash
bin/setu join pinaksh --yash "$SETU_YASH_IP" --pinaksh "$SETU_PINAKSH_IP" --harsha "$SETU_HARSHA_IP" --priyanshu "$SETU_PRIYANSHU_IP"
bin/setu seed-local --yes
bin/setu up
bin/setu status
```

Expected: only MariaDB and the insurance wrapper start. Insurance reports healthy
at port 7102 with its policy/insurer/claim row counts. GUI and mediator say
`NOT_HOSTED`. Remote wrappers may say no response until their owners start them.

### RTO host — RTO

```bash
bin/setu join harsha --yash "$SETU_YASH_IP" --pinaksh "$SETU_PINAKSH_IP" --harsha "$SETU_HARSHA_IP" --priyanshu "$SETU_PRIYANSHU_IP"
bin/setu seed-local --yes
bin/setu up
bin/setu status
```

Expected: only PostgreSQL and the RTO wrapper start. RTO reports healthy at port
7103 with registration/owner/fitness/hypothecation counts; GUI/mediator are NOT_HOSTED.

### MoRTH host — MoRTH

```bash
bin/setu join priyanshu --yash "$SETU_YASH_IP" --pinaksh "$SETU_PINAKSH_IP" --harsha "$SETU_HARSHA_IP" --priyanshu "$SETU_PRIYANSHU_IP"
bin/setu seed-local --yes
bin/setu up
bin/setu status
```

Expected: only the MoRTH wrapper starts, on 7105 using its local JSON store.
Docker is unnecessary on this role. GUI/mediator are NOT_HOSTED.

### Console host — main website, ANPR and theft

Start after the three source owners have initialized their stores:

```bash
bin/setu join yash --yash "$SETU_YASH_IP" --pinaksh "$SETU_PINAKSH_IP" --harsha "$SETU_HARSHA_IP" --priyanshu "$SETU_PRIYANSHU_IP"
bin/setu seed-local --yes
bin/setu baseline
bin/setu up
bin/setu sources
bin/setu rebuild-counts
```

Expected: ANPR, theft, mediator and GUI start. No PostgreSQL/MariaDB is started
on this host. `sources` reports all five source IDs healthy, each with its engine.
`baseline` installs only the committed, attributed demonstration mapping pairings.
`rebuild-counts` calls the authenticated mediator's HTTP maintenance API and may
take several minutes; it changes summary counts and does not reseed source data.
If a required registry is unavailable it reports failure and retains previous counts.

Open `http://127.0.0.1:7200` on this machine and log in using **its own** configured
operator account. Search `ZZ0AAA0001`; expect Insured and explicit states for all
five sources. The Sources screen reports the peer engines and row counts.

## 4. Reachability and failure proof

From the console host's terminal:

```bash
curl --fail --max-time 5 "http://$SETU_PINAKSH_IP:7102/health"
curl --fail --max-time 5 "http://$SETU_HARSHA_IP:7103/health"
curl --fail --max-time 5 "http://$SETU_PRIYANSHU_IP:7105/health"
bin/setu status
bin/setu sources
```

Health payloads use each wrapper's own wire format (insurance is XML, theft CSV).
`status` labels remote endpoints and does not demand a local PID for them.
No missing or failing endpoint ever falls back to a local database copy.

1. The insurance host runs `bin/setu stop insurance` on its machine.
2. The console operator repeats the `ZZ0AAA0001` lookup. Expect Insufficient evidence and the
   insurance source labelled no response; the system does not file an uninsured case.
3. The insurance host runs `bin/setu start insurance`; repeating the lookup returns Insured.
4. The RTO and MoRTH hosts can stop their own wrappers similarly. RTO outage also
   means Insufficient evidence; MoRTH outage blocks filing while retaining the verdict.

Keep all four machines awake and connected during the demo. A sleeping machine
is an unavailable source; there is no mirrored replacement database on the console host.

## 5. Daily use, reseeding and recovery

After initial setup each person uses:

```bash
bin/setu down
git pull --ff-only
uv sync
bin/setu up
bin/setu status
# End of the session:
bin/setu down
```

Stop Setu before updating code (`bin/setu down`), then pull/sync/start. On the console host, `bin/setu rebuild-counts` refreshes the Dashboard after source changes.
Each host controls only their owned processes/engines. `start`/`stop` of a remote
wrapper is refused. `down` preserves stores, correspondence decisions and cases.

`seed-local --yes` is for initial setup or a deliberate synthetic reset. It replaces
only this host's source data; on the MoRTH host this **destroys filed MoRTH demo
cases**. Stop local wrappers before reseeding, then restart them. All four hosts
must use the same revision and committed generator seed for aligned vehicle IDs.
The console operator then runs `baseline` (if needed) and `rebuild-counts`.

Whole-install `seed`, `provision`, `teardown`, `inspect`, `coverage`, `heterogeneity`
and `diagrams` refuse a distributed deployment because they access all five stores
locally. The GUI Demo five-store reset also refuses and tells you to reseed on the
owning machines. Use `seed-local` on each owner; no remote reset API is added.

To change addresses/roles: run `bin/setu down` with the old configuration, then
repeat `join` with the new list and `--replace`. Joining the identical configuration
is harmless. To return to all-local mode, stop first and move/remove only
`config/services.local.toml`, then use README.md's normal installation sequence.
Keep `.env` and volumes. An existing volume initialized with older credentials
requires diagnosing the mismatch, not blindly deleting shared state.

If bind fails, confirm the chosen IP exists inside the environment running Setu
(`ip address`) and check VPN/interface status. For peer timeouts check the wrapper
owner's `status`, then the specific private-interface firewall/ACL and `/health`.
No credentials belong in `services.local.toml`; it is gitignored.

## 6. Local laptop versus VM domain

The console operator can host the main role on either a laptop or the VM. Use that host's actual
private IP for SETU_YASH_IP on **all four machines**. Run one main role at a time;
its mapping/review/count state is local to that installation.

On a laptop the website is at `http://127.0.0.1:7200`. On this project's configured
VM, the existing Cloudflare tunnel maps `setu.yashkumarvaibhav.me` to the same
`http://127.0.0.1:7200`. Starting the GUI restores the public website if the tunnel
and DNS are healthy; no new tunnel or public wrapper endpoint is needed.
A fresh unrelated VM does not automatically own that domain or tunnel.

```bash
curl --fail --max-time 10 http://127.0.0.1:7200/health
curl --fail --max-time 15 https://setu.yashkumarvaibhav.me/health
```

Both return healthy on the configured VM. The public hostname points to the VM's
GUI, not the console host's laptop; moving the main role to a laptop does not move DNS.
No changes to other tunnel hostnames are needed.

## 7. Anyone can take one or several roles

The member names in `join` are initial presets. Use `deploy` for a new assignment.
`--run` accepts any combination of `main`, `anpr`, `theft`, `insurance`, `rto`, and
`morth`; `main` means GUI + mediator. One machine can host all roles, or the main
website can run alone while all five sources are remote. Stores remain separate.
Every source has an explicit host address, even when several share a laptop.
The same commands work for any member; the logged-in person's name is irrelevant.

Install Docker Compose on a replacement that takes insurance or RTO. Linux/WSL2,
uv and private network reachability are still required. A machine taking `main`
uses its own configured operator login. If taking only `main`, skip `seed-local`;
run `baseline`, `up`, and `rebuild-counts` after configuring the source addresses.

Example: Insurance host is absent and **MoRTH host takes insurance while retaining MoRTH**.
If Insurance host is reachable, first stop his insurance wrapper with `bin/setu stop insurance`.
Have only one active owner endpoint for each source during the demonstration.
On MoRTH host's machine, with the same address variables from section 2:

```bash
bin/setu down
bin/setu deploy --host "$SETU_PRIYANSHU_IP" --run insurance morth --anpr "$SETU_YASH_IP" --theft "$SETU_YASH_IP" --insurance "$SETU_PRIYANSHU_IP" --rto "$SETU_HARSHA_IP" --morth "$SETU_PRIYANSHU_IP" --replace
bin/setu seed-local --sources insurance --yes
bin/setu up
```

`--sources insurance` initializes only the newly hosted registry. It preserves
MoRTH host's existing MoRTH cases. **Do not omit `--sources` during this handover**:
the default reseeds all hosted registries and would reset MoRTH too.

On the console host's main host, update the insurance destination:

```bash
bin/setu down
bin/setu deploy --host "$SETU_YASH_IP" --run main anpr theft --anpr "$SETU_YASH_IP" --theft "$SETU_YASH_IP" --insurance "$SETU_PRIYANSHU_IP" --rto "$SETU_HARSHA_IP" --morth "$SETU_PRIYANSHU_IP" --replace
bin/setu up
bin/setu sources
bin/setu rebuild-counts
```

The main catalog now asks MoRTH host:7102 for insurance, and continues asking
MoRTH host:7105 for MoRTH. Query `ZZ0AAA0001` to confirm Insured. Other teammates can
update their address lists similarly for accurate status probes. Never re-run an
old named `join` preset after a takeover without checking the assignment: it would
restore the original owner destinations.

For another combination change `--run` and all five registry addresses. Every
locally selected registry's address must equal `--host`. Remote addresses may be
shared by a peer hosting several registries. Example: a single laptop hosting all
roles selects `--run main anpr theft insurance rto morth` and supplies its private
IP for all five source options.

### Preserve history during a planned handover

A replacement's generated baseline is suitable for this synthetic coursework
scenario. It is **not a replica** of the absent host's latest data. Filed cases and
human decisions cannot be reconstructed from the generator.

Stop the old owning wrapper before copying its state, and stop the corresponding
replacement wrapper while restoring it. For file stores transfer only that source's
private store (`var/db/anpr.sqlite`, `var/db/theft.sqlite`, or the whole
`var/db/morth/` directory), preserving its synthetic evidence. Copy a stopped
SQLite store rather than a live database/WAL file. For relational stores use a
source-owner database dump/restore; keep the replacement's locally generated
credentials. Do not copy `.env` or share database passwords. If you restore a store,
**skip seeding that store** afterwards or you will overwrite the restored history.

A main-host transfer additionally needs `var/correspondences/` and `var/review/`
from the old main, plus an optional counts snapshot (`var/matview.json`, rebuildable).
If transferring those directories, skip `baseline` to preserve deliberate mapping
review decisions. Stop the old main and the replacement's GUI/mediator while copying.
Keep the replacement's own `.env` and login. Review accepted mappings and rebuild
counts after changing source destinations.

If the old machine is inaccessible and no backup exists, its unbacked state is
unavailable: announce a restored **synthetic baseline**, not recovered history.
This implementation supports explicit takeovers; it does not auto-elect a host,
mirror stores, migrate histories, or change the website domain. Moving `main`
away from the configured VM leaves the public hostname pointing to that VM until
the owner separately reconfigures the tunnel; localhost works on the replacement.
