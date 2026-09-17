"""Portable role containers; Compose owns engines, never an in-container daemon."""

from __future__ import annotations

import os
import signal
import sys
import time
from collections.abc import Mapping
from pathlib import Path

from manage.deployment import SOURCE_PORTS, peer_address
from manage.errors import ManagerError
from manage.setup import (
    configure_container_interactive,
    write_container_configuration,
)

ROOT = Path(__file__).resolve().parents[2]


def prepare(root: Path, role: str, environ: Mapping[str, str]) -> None:
    write_container_configuration(root, role, environ)
    lines: list[str] = []
    for source, port in SOURCE_PORTS.items():
        address = peer_address(environ.get(f"SETU_{source.upper()}_IP", ""))
        url_host = f"[{address}]" if ":" in address else address
        local = source == role
        # Local wrappers in containers listen on the container interface; their
        # public private-LAN URL is the laptop's published port.
        url = f"http://127.0.0.1:{port}" if local else f"http://{url_host}:{port}"
        lines.extend((f"[services.{source}]", f"local = {str(local).lower()}",
                      f'base_url = "{url}"', "budget_ms = 5000"))
        if local:
            lines.append('host = "0.0.0.0"')
        lines.append("")
    if role == "main":
        # GUI is published to host loopback only. Mediator has no host port.
        lines.extend(("[services.gui]", 'host = "0.0.0.0"'))
    else:
        lines.extend(("[services.gui]", "enabled = false", "[services.mediator]",
                      "enabled = false"))
    (root / "config/services.local.toml").write_text("\n".join(lines) + "\n")


def initialize_source(root: Path, role: str) -> None:
    from importlib import import_module

    from sources.generator import emit_corpus
    from sources.settings import load_settings

    marker = root / "var" / f"{role}.initialized"
    if marker.exists():
        return
    settings = load_settings(root)
    store = import_module(f"sources.{role}.store")
    outcome = (store.ensure(settings) if role in {"rto", "insurance"}
               else store.ensure(root, settings))
    if outcome != "created":
        raise ManagerError(
            f"{role}: existing store has no initialization marker; refusing to reseed. "
            f"Restore var/{role}.initialized with its backup before starting."
        )
    emit_corpus(root / "var/corpus")
    loader = import_module(f"sources.{role}.load")
    loader.load_app(root, settings)
    marker.write_text("synthetic baseline initialized; preserve on restart\n")
    print(f"initialized fresh {role} synthetic store", flush=True)


def run_main(root: Path) -> None:
    from manage.manager import Manager
    from manage.procs import pid_alive, pid_path, read_pid, run_dir
    from mapping.compile import compile_all
    from match.snapshot import capture, write
    from match.store import load_store
    from mediator.catalog import SourceCatalog
    from mediator.demo import restore_demo_mapping_baseline

    store = load_store(root)
    if not store.all():
        snapshot = capture(SourceCatalog.from_app(root))
        if not snapshot.complete:
            raise ManagerError("start all five source containers before first starting main")
        write(snapshot, root)
        restore_demo_mapping_baseline(root, store)
    else:
        # Preserve deliberate review decisions; never reaccept on a restart.
        compile_all(accepted=store.accepted_set().members)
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
    try:
        manager.start("mediator")
        manager.start("gui")
        print("main ready: GUI :7200; mediator private inside container", flush=True)
        while not stopping:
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
        if role == "peers":
            output = Path("/output")
            output.mkdir(parents=True, exist_ok=True)
            path = output / "peers.env"
            if path.exists():
                raise ManagerError(
                    "peers.env already exists; edit it after stopping this deployment"
                )
            rows = []
            for source in SOURCE_PORTS:
                address = peer_address(input(f"{source} laptop Wi-Fi IP: ").strip())
                rows.append(f"SETU_{source.upper()}_IP={address}")
            path.write_text("\n".join(rows) + "\n")
            print("created .demo/peers.env; use the same five addresses on every laptop")
            return 0
        if role == "configure":
            output = Path("/output")
            output.mkdir(parents=True, exist_ok=True)
            configure_container_interactive(output)
            print("created .demo/runtime.env; keep private and do not commit it")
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
        os.execv(sys.executable, [sys.executable, "-m", "wrappers.serve", role,
                                 "--host", "0.0.0.0", "--port", str(SOURCE_PORTS[role])])
    except Exception as exc:
        print(f"Setu container: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
