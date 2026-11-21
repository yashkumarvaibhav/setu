"""Portable role containers; Compose owns engines, never an in-container daemon."""

from __future__ import annotations

import os
import signal
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TextIO

import httpx

from manage.attach import attach, attached_addresses, unattached_url, url_for, write_local
from manage.deployment import SOURCE_PORTS
from manage.errors import ManagerError
from manage.setup import (
    configure_container_generated,
    configure_container_interactive,
    ensure_engine_secrets,
    write_container_configuration,
)

ROOT = Path(__file__).resolve().parents[2]

RELOAD_FLAG = Path("var") / "reload-mediator"


def prepare(root: Path, role: str, _environ: Mapping[str, str] | None = None) -> None:
    """Write this container's topology. No peer addresses (`D-048`).

    A source container never calls another source, so it is told nothing about the rest
    of the federation — which is what lets a source laptop start alone, before anyone
    else on the team is ready. A main container starts with all five *unattached*, so the
    GUI comes up reporting five sources that did not answer, and `manage.attach` fills
    them in one at a time while it stays up.
    """
    environ = dict(_environ if _environ is not None else {})
    # Generated last so they win: the engine container reads these same files, and a
    # value handed in from the host would disagree with the one the database has.
    environ.update(ensure_engine_secrets(root, role))
    write_container_configuration(root, role, environ)
    # A restart must not drop the federation the operator assembled by hand.
    already = attached_addresses(root)
    services: dict[str, dict[str, Any]] = {}
    for source in SOURCE_PORTS:
        if source == role:
            # Wrappers in containers listen on every container interface; the laptop's
            # published port is what a peer actually reaches.
            services[source] = {"local": True, "host": "0.0.0.0", "budget_ms": 5000}
        else:
            url = url_for(already[source], source) if source in already else unattached_url(source)
            services[source] = {"local": False, "base_url": url, "budget_ms": 5000}
    if role == "main":
        # GUI is published to host loopback only. Mediator has no host port.
        services["gui"] = {"host": "0.0.0.0"}
    else:
        services["gui"] = {"enabled": False}
        services["mediator"] = {"enabled": False}
    write_local(root, services)


def initialize_source(root: Path, role: str) -> None:
    from importlib import import_module

    from sources.generator import emit_corpus
    from sources.settings import load_settings

    marker = root / "var" / f"{role}.initialized"
    if marker.exists():
        return
    settings = load_settings(root)
    store = import_module(f"sources.{role}.store")
    outcome = (
        store.ensure(settings) if role in {"rto", "insurance"} else store.ensure(root, settings)
    )
    if outcome != "created":
        raise ManagerError(
            f"{role}: existing store has no initialization marker; refusing to reseed. "
            f"Restore var/{role}.initialized with its backup before starting."
        )
    emit_corpus(root / "var/corpus")
    loader = import_module(f"sources.{role}.load")
    loader.load_app(root, settings)
    from sources.demo import install_demo

    install_demo(root, role)
    marker.write_text("synthetic baseline + Part B initialized; preserve on restart\n")
    print(f"initialized fresh {role} synthetic store", flush=True)


CONNECT_USAGE = (
    "usage: connect <registry> <that laptop's Wi-Fi IP> [--key-stdin]   e.g. "
    "connect insurance 10.20.30.12   (--key-stdin reads that registry's write key from "
    "standard input, so it never appears in a command line)"
)


def parse_connect(args: list[str], stdin: TextIO) -> tuple[str, str, str]:
    """`connect <registry> <ip> [--key-stdin]` → (registry, ip, write key or "")."""
    if len(args) not in (3, 4) or (len(args) == 4 and args[3] != "--key-stdin"):
        raise ManagerError(CONNECT_USAGE)
    key = stdin.readline().strip() if len(args) == 4 else ""
    return args[1], args[2], key


def connect_registry(
    root: Path,
    source: str,
    ip: str,
    write_key: str = "",
    *,
    client: httpx.Client | None = None,
) -> str:
    """Attach one registry and say what access the console ended up with.

    The key is optional. Without it the registry is attached read-only (matching and the
    360 work; Save, Apply and the MoRTH write do not). A key that the registry rejects
    attaches read-only too, and the line says so rather than leaving it to be discovered
    when a write is refused in front of an audience.
    """
    from common.source_access import stored_key

    health = attach(root, source, ip, client=client, write_key=write_key)
    address = attached_addresses(root)[source]
    if stored_key(root, source, url_for(address, source)):
        access = "write access configured"
    elif write_key:
        access = "write key rejected: read-only"
    else:
        access = "read-only"
    return f"  {source}  {address}:{SOURCE_PORTS[source]}  answering ({health.engine})  {access}"


