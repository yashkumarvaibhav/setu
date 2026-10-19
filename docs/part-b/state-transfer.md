# Moving a populated registry between laptops

A new role command creates a new synthetic registry. An endpoint change does not copy data.
Move the complete source state first, then attach its new private IP and the same source key.
These are planned, offline transfers of synthetic demo state; keep the source stopped until
only the destination serves it. Clone/build the same image on the destination first.

The default project is `setu-demo`. Its exact volume names are:

- ANPR: `setu-demo_anpr-state` (SQLite, images, image bindings, audits and write key).
- Theft: `setu-demo_theft-state` (SQLite, audit and write key).
- MoRTH: `setu-demo_morth-state` (documents, allocator, audit and write key).
- Insurance: **both** `setu-demo_insurance-state` and `setu-demo_insurance-db`.
- RTO: **both** `setu-demo_rto-state` and `setu-demo_rto-db`.
- Main, when moving the console: `setu-demo_main-state` **and** the private host file
  `.demo/runtime.env`. Main state includes attached endpoints/capabilities, mapping review,
  operator dictionary/RDR knowledge and counts. Never put registry database credentials there.

Custom `-p` project names change the volume prefix. Check `docker compose -f compose.demo.yaml
config --volumes` and `docker volume ls` on that host. Do not mix source-state and database
volumes from different installations: SQL credentials and data must travel together.

## Stop and archive on the old owning laptop

For ANPR, create `.demo` if absent (PowerShell `mkdir .demo`, Linux/macOS `mkdir -p .demo`),
then run these single-line commands unchanged on all three host OS families:

```sh
docker compose -f compose.demo.yaml stop anpr
docker run --rm --entrypoint python -v setu-demo_anpr-state:/state:ro -v "${PWD}/.demo:/output" setu-demo:local -c "import os,tarfile; os.umask(0o077); t=tarfile.open('/output/anpr-state.tar','x'); t.add('/state',arcname='.'); t.close(); owner=os.stat('/output'); os.chown('/output/anpr-state.tar',owner.st_uid,owner.st_gid)"
```

Archives are created with mode 0600 and assigned to the output directory owner; an existing
archive filename is refused. Rename it before making another backup. The archive contains private capabilities. Transfer it privately with the OS file-copy tools
already available; do not commit it or put it in a public shared folder. Use the same pattern
with the exact volume and archive names for other sources. Stop `theft` or `morth` before
archiving its state. For SQL, stop the wrapper **and its engine** before archiving both
volumes, so this is a consistent cold copy:

```sh
docker compose -f compose.demo.yaml stop insurance mariadb
docker run --rm --entrypoint python -v setu-demo_insurance-state:/state:ro -v "${PWD}/.demo:/output" setu-demo:local -c "import os,tarfile; os.umask(0o077); t=tarfile.open('/output/insurance-state.tar','x'); t.add('/state',arcname='.'); t.close(); owner=os.stat('/output'); os.chown('/output/insurance-state.tar',owner.st_uid,owner.st_gid)"
docker run --rm --entrypoint python -v setu-demo_insurance-db:/state:ro -v "${PWD}/.demo:/output" setu-demo:local -c "import os,tarfile; os.umask(0o077); t=tarfile.open('/output/insurance-db.tar','x'); t.add('/state',arcname='.'); t.close(); owner=os.stat('/output'); os.chown('/output/insurance-db.tar',owner.st_uid,owner.st_gid)"
```

For RTO substitute `rto postgres`, `setu-demo_rto-state`, `setu-demo_rto-db`, and corresponding
`rto-*.tar` filenames. No host SQL client, Python, root database login or password argument
is needed. To move main, stop `main`, archive `setu-demo_main-state` the same way and privately
copy `.demo/runtime.env` too. Retain the old volumes as rollback copies.

## Restore only into empty destination volumes

Copy the archives into the new checkout's `.demo/`. Do this **before** its first role start.
The Python command refuses a nonempty destination; never extract over another live registry.
Here is the complete ANPR example:

```sh
docker volume create setu-demo_anpr-state
docker run --rm --entrypoint python -v setu-demo_anpr-state:/state -v "${PWD}/.demo:/input:ro" setu-demo:local -c "import os,tarfile; assert not os.listdir('/state'), 'destination must be empty'; tarfile.open('/input/anpr-state.tar').extractall('/state',filter='fully_trusted')"
docker compose -f compose.demo.yaml up -d --wait anpr
docker compose -f compose.demo.yaml exec anpr python -m manage.container write-token anpr
```

`fully_trusted` preserves database file owners/permissions and is only for the private archive
you just made from your own stopped source. Do not use it for an untrusted downloaded tar.
For theft/MoRTH substitute the state volume, archive and role. For insurance/RTO, create and
restore **both** volumes using the same command pattern, then start the wrapper by name;
Compose starts its retained SQL engine and reads the retained secret files. Do not run
`demo-data`, `seed`, or regenerate credentials during transfer.

Verify expected native rows, old audit entries and (for ANPR) existing image evidence. In
main's Sources page attach the new IP and the key read from the destination. Read-only
attachment to a changed endpoint deliberately clears the old stored capability. Search
both directions, then make and Undo a small synthetic edit. If verification fails, stop the
destination and retain both copies for inspection; do not serve two divergent owners.

These archive commands are provided for planned transfer. Physical cross-OS transfer and
multi-laptop Wi-Fi acceptance are recorded separately in [demo.md](demo.md).
