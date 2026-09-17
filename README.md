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

Everything binds to `127.0.0.1` only.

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

## Running it

### Prerequisites

**Docker with Compose v2 is the only thing you need installed.** PostgreSQL and MariaDB run as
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

## Distributed deployment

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
