# Yash — main, anpr, theft

From the `setu` checkout. First follow the [shared clone/build and attach instructions](../rehearsal.md).
Use the same commit as all teammates. For new volumes run just the first `up`.
For existing Part A volumes run the complete block; it preserves data and installs only missing demo rows.

New console only: create `.demo/runtime.env` with README section 3 first. Keep an existing file.

```sh
docker compose --env-file .demo/runtime.env -f compose.demo.yaml up -d --wait main anpr theft
docker compose -f compose.demo.yaml stop anpr theft
docker compose -f compose.demo.yaml run --rm anpr demo-data anpr
docker compose -f compose.demo.yaml run --rm theft demo-data theft
docker compose --env-file .demo/runtime.env -f compose.demo.yaml up -d --wait main anpr theft
```

Display only your own keys. Share privately with Yash for the matching Sources form:

```sh
docker compose -f compose.demo.yaml exec anpr python -m manage.container write-token anpr
docker compose -f compose.demo.yaml exec theft python -m manage.container write-token theft
```

Run direct commits only here; wrappers stay up. At each pause Yash refreshes both directions and cleansing,
checks the actual key/value and later absence. Press Enter only after the observation.

```sh
docker compose -f compose.demo.yaml exec anpr python -m manage.part_b_verify mutations --source anpr --path direct --pause
docker compose -f compose.demo.yaml exec theft python -m manage.part_b_verify mutations --source theft --path direct --pause
```

Each probe must end `baseline_restored: true`. A collision or independent edit stops for inspection.
Direct edits have no fabricated application audit. Use the [shared GUI matrix steps](../rehearsal.md#full-acceptance-guidirect-matrix-unforeseen-values-and-conflicts) for the second path.

After all five GUI attachments, run README's one-time Part A mapping bootstrap if this is a new main; use your actual Wi-Fi IP.
The [shared demo script](../rehearsal.md#timed-demo-approximately-1012-minutes-after-setup) gives the literal browser values.

Restart this multi-registry laptop without reset:

```sh
docker compose -f compose.demo.yaml restart main anpr theft
docker compose --env-file .demo/runtime.env -f compose.demo.yaml up -d --wait main anpr theft
```

Read back rows/cases, stored image, audits, Undo conflicts, rules and configured keys. No reattachment/reseed.

Inspect or stop without deleting volumes:

```sh
docker compose -f compose.demo.yaml ps
docker compose -f compose.demo.yaml --profile "*" down
```

Record actual OS/architecture, Git SHA, image ID, Docker/Compose versions, private reachability and outcomes.
Physical acceptance is pending until the team performs and records these steps.
