"""Command-line entry for `app/bin/setu`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from manage.errors import ManagerError
from manage.manager import Manager
from manage.setup import configure_interactive, require_configuration
from mediator.normalize import canon_vrn

STUBS_FLAG = Path("var/run/stubs")


def app_root_from_this_file() -> Path:
    # src/manage/cli.py → src/manage → src → app
    return Path(__file__).resolve().parents[2]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bin/setu",
        description="Start, stop and report Setu's seven services.",
    )
    parser.add_argument(
        "--stubs",
        action="store_true",
        help="run the P00 health stubs; P02 replaces this with real commands in config",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help=argparse.SUPPRESS,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("up", help="start owned engines and local services")
    sub.add_parser("configure", help="create private per-install credentials (first run)")
    sub.add_parser("down", help="stop owned services and engines; preserve data")
    sub.add_parser("status", help="one line per service: name, port, pid, health, engine, rows")
    stop = sub.add_parser("stop", help="stop one service by name (§21 step 9)")
    stop.add_argument("name")
    start = sub.add_parser("start", help="start one service by name")
    start.add_argument("name")
    join = sub.add_parser("join", help="configure this member's four-machine deployment")
    join.add_argument("role", choices=("yash", "pinaksh", "harsha", "priyanshu"))
    for member in ("yash", "pinaksh", "harsha", "priyanshu"):
        join.add_argument(f"--{member}", required=True, help="member's private LAN/VPN IP")
    join.add_argument("--replace", action="store_true", help="replace stopped deployment config")
    deploy_cmd = sub.add_parser("deploy", help="host any combination of main and registry roles")
    deploy_cmd.add_argument("--host", required=True, help="this machine's private LAN/VPN IP")
    deploy_cmd.add_argument("--run", nargs="+", required=True,
                            choices=("main", "anpr", "theft", "insurance", "rto", "morth"))
    for source in ("anpr", "theft", "insurance", "rto", "morth"):
        deploy_cmd.add_argument(f"--{source}", required=True, help="registry owner's private IP")
    deploy_cmd.add_argument("--replace", action="store_true", help="replace stopped config")
    local_seed = sub.add_parser("seed-local", help="replace owned synthetic stores")
    local_seed.add_argument("--sources", nargs="+",
                            choices=("anpr", "theft", "insurance", "rto", "morth"),
                            help="initialize only selected owned registries; default: all owned")
    local_seed.add_argument("--yes", action="store_true", help="confirm source/case replacement")
    demo = sub.add_parser(
        "demo-data", help="migrate and add Part B rows to one stopped owned store"
    )
    demo.add_argument("source", choices=("anpr", "theft", "insurance", "rto", "morth"))
    upgrade = sub.add_parser(
        "context-data", help="migrate and add Part C rows to one stopped owned store"
    )
    upgrade.add_argument("source", choices=("anpr", "theft", "insurance", "rto", "morth"))
    sub.add_parser("rebuild-counts", help="refresh dashboard via authenticated mediator HTTP")
    sub.add_parser(
        "documents",
        help="(re)install the unstructured document repository on this main host (Part C)",
    )
    context_cmd = sub.add_parser(
        "context",
        help="federate a query to every registry, accumulate context, retrieve documents (Part C)",
    )
    context_cmd.add_argument("--q", required=True, help="a plate, a name or a topic")
    context_cmd.add_argument("--rounds", type=int, choices=(1, 2), default=2)
    context_cmd.add_argument("--json", action="store_true", help="the full document as JSON")
    sub.add_parser("seed", help="rebuild the five source stores (SETU-0005..0010)")
    sub.add_parser(
        "baseline",
        help="accept the declared GAV pairings so a fresh clone can answer (§8.3)",
    )
    inspect_cmd = sub.add_parser(
        "inspect",
        help="print what each of the five sources holds for one vehicle, unnormalized",
    )
    inspect_cmd.add_argument(
        "plate",
        help="canonical plate, compact uppercase (e.g. ZZ0AAA0001)",
    )
    sub.add_parser(
        "coverage",
        help="which sources hold which vehicles, and the deliberate gaps (H10)",
    )
    sub.add_parser(
        "heterogeneity",
        help="walk §5 rows H1..H13 against the live sources",
    )
    sub.add_parser(
        "sources",
        help="the mediator's own view of the five sources (§19.2), not the process view",
    )
    sub.add_parser(
        "snapshot",
        help="pull /descriptor and /profile from all five wrappers into the offline "
        "matching snapshot (§8.1)",
    )
    sub.add_parser(
        "diagrams",
        help="regenerate five source ER diagrams and the mediated-schema figure "
        "(never one combined ER)",
    )
    provision = sub.add_parser("provision", help="create the five isolated stores (SETU-0004)")
    provision.add_argument(
        "--reset",
        action="store_true",
        help="destroy the five stores, then create them again",
    )
    sub.add_parser(
        "teardown",
        help="destroy the five stores and compose project setu volumes",
    )
    return parser


def _flag(root: Path) -> Path:
    return root / STUBS_FLAG


def _remember_stubs(root: Path, enabled: bool) -> None:
    path = _flag(root)
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("stubs\n", encoding="utf-8")
        return
    path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = args.root.resolve() if args.root is not None else app_root_from_this_file()
    # `bin/setu --stubs up` then `bin/setu start insurance` — the owner check
    # does not repeat --stubs on every command, so the fleet remembers.
    stubs = bool(args.stubs)
    if not stubs and args.command in {"start", "stop", "status"}:
        stubs = _flag(root).is_file()
    # Health stubs exercise only the seven process-management paths. They must
    # never stop or restart the operator's database containers as a side effect.
    try:
        if args.command == "deploy":
            from manage.deployment import deploy

            addresses = {source: getattr(args, source) for source in
                         ("anpr", "theft", "insurance", "rto", "morth")}
            path = deploy(root, args.host, args.run, addresses, replace=args.replace)
            sys.stdout.write(f"configured hosted roles {', '.join(args.run)}: {path}\n")
            return 0
        if args.command == "join":
            from manage.deployment import join_team

            peers = {member: getattr(args, member) for member in
                     ("yash", "pinaksh", "harsha", "priyanshu")}
            path = join_team(root, args.role, peers, replace=args.replace)
            sys.stdout.write(f"configured {args.role}: {path}\n")
            return 0
        if args.command == "documents":
            from documents.store import install_from_corpus
            from sources.generator import emit_documents

            corpus_dir = root / "var" / "corpus" / "documents"
            emit_documents(corpus_dir)
            installed = install_from_corpus(root, corpus_dir)
            sys.stdout.write(
                f"installed the document repository: {installed.documents} documents\n"
            )
            return 0
        if args.command == "context":
            import json

            from mediator.context import discover_context, format_context
            from mediator.intent import InvalidContextQuery

            try:
                document = discover_context(root, args.q, rounds=args.rounds)
            except InvalidContextQuery as exc:
                raise ManagerError(str(exc)) from exc
            sys.stdout.write(
                json.dumps(document, indent=2) + "\n" if args.json else format_context(document)
            )
            return 0
        manager = Manager(root, stubs=stubs, engines=not stubs)
        if args.command in {"seed", "provision", "teardown", "inspect", "coverage",
                            "heterogeneity", "diagrams"} and any(
            not spec.local for spec in manager.registry.services
        ):
            raise ManagerError(
                f"{args.command} operates on all local stores and is disabled with remote sources; "
                "use seed-local --yes on each owning machine instead. "
                "The shared Demo reset cannot reset remote registries; no stores were changed."
            )
        if args.command == "configure":
            path = configure_interactive(root)
            sys.stdout.write(
                f"created {path} with mode 0600; no plaintext operator password was stored\n"
            )
            return 0
        if not stubs and args.command in {
            "up",
            "start",
            "seed",
            "seed-local",
            "demo-data",
            "context-data",
            "rebuild-counts",
            "inspect",
            "coverage",
            "heterogeneity",
            "sources",
            "snapshot",
            "baseline",
            "diagrams",
            "provision",
            "teardown",
        }:
            require_configuration(root)
        if args.command == "demo-data":
            from manage.local_stores import demo_data

            count = demo_data(root, manager.registry, args.source)
            sys.stdout.write(
                f"{args.source}: inserted {count} demo rows; existing rows preserved\n"
            )
            return 0
        if args.command == "context-data":
            from manage.local_stores import context_data

            context_report = context_data(root, manager.registry, args.source)
            sys.stdout.write(f"{args.source}: {context_report}\n")
            return 0
        if args.command == "seed-local":
            from manage.local_stores import seed_local

            report = seed_local(root, manager.registry, confirmed=args.yes, sources=args.sources)
            sys.stdout.write(report + "\n")
            return 0
        if args.command == "rebuild-counts":
            from manage.maintenance import rebuild_counts

            mediator = manager.registry.get("mediator")
            if not mediator.enabled or not mediator.local:
                raise ManagerError("run rebuild-counts on Yash's main host")
            sys.stdout.write(rebuild_counts(root, mediator.url(manager.registry.bind)) + "\n")
            return 0
        if args.command == "up":
            manager.up()
            _remember_stubs(root, enabled=args.stubs)
            sys.stdout.write(manager.format_status())
            return 0
        if args.command == "down":
            manager.down()
            _remember_stubs(root, enabled=False)
            return 0
        if args.command == "status":
            sys.stdout.write(manager.format_status())
            return 0
        if args.command == "stop":
            manager.stop(args.name)
            sys.stdout.write(manager.format_status())
            return 0
        if args.command == "start":
            manager.start(args.name)
            sys.stdout.write(manager.format_status())
            return 0
        if args.command == "seed":
            sys.stdout.write(manager.seed() + "\n")
            return 0
        if args.command == "baseline":
            # One implementation, two entry points. The GUI's demo control calls
            # the same function; this is the path for a clone that cannot reach a
            # browser yet, which is every clone before `up` succeeds.
            from match.store import load_store
            from mediator.demo import DemoBaselineError, restore_demo_mapping_baseline

            store = load_store(root)
            try:
                baseline = restore_demo_mapping_baseline(root, store)
            except DemoBaselineError as exc:
                sys.stderr.write(f"{exc}\n")
                return 1
            sys.stdout.write(
                f"accepted pairings   {baseline.accepted_count}\n"
                f"mapping set         {baseline.mapping_set_version[:12]}\n"
            )
            return 0
        if args.command == "inspect":
            from manage.inspect import format_inspection, inspect

            plate = canon_vrn(args.plate)
            sys.stdout.write(format_inspection(inspect(root, plate)))
            return 0
        if args.command == "coverage":
            from manage.coverage import coverage_report

            sys.stdout.write(coverage_report(root))
            return 0
        if args.command == "heterogeneity":
            from manage.coverage import format_heterogeneity

            sys.stdout.write(format_heterogeneity(root))
            return 0
        if args.command == "sources":
            # The mediator's catalog, not manage/probe: this reports what each source
            # says it is and whether it answers the MEDIATOR, where `status` reports on
            # processes. A source can be a healthy process the mediator cannot parse.
            from mediator.catalog import SourceCatalog, format_sources

            catalog = SourceCatalog.from_app(root)
            sys.stdout.write(format_sources(catalog, catalog.health_view()))
            return 0
        if args.command == "snapshot":
            # §8.1 — the matcher works from a snapshot, never a live database. That is
            # what an integrator outside an autonomous source actually gets, and it is
            # what makes a precision/recall number reproducible.
            from match.snapshot import capture, format_snapshot, write
            from mediator.catalog import SourceCatalog

            snapshot = capture(SourceCatalog.from_app(root))
            where = write(snapshot, root)
            sys.stdout.write(format_snapshot(snapshot))
            sys.stdout.write(f"written to {where.relative_to(root)}\n")
            return 0 if snapshot.complete else 1
        if args.command == "diagrams":
            from manage.diagrams import build
            from manage.global_diagram import write_global

            for path in build(root):
                sys.stdout.write(f"wrote {path.relative_to(root)}\n")
            global_path = write_global(root)
            sys.stdout.write(f"wrote {global_path.relative_to(root)}\n")
            return 0
        if args.command == "provision":
            from sources.provision import (
                RESET_DESTROYS,
                RESET_SPARES,
                format_reports,
            )
            from sources.provision import provision as provision_stores
            from sources.provision import reset as reset_stores

            if args.reset:
                sys.stdout.write(RESET_DESTROYS + "\n")
                sys.stdout.write(RESET_SPARES + "\n")
                reports = reset_stores(root)
            else:
                reports = provision_stores(root)
            sys.stdout.write(format_reports(reports))
            return 0
        if args.command == "teardown":
            from sources.provision import teardown as teardown_stores

            teardown_stores(root)
            sys.stdout.write("teardown complete (compose project setu down -v)\n")
            return 0
    except (ManagerError, ValueError, OSError) as exc:
        sys.stderr.write(f"bin/setu: {exc}\n")
        return 2 if args.command == "seed" else 1
    raise AssertionError(f"unhandled command {args.command!r}")


if __name__ == "__main__":
    raise SystemExit(main())