def finalize(root: Path) -> None:
    """Snapshot, mappings and counts, once all five registries are attached and live.

    This cannot run earlier: `§8` matches across sources, so a four-source snapshot would
    compile a four-source mapping set that nothing downstream could distinguish from a
    real one (`§14.2`, arriving in the matcher).
    """
    from manage.maintenance import rebuild_counts
    from mapping.compile import compile_all
    from match.snapshot import capture, write
    from match.store import load_store
    from mediator.catalog import SourceCatalog
    from mediator.demo import restore_demo_mapping_baseline

    snapshot = capture(SourceCatalog.from_app(root))
    if not snapshot.complete:
        missing = ", ".join(sorted(snapshot.unavailable))
        raise ManagerError(
            f"attached, but these registries stopped answering during setup: {missing}. "
            "Ask their laptops to start them, then run connect for them again."
        )
    write(snapshot, root)
    store = load_store(root)
    if store.accepted_set().members:
        # Preserve deliberate review decisions; never reaccept on a later assembly.
        compile_all(accepted=store.accepted_set().members)
    else:
        restore_demo_mapping_baseline(root, store)
    # The mediator read the review ledger into memory when it started, and this ran in a
    # different process, so it is still serving the empty set it was born with. Counts
    # must not be rebuilt until it is serving the baseline instead.
    print("  mappings installed; reloading the mediator", flush=True)
    reload_mediator(root)
    print("  rebuilding dashboard counts (about two minutes)", flush=True)
    print(f"  {rebuild_counts(root, 'http://127.0.0.1:7100')}", flush=True)


