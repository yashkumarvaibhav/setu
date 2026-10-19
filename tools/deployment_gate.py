#!/usr/bin/env python3
"""Disposable local-container Part B gate. Never uses the installed native stores.

Run with uv from the repo; demo-day per-source probes run INSIDE the image instead.
The generated Compose project has independent source volumes, two private SQL
networks and a synthetic campus bridge. Only the existing Setu port band is used.
"""

from __future__ import annotations

import argparse
import html
import itertools
import json
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from manage.part_b_verify import (  # noqa: E402
    FAR,
    KEYS,
    NOISY,
    PLATES,
    RELATIONS,
    TARGET,
    locator,
)
from manage.setup import _configuration_values  # noqa: E402

SOURCES = ("anpr", "insurance", "rto", "theft", "morth")
PORTS = dict(zip(SOURCES, (7101, 7102, 7103, 7104, 7105), strict=True))
WORK = ROOT / "var/gate-0071"
CONFIG = WORK / "compose.json"
RESULTS = WORK / "results.json"
PROJECT = "setu-gate-0071"
PASSWORD = "synthetic-gate-0071-operator"


def run(args: list[str], *, stdin: str | None = None) -> str:
    p = subprocess.run(args, input=stdin, text=True, capture_output=True, cwd=ROOT)
    if p.returncode:
        raise RuntimeError(f"command failed: {args[:5]}\n{p.stderr[-3000:]}")
    return p.stdout


def compose(*args: str, stdin: str | None = None) -> str:
    return run(["docker", "compose", "-p", PROJECT, "-f", str(CONFIG), *args], stdin=stdin)


def execute(source: str, code: str) -> Any:
    output = compose("exec", "-T", source, "python", "-c", code)
    return json.loads(output.splitlines()[-1])


def topology(image: str) -> dict:
    config = json.loads(
        run(
            [
                "docker",
                "compose",
                "--profile",
                "*",
                "-f",
                "compose.demo.yaml",
                "config",
                "--format",
                "json",
            ]
        )
    )
    config["name"] = PROJECT
    config["networks"] = {
        "campus": {},
        "rto-db": {"internal": True},
        "insurance-db": {"internal": True},
    }
    for name, spec in config["services"].items():
        spec.pop("profiles", None)
        if name not in ("postgres", "mariadb"):
            spec["image"] = image
        if name == "main":
            spec["environment"] = {
                k: v
                for k, v in _configuration_values("gate-operator", PASSWORD).items()
                if k.startswith("GUI_")
            }
        if name in ("rto", "postgres", "secrets-rto"):
            nets = ["rto-db"]
        elif name in ("insurance", "mariadb", "secrets-insurance"):
            nets = ["insurance-db"]
        else:
            nets = []
        if name in SOURCES or name == "main":
            nets.append("campus")
        spec["networks"] = dict.fromkeys(nets)
        # No SQL/mediator port is published. Loopback only for the local test driver.
        for port in spec.get("ports", []):
            port["host_ip"] = "127.0.0.1"
    for name, volume in config["volumes"].items():
        volume["name"] = PROJECT + "-" + name
    return config


def store_results(key: str, value: Any) -> None:
    results = json.loads(RESULTS.read_text()) if RESULTS.exists() else {}
    results[key] = value
    RESULTS.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")


@contextmanager
def client():
    with httpx.Client(base_url="http://127.0.0.1:7200", timeout=180, follow_redirects=True) as held:
        response = held.post("/login", data={"username": "gate-operator", "password": PASSWORD})
        response.raise_for_status()
        assert held.cookies.get("setu_operator"), "login failed"
        yield held


def csrf(held: httpx.Client) -> str:
    response = held.get("/sources")
    response.raise_for_status()
    return re.search(r'name="csrf" value="([^"]+)"', response.text)[1]


def source_ip(source: str) -> str:
    container = compose("ps", "-q", source).strip()
    info = json.loads(run(["docker", "inspect", container]))[0]
    return info["NetworkSettings"]["Networks"][PROJECT + "_campus"]["IPAddress"]


