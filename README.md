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

**CSE656 — Information Integration and Analytics · Project 1 (identification of uninsured
vehicles) · Part A.**

| Name | Roll number | Role |
|---|---|---|
| Yash Kumar Vaibhav | MT25091 | Team lead |
| Harsha Verma | MT25024 | — |
| Priyanshu | MT25077 | — |
| Pinaksh Kumar Jha | MT25075 | — |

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
bin/setu provision      # create the five isolated stores (idempotent)
bin/setu up             # start all seven services: 5 wrappers + mediator + GUI
bin/setu status         # health of each, with the engine and database it owns
bin/setu seed           # rebuild the five source stores from generated data
bin/setu stop <name>    # kill one source, to watch the mediator degrade honestly
bin/setu down           # stop services; engine volumes survive
```

Then open <http://127.0.0.1:7200> or <https://setu.yashkumarvaibhav.me>. The GUI
shell (themes, skip-link, shared states) is `SETU-0038`; search and the 360 view
land in later tasks.

### Verifying

```sh
uv run pytest && uv run ruff check . && uv run mypy src
```

### Build state

The repository is being built task by task and this section says plainly what exists.

- **Now:** the scaffold, the source contract, `bin/setu`, the five isolated
  stores, and a seeded synthetic corpus. `bin/setu seed` (or
  `uv run python -m src.sources.generator --out var/corpus`) writes five
  independent per-source datasets plus `fixtures.json` naming every `§6.2`
  cohort and every `H1`–`H13` row. Loaders that put those files into the five
  stores land in SETU-0006..0010. `bin/setu provision` is idempotent; `teardown`
  is `docker compose -p setu down -v` plus the files, and it does not touch other
  projects on this box. `bin/setu --stubs up` still starts seven health stubs.
- **Not yet:** search dispatch, the Vehicle 360, and the remaining P05 screens.
  The GUI *shell* — both themes, skip-link, and the empty ≠ unavailable
  vocabulary — is live at <http://127.0.0.1:7200> and
  <https://setu.yashkumarvaibhav.me>.

---

## Notes

All data in this repository is **synthetic**. Plates come from a reserved test block declared in
the generator; no real plate, person, policy, FIR, chassis number or mobile number appears here
or ever will. It is coursework modelling a government system, not a government system.

Part A is deterministic end to end: no LLM, no embeddings, no learned weights inside the
product. The matcher's weights are hand-set and published in the UI, so that Part A is the
baseline the later parts are measured against.
