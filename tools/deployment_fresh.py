#!/usr/bin/env python3
"""Cold current-image startup on a second independent set of role volumes, no host ports."""

import argparse
import json

from deployment_gate import SOURCES, WORK, run, store_results, topology


def fresh(resume: bool = False, project: str = "setu-gate-fresh-0071") -> None:
    path = WORK / ("fresh.json" if project == "setu-gate-fresh-0071" else project + ".json")
    if path.exists() and not resume:
        raise RuntimeError(
            "fresh gate already exists; inspect it rather than resetting its volumes"
        )
    config = topology("setu-demo:local")
    config["name"] = project
    for spec in config["services"].values():
        spec.pop("ports", None)
    for name, volume in config["volumes"].items():
        volume["name"] = project + "-" + name
    path.write_text(json.dumps(config))
    prefix = ["docker", "compose", "-p", project, "-f", str(path)]
    for roles in [("insurance", "morth"), ("anpr", "theft"), ("rto",), ("main",)]:
        run([*prefix, "up", "-d", "--wait", *roles])
        print("fresh", roles, "healthy", flush=True)
    report = {}
    for source in SOURCES:
        code = f"""import json,httpx
from pathlib import Path
from manage.deployment import SOURCE_PORTS
from common.source_access import source_key
s=httpx.get('http://127.0.0.1:'+str(SOURCE_PORTS[{source!r}])+'/records').json()
assert s['complete'] and s['rows_returned']>0
assert (Path('/opt/setu/var')/({source!r}+'.initialized')).is_file()
assert source_key(Path('/opt/setu'),{source!r})
print(json.dumps(dict(rows=s['rows_returned'],complete=s['complete'],key_generated=True)))"""
        report[source] = json.loads(run([*prefix, "exec", "-T", source, "python", "-c", code]))
    code = """import json,httpx
from pathlib import Path
from mediator.record_search import match_vehicles
r=match_vehicles(Path('/opt/setu'),'ZZ0AAA0001')
assert all(s.state=='no-response' for s in r.sources)
print(json.dumps(dict(empty_main=True)))"""
    report["main"] = json.loads(run([*prefix, "exec", "-T", "main", "python", "-c", code]))
    report["scope"] = "cold current image; new independent volumes; no host ports"
    store_results("fresh_start", report)
    run([*prefix, "down"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--project", default="setu-gate-fresh-0071")
    args = parser.parse_args()
    fresh(args.resume, args.project)