def attach(held: httpx.Client, source: str, key: str = "") -> str:
    response = held.post(
        "/sources",
        data={"csrf": csrf(held), "source": source, "address": source_ip(source), "write_key": key},
    )
    response.raise_for_status()
    assert not key or key not in response.text, "key echoed to browser"
    return str(response.url)


def snap(source: str) -> dict:
    response = httpx.get(f"http://127.0.0.1:{PORTS[source]}/records", timeout=30)
    response.raise_for_status()
    return response.json()


def search(held: httpx.Client, plate: str, reverse: bool = False) -> dict:
    response = held.post(
        "/match/query", json={"csrf": csrf(held), "plate": plate, "reverse": reverse}
    )
    response.raise_for_status()
    return response.json()


def setup(legacy: str | None, resume: bool = False) -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    if resume and RESULTS.exists() and "upgrade" in json.loads(RESULTS.read_text()):
        attach_setup(legacy)
        return
    if CONFIG.exists() and not resume:
        raise RuntimeError("gate already exists; choose a stage, do not reset populated state")
    if not resume:
        CONFIG.write_text(json.dumps(topology(legacy or "setu-demo:local")))
    # A two-registry combination comes up independently of all peers/main.
    compose("up", "-d", "--wait", "insurance", "morth")
    compose("up", "-d", "--wait", "anpr", "theft", "rto")
    if legacy:
        # Deliberate Part A edit, custom case and state sentinel before upgrading.
        execute(
            "anpr",
            """from pathlib import Path
from sources.settings import load_settings
from sources.anpr.store import connect
root=Path('/opt/setu'); cfg=load_settings(root)
with connect(cfg.anpr_file(root)) as c:
 c.execute("UPDATE plate_reads SET plate_text='ZZ0PBA0070' WHERE read_id=1")
print('{}')""",
        )
        before = execute(
            "morth",
            """import json
from pathlib import Path
from sources.settings import load_settings
import fcntl
from contextlib import contextmanager
@contextmanager
def registry_lock(root):
 with (root/".registry.lock").open("a") as lock:
  fcntl.flock(lock.fileno(),fcntl.LOCK_EX)
  yield
root=Path('/opt/setu'); base=load_settings(root).morth_dir(root)
with registry_lock(base):
 p=base/'challan'/'PARTB-UPGRADE-0071.json'
 p.write_text(json.dumps(dict(challan_no='PARTB-UPGRADE-0071',vehicle_id='ZZ0PBA0070',issued_on='19/10/2026',section='TEST',amount_inr=1,paid=False)))
print('{}')""",
        )
        assert before == {}
        compose("stop", *SOURCES)
        CONFIG.write_text(json.dumps(topology("setu-demo:local")))
        # Existing markers bypass seed. Constructors migrate only owned state.
        compose("up", "-d", "--wait", *SOURCES)
        assert (
            next(
                r
                for r in snap("anpr")["records"]
                if r["relation"] == "plate_reads" and r["key"]["read_id"] == 1
            )["values"]["plate_text"]
            == "ZZ0PBA0070"
        )
        assert any(
            r["key"].get("challan_no") == "PARTB-UPGRADE-0071" for r in snap("morth")["records"]
        )
        missing = httpx.get("http://127.0.0.1:7101/records/plate_reads/1/image").json()
        assert missing["state"] == "unavailable", missing
        upgrades = {}
        print("legacy edit/custom document preserved; missing image stays unavailable", flush=True)
        for source in SOURCES:
            baseline = snap(source)
            compose("stop", source)
            first = compose("run", "--rm", source, "demo-data", source)
            again = compose("run", "--rm", source, "demo-data", source)
            assert "inserted 0 demo rows" in again, again
            compose("up", "-d", "--wait", source)
            current = snap(source)
            # Preserve all prior projected values; nullable migration fields may be added.
            indexed = {
                (r["relation"], json.dumps(r["key"], sort_keys=True)): r for r in current["records"]
            }
            for row in baseline["records"]:
                new = indexed[(row["relation"], json.dumps(row["key"], sort_keys=True))]
                assert all(new["values"].get(k) == v for k, v in row["values"].items())
            print(source, "upgrade/idempotent install: PASS", flush=True)
            upgrades[source] = {
                "first": first.strip(),
                "repeat": again.strip(),
                "prior_rows_preserved": True,
            }
        store_results("upgrade", upgrades)
    attach_setup(legacy)


