# Pinaksh — insurance

From the `setu` checkout. First follow the [shared clone/build and attach instructions](../rehearsal.md).
Use the same commit as all teammates. For new volumes run just the first `up`.
For existing Part A volumes run the complete block; it preserves data and installs only missing demo rows.

```sh
docker compose -f compose.demo.yaml up -d --wait insurance
docker compose -f compose.demo.yaml stop insurance
docker compose -f compose.demo.yaml run --rm insurance demo-data insurance
docker compose -f compose.demo.yaml up -d --wait insurance
```

Display only your own keys. Share privately with Yash for the matching Sources form:

```sh
docker compose -f compose.demo.yaml exec insurance python -m manage.container write-token insurance
```

Run direct commits only here; wrappers stay up. At each pause Yash refreshes both directions and cleansing,
checks the actual key/value and later absence. Press Enter only after the observation.

```sh
docker compose -f compose.demo.yaml exec insurance python -m manage.part_b_verify mutations --source insurance --path direct --pause
```

Each probe must end `baseline_restored: true`. A collision or independent edit stops for inspection.
Direct edits have no fabricated application audit. Use the [shared GUI matrix steps](../rehearsal.md#full-acceptance-guidirect-matrix-unforeseen-values-and-conflicts) for the second path.

Insurance outage/recovery on Yash's cue:

```sh
docker compose -f compose.demo.yaml stop insurance
docker compose -f compose.demo.yaml up -d --wait insurance
```

Between the commands Yash must see **Results incomplete**, insurance **no response**, and bootstrapped 360 **Insufficient evidence**.

Inspect or stop without deleting volumes:

```sh
docker compose -f compose.demo.yaml ps
docker compose -f compose.demo.yaml --profile "*" down
```

Record actual OS/architecture, Git SHA, image ID, Docker/Compose versions, private reachability and outcomes.
Physical acceptance is pending until the team performs and records these steps.
