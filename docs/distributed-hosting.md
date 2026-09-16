# Distributed hosting: website, mediator, and RTO on this laptop

Each registry's database and API wrapper run on its assigned physical machine.
This laptop runs the GUI (:7200), mediator (:7100), and RTO wrapper (:7103), with
PostgreSQL in the existing local Docker container (:7106). The other four
registries are reached over their owners' HTTP APIs. PostgreSQL remains bound to
loopback; sharing the database password or exposing its port is unnecessary.

## Configuration

`config/services.toml` remains the common service definition. An optional,
gitignored `config/services.local.toml` overrides deployment settings on each host.
Without this file, the existing all-local deployment behaves as before.

After the team network and the remote wrappers are ready:

1. While still using the old all-local configuration, run `bin/setu down` to stop
   the old local services. This preserves database volumes and local review data.
2. Copy `config/services.distributed.example.toml` to `config/services.local.toml`.
3. Replace all four `REPLACE_*_HOST` placeholders with real peer addresses.
4. Run `bin/setu up`.
5. Run `bin/setu status` and `bin/setu sources` to verify the deployment.

The example marks only RTO, the mediator, and GUI as local. In this mode `up`
starts only PostgreSQL and those three processes. `down` stops only those local
processes and PostgreSQL. `start insurance` or `stop insurance` refuses to act on
a remote registry. Existing unused local databases are retained, not deleted.
Status probes remote endpoints without requiring a local PID and prints their URLs.

Example remote service entry (replace the example address):

```toml
[services.insurance]
local = false
base_url = "http://100.80.0.3:7102"
budget_ms = 5000
```

Every remote wrapper requires its own explicit URL. A missing address is a
configuration error; an unreachable peer produces a source failure. Neither case
falls back to the old local copy of that registry. A URL may include a path prefix
for a reverse proxy. Do not put credentials into it.

The override supports `local`, `base_url`, `host`, and `budget_ms` for known
services. `host` is a local process's listen address, whereas `base_url` is the
address used by clients. The shared `bind` setting is not changed when one peer
moves to another machine.

## Preparing this laptop's RTO data

Keep the existing seeded PostgreSQL data if already installed. For a fresh RTO
host, after `uv sync` and `bin/setu configure`, the source-specific setup is:

```bash
docker compose -p setu up -d postgres
# Wait until PostgreSQL reports healthy.
uv run python -m src.sources.generator --out var/corpus
uv run python -m src.sources.rto
```

The generator writes synthetic corpus files; the RTO loader creates/loads only
RTO's PostgreSQL store. The other source owners load their own source using the
same generator version and seed, so shared vehicle identities line up.

Whole-install `seed`, `provision`, `teardown`, `inspect`, `coverage`,
`heterogeneity`, and `diagrams` commands are refused while remote services are
configured: these commands access all stores locally and would misrepresent a
distributed deployment. Use source-specific loaders on each owner machine and
`bin/setu sources` for the mediator's remote health view.

## Teammates' wrappers

Each teammate runs their database and wrapper on their own machine. For example,
on the insurance host, after its source has been provisioned and seeded:

```bash
PYTHONPATH=src uv run python -m wrappers.serve insurance --host YOUR_VPN_IP --port 7102
```

Replace `YOUR_VPN_IP` with an address assigned to that machine. The wrapper must
listen on an address reachable from the mediator, rather than only 127.0.0.1.
The other wrapper names/ports are `anpr`/7101, `theft`/7104, and `morth`/7105.
From the mediator host, test each peer before starting the demo:

```bash
curl http://PEER_IP:7102/health
```

To use the manager for a local wrapper's network binding, its local override may
contain:

```toml
[services.rto]
host = "100.80.0.1"
```

RTO can remain on loopback when the mediator and RTO run on this same laptop.

## Website and approval checks

The GUI remains at http://127.0.0.1:7200 and calls the local mediator. Public HTTPS
hosting or private VPN website access is a separate network setup step; this
change does not publish the website or install Tailscale.

Once the remote APIs respond:

- Capture current descriptors/profiles using `bin/setu snapshot`.
- Re-run schema matching and review required mappings through the GUI. Existing
  local review decisions remain stored under `var/`.
- Search `ZZ0AAA0001` and inspect its federation trace.
- Stop a wrapper on its actual owner machine, then repeat the search to
  demonstrate independent failure across machines.
- Restore that wrapper before rebuilding or incrementally updating the dashboard.

Remote connectivity must be tested with the real team addresses; automated tests
exercise URL selection, remote responses/failures, and local service/engine scope.