def attach_setup(legacy: str | None) -> None:
    compose("up", "-d", "--wait", "main")
    with client() as held:
        initial = search(held, NOISY)
        assert not initial["complete"]
        assert all(r["state"] == "no-response" for r in initial["sources"])
        attach_checks = {}
        for source in SOURCES:
            key = compose(
                "exec", "-T", source, "python", "-m", "manage.container", "write-token", source
            ).strip()
            readonly = attach(held, source)
            rejected = attach(held, source, "a" * 43)
            accepted = attach(held, source, key)
            assert "readonly" in readonly and "rejected" in rejected and "configured" in accepted
            # Blank field retains current key for this endpoint.
            assert "configured" in attach(held, source)
            attach_checks[source] = {
                "read_only": True,
                "bad_key": True,
                "valid_key": True,
                "blank_preserves": True,
                "no_key_echo": True,
            }
        assert search(held, NOISY)["complete"]
    store_results(
        "startup",
        {
            "empty_main": True,
            "attach": attach_checks,
            "legacy_image": legacy,
            "independent_volumes": True,
            "private_sql_networks": True,
        },
    )
    combinations = [list(c) for n in range(1, 6) for c in itertools.combinations(SOURCES, n)]
    fix_host_addresses()
    store_results(
        "role_combinations",
        {
            "structural": combinations,
            "executed": [["insurance", "morth"], ["anpr", "theft", "rto"], ["main"]],
        },
    )


def fix_host_addresses(addresses: dict[str, str] | None = None) -> None:
    """Give logical laptops stable private identities across container recreation."""
    config = json.loads(CONFIG.read_text())
    network = json.loads(run(["docker", "network", "inspect", PROJECT + "_campus"]))[0]
    ipam = network["IPAM"]
    # Preserve all three allocated subnets: parallel auto-allocation of a DB network
    # must not consume the campus range while the old network is being recreated.
    for name in config["networks"]:
        held = json.loads(run(["docker", "network", "inspect", PROJECT + "_" + name]))[0]["IPAM"]
        config["networks"][name]["ipam"] = {
            "driver": held["Driver"],
            "config": [{"subnet": c["Subnet"], "gateway": c["Gateway"]} for c in held["Config"]],
        }
    for name in (*SOURCES, "main"):
        if addresses and name == "main":
            from ipaddress import ip_network

            address = str(ip_network(ipam["Config"][0]["Subnet"]).network_address + 240)
        else:
            address = addresses[name] if addresses and name in addresses else source_ip(name)
        config["services"][name]["networks"]["campus"] = {"ipv4_address": address}
    CONFIG.write_text(json.dumps(config))
    compose("down")
    compose("up", "-d", "--wait", *SOURCES, "main")