def reload_mediator(root: Path, *, timeout_s: float = 90.0) -> None:
    """Ask the supervising `main` process to restart the mediator, and wait for it.

    `connect` runs in a short-lived `exec` process, which does not own the mediator's
    pid. Restarting it from here would orphan the child and trip the supervisor's own
    liveness check, so the request goes through a flag the supervisor watches.
    """
    flag = root / RELOAD_FLAG
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("mapping baseline installed out of process\n")
    deadline = time.monotonic() + timeout_s
    while flag.exists():
        if time.monotonic() > deadline:
            raise ManagerError(
                "the main container did not act on the mediator reload request. "
                "Check `docker compose logs main`."
            )
        time.sleep(0.25)
    while True:
        try:
            if httpx.get("http://127.0.0.1:7100/health", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            raise ManagerError("the mediator did not come back after reloading")
        time.sleep(0.25)


def finalize_if_ready(root: Path) -> None:
    """Called after every attach. The fifth one is the one that does the work."""
    from match.snapshot import MANIFEST, SNAPSHOT_RELATIVE

    waiting = sorted(set(SOURCE_PORTS) - set(attached_addresses(root)))
    if waiting:
        print(f"  still to attach: {', '.join(waiting)}", flush=True)
        return
    if (root / SNAPSHOT_RELATIVE / MANIFEST).is_file():
        print("  all five registries attached; mappings already built", flush=True)
        return
    print("  all five registries attached — building mappings...", flush=True)
    finalize(root)
    print("  dashboard ready", flush=True)


def ensure_documents(root: Path) -> None:
    """The main host owns the unstructured repository and holds no registry rows.

    Installs only the documents slice, once; an existing repository is never replaced.
    """
    from documents.store import install_from_corpus, store_path
    from sources.generator import emit_documents

    if store_path(root).is_dir() and any(store_path(root).glob("*.json")):
        return
    corpus_dir = root / "var" / "corpus" / "documents"
    emit_documents(corpus_dir)
    report = install_from_corpus(root, corpus_dir)
    print(f"installed the document repository: {report.documents} documents", flush=True)


def run_main(root: Path) -> None:
    from manage.manager import Manager
    from manage.procs import pid_alive, pid_path, read_pid, run_dir
    from mapping.compile import compile_all
    from match.store import load_store

    store = load_store(root)
    if store.all():
        # Preserve deliberate review decisions; never reaccept on a restart.
        compile_all(accepted=store.accepted_set().members)
    ensure_documents(root)
    # No source is required to start (`D-048`). The GUI comes up reporting five
    # registries that did not answer, and `connect` fills them in while it serves.
    manager = Manager(root, engines=False)
    # A new container cannot own PIDs recorded by its predecessor.
    for name in ("gui", "mediator"):
        pid_path(run_dir(root), name).unlink(missing_ok=True)
    stopping = False

    def stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    flag = root / RELOAD_FLAG
    try:
        manager.start("mediator")
        manager.start("gui")
        print("main ready: GUI :7200; mediator private inside container", flush=True)
        while not stopping:
            if flag.exists():
                # `connect` installed the mapping baseline on disk; this process owns the
                # mediator's pid, so the restart that picks it up has to happen here.
                print("reloading mediator with the new mapping baseline", flush=True)
                manager.stop("mediator")
                manager.start("mediator")
                flag.unlink(missing_ok=True)
            for name in ("mediator", "gui"):
                pid = read_pid(pid_path(run_dir(root), name))
                if pid is None or not pid_alive(pid):
                    raise ManagerError(f"{name} exited; restarting main container is required")
            time.sleep(0.5)
    finally:
        manager.down()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    role = args[0] if args else ""
    try:
        if role == "demo-data":
            from sources.demo import install_demo

            if len(args) != 2:
                raise ManagerError("usage: demo-data <registry> (stop its wrapper first)")
            if args[1] not in SOURCE_PORTS:
                raise ManagerError("demo-data requires one registry name")
            prepare(ROOT, args[1], os.environ)
            count = install_demo(ROOT, args[1])
            print(f"{args[1]}: inserted {count} demo rows; existing rows preserved")
            return 0
        if role == "context-data":
            from sources.context_data import install_context_data

            if len(args) != 2 or args[1] not in SOURCE_PORTS:
                raise ManagerError("usage: context-data <registry> (stop its wrapper first)")
            source = args[1]
            if not (ROOT / "var" / f"{source}.initialized").is_file():
                raise ManagerError(
                    f"context-data needs the existing {source} role volume. "
                    f"Use docker compose run --rm {source} context-data {source}."
                )
            prepare(ROOT, source, os.environ)
            print(f"{source}: {install_context_data(ROOT, source)}")
            return 0
        if role == "write-token":
            from common.source_access import source_key

            if len(args) != 2 or args[1] not in {"anpr", "rto", "insurance", "theft", "morth"}:
                raise ManagerError("usage: write-token anpr|rto|insurance|theft|morth")
            print(source_key(ROOT, args[1]))
            return 0
        if role == "connect":
            # The write key comes from stdin, not the command line, so it stays out of
            # shell history and process listings (README: never in arguments).
            source, ip, write_key = parse_connect(args, sys.stdin)
            print(connect_registry(ROOT, source, ip, write_key), flush=True)
            finalize_if_ready(ROOT)
            return 0
        if role == "disconnect":
            from manage.attach import detach

            if len(args) != 2:
                raise ManagerError("usage: disconnect <registry>")
            detach(ROOT, args[1])
            print(f"  {args[1]} detached; it now reads as no response", flush=True)
            return 0
        if role == "configure":
            output = Path("/output")
            output.mkdir(parents=True, exist_ok=True)
            if len(args) >= 2 and args[1] == "--generate":
                # Unattended first run: the passphrase is shown once, here, and nowhere else.
                user = args[2] if len(args) > 2 else "admin"
                password = configure_container_generated(output, user)
                print("created .demo/runtime.env; keep private and do not commit it")
                print(f"operator username: {user}")
                print(f"operator password: {password}")
                return 0
            configure_container_interactive(output)
            print("created .demo/runtime.env; keep private and do not commit it")
            return 0
        if role == "secrets":
            # Runs to completion before the engine container starts, because the engine
            # reads the same file this writes.
            if len(args) != 2:
                raise ManagerError("usage: secrets <registry>")
            ensure_engine_secrets(ROOT, args[1])
            print(f"  {args[1]} engine credentials ready", flush=True)
            return 0
        if role == "counts":
            from manage.maintenance import rebuild_counts

            print(rebuild_counts(ROOT, "http://127.0.0.1:7100"))
            return 0
        if role == "sources":
            from mediator.catalog import SourceCatalog, format_sources

            catalog = SourceCatalog.from_app(ROOT)
            print(format_sources(catalog, catalog.health_view()))
            return 0
        prepare(ROOT, role, os.environ)
        if role == "main":
            run_main(ROOT)
            return 0
        initialize_source(ROOT, role)
        os.execv(
            sys.executable,
            [
                sys.executable,
                "-m",
                "wrappers.serve",
                role,
                "--host",
                "0.0.0.0",
                "--port",
                str(SOURCE_PORTS[role]),
            ],
        )
    except Exception as exc:
        print(f"Setu container: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