def gui_mutate(held: httpx.Client, source: str, action: str) -> None:
    relation = RELATIONS[source]
    key = locator(source, action == "delete")
    state = None
    if action != "insert":
        state = execute(
            "main",
            f"""import httpx
from mediator.catalog import SourceCatalog
from pathlib import Path
r=SourceCatalog.from_app(Path('/opt/setu')).registration({source!r})
print(httpx.get(r.url('/record-state/{relation}/{key}')).text)""",
        )
    values = (
        execute(
            source,
            f"""from manage.part_b_verify import recipe,ROOT
import json
print(json.dumps(recipe(ROOT,{source!r})))""",
        )
        if action == "insert"
        else dict(state["record"]["values"])
    )
    if action == "modify":
        values[PLATES[source]] = FAR
    schema = execute(
        "main",
        f"""import httpx,json
from pathlib import Path
from mediator.catalog import SourceCatalog
r=SourceCatalog.from_app(Path('/opt/setu')).registration({source!r})
print(httpx.get(r.url('/editor-schema')).text)""",
    )
    spec = next(r for r in schema["relations"] if r["name"] == relation)
    # GUI defaults fill NULLs explicitly and coerce native scalar types.
    data = {
        "csrf": csrf(held),
        "source": source,
        "relation": relation,
        "key": key,
        "action": "update" if action == "modify" else action,
        "reason": "Synthetic gate",
    }
    if state:
        data.update(
            expected_hash=state["record"]["content_hash"],
            expected_children_hash=state["children_hash"],
        )
    for attr in spec["attributes"]:
        name = attr["name"]
        v = values.get(name)
        if v is None and attr["nullable"]:
            data["null__" + name] = "yes"
        else:
            data["v__" + name] = str(v).lower() if isinstance(v, bool) else str(v or "")
    review = held.post("/data/review", data=data)
    review.raise_for_status()
    draft = re.search(r'name="draft" value="([^"]+)"', review.text)
    assert draft, review.text[-2000:]
    data.update(draft=html.unescape(draft[1]), confirmed="yes")
    saved = held.post("/data/save", data=data)
    saved.raise_for_status()
    assert "saved=1" in str(saved.url), saved.text[-2000:]


def matrix() -> None:
    cells = []
    with client() as held:
        for source, path in itertools.product(SOURCES, ("gui", "direct")):
            baseline = snap(source)
            prior = baseline
            for action in ("insert", "modify", "delete"):
                started = time.monotonic()
                if path == "gui":
                    gui_mutate(held, source, action)
                else:
                    output = compose(
                        "exec",
                        "-T",
                        source,
                        "python",
                        "-m",
                        "manage.part_b_verify",
                        "mutations",
                        "--source",
                        source,
                        "--path",
                        "direct",
                        "--action",
                        action,
                    )
                current = snap(source)
                assert current["digest"] != prior["digest"]
                if action == "modify":
                    assert current["rows_returned"] == prior["rows_returned"]
                for reverse in (False, True):
                    # Query current plate; inspect full native pool as well as eligible evidence.
                    query = FAR if action != "insert" else TARGET if source == "rto" else NOISY
                    result = search(held, query, reverse)
                    assert result["complete"]
                    evidence = [
                        e
                        for e in result["record_pool"]
                        if e["plate"]["record"]["source_id"] == source
                        and e["plate"]["record"]["relation"] == RELATIONS[source]
                        and str(e["plate"]["record"]["key"][KEYS[source]])
                        == locator(source, action != "insert")
                    ]
                    assert bool(evidence) == (action != "delete"), (source, path, action, reverse)
                    if evidence:
                        assert evidence[0]["plate"]["raw"] == (
                            FAR if action == "modify" else TARGET if source == "rto" else NOISY
                        )
                    assert result["scoring"]["corpus_coverage"] == "complete"
                cells.append(
                    {
                        "source": source,
                        "path": path,
                        "action": action,
                        "passed": True,
                        "both_directions": True,
                        "current_hash": True,
                        "equal_count_edit": action == "modify",
                        "same_size_json": json.loads(output)["same_size"]
                        if source == "morth" and path == "direct" and action == "modify"
                        else None,
                        "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
                    }
                )
                prior = current
                store_results("matrix", cells)
                print(f"{source} {path} {action}: PASS", flush=True)
            assert snap(source)["digest"] == baseline["digest"], "baseline not restored"
    store_results("matrix_baselines_restored", True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["setup", "matrix", "stop"])
    parser.add_argument("--legacy-image")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.stage == "setup":
        setup(args.legacy_image, args.resume)
    elif args.stage == "matrix":
        matrix()
    else:
        # Preserve test volumes/evidence for inspection; never deletes owner state.
        compose("down")


if __name__ == "__main__":
    main()
