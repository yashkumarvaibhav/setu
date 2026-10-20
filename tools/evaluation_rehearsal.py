#!/usr/bin/env python3
"""Local integration checks; usage and workflows are in docs/part-b/rehearsal.md.

Uses NEW named Compose state, never native stores. Setup refuses existing state.
Run stages sequentially. Keep --work private (disposable login verifier).
"""

from __future__ import annotations

import argparse
import html
import re
import secrets
import time
from pathlib import Path
from typing import Any

import deployment_gate as gate


def configure(work: Path, project: str) -> None:
    if not re.fullmatch(r"setu-rehearsal-[a-z0-9-]+", project):
        raise ValueError("use a new project named setu-rehearsal-<suffix>")
    gate.WORK = work.resolve()
    gate.CONFIG = gate.WORK / "compose.json"
    gate.RESULTS = gate.WORK / "results.json"
    gate.PROJECT = project


def form_write(held: Any, source: str, relation: str, key: str, values: dict, action: str) -> dict:
    """Actual CSRF review/confirmation HTTP forms; not a browser-click claim."""
    from deployment_lifecycle import rpc

    state = None
    if action != "insert":
        result = rpc("GET", f"/registry/{source}/state/{relation}/{key}")
        assert result["status"] == 200, result
        state = result["body"]
    schema = gate.execute(
        source,
        "import httpx; print(httpx.get('http://127.0.0.1:"
        f"{gate.PORTS[source]}/editor-schema').text)",
    )
    spec = next(r for r in schema["relations"] if r["name"] == relation)
    data = {
        "csrf": gate.csrf(held),
        "source": source,
        "relation": relation,
        "key": key,
        "action": action,
        "reason": "Synthetic final evaluation rehearsal",
    }
    if state:
        data.update(
            expected_hash=state["record"]["content_hash"],
            expected_children_hash=state["children_hash"],
        )
    if action != "delete":
        for attr in spec["attributes"]:
            name, value = attr["name"], values.get(attr["name"])
            if value is None and attr["nullable"]:
                data["null__" + name] = "yes"
            else:
                data["v__" + name] = (
                    str(value).lower() if isinstance(value, bool) else str(value or "")
                )
    review = held.post("/data/review", data=data)
    review.raise_for_status()
    draft = re.search(r'name="draft" value="([^"]+)"', review.text)
    assert draft, review.text[-2000:]
    data.update(draft=html.unescape(draft[1]), confirmed="yes")
    saved = held.post("/data/save", data=data)
    saved.raise_for_status()
    assert "saved=1" in str(saved.url), saved.text[-2000:]
    history = rpc("GET", f"/registry/{source}/history/{relation}/{key}")
    assert history["status"] == 200
    return history["body"]["entries"][0]


def unpredictable() -> None:
    """Choose values now; no fixture ID, label lookup or expected match list."""
    from deployment_lifecycle import rpc, scan_source

    token = secrets.token_hex(4).upper()
    plate = "ZZ9Q" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(2))
    plate += f"{secrets.randbelow(10000):04d}"
    read_id = 1000000 + secrets.randbelow(100000000)
    baseline = {s: gate.snap(s)["digest"] for s in ("rto", "anpr")}
    registration = gate.execute(
        "rto",
        "import json; from manage.part_b_verify import recipe,ROOT; "
        "print(json.dumps(recipe(ROOT,'rto')))",
    )
    registration.update(
        registration_mark=plate,
        chassis_no="REHEARSAL-" + token,
        engine_no="REHEARSAL-" + token,
        make="TATA",
        model="NEXON",
        colour="BLUE",
    )
    read = gate.execute(
        "anpr",
        "import json; from manage.part_b_verify import recipe,ROOT; "
        "print(json.dumps(recipe(ROOT,'anpr')))",
    )
    read.update(read_id=read_id, plate_text=plate, ocr_confidence=0.87)
    initial = {"registration": registration.copy(), "read": read.copy()}
    checks = []
    gate.store_results(
        "unpredictable",
        {
            "plate": plate,
            "read_id": read_id,
            "initial": initial,
            "checks": [],
            "baseline_restored": False,
        },
    )
    with gate.client() as held:
        for source, relation, key, values in (
            ("rto", "registration", plate, registration),
            ("anpr", "plate_reads", str(read_id), read),
        ):
            assert rpc("GET", f"/registry/{source}/state/{relation}/{key}")["status"] == 404
            form_write(held, source, relation, key, values, "insert")
        for action in ("insert", "modify", "delete"):
            if action == "modify":
                registration["colour"], read["ocr_confidence"] = "GOLD", 0.73
                for source, relation, key, values in (
                    ("rto", "registration", plate, registration),
                    ("anpr", "plate_reads", str(read_id), read),
                ):
                    before = gate.snap(source)
                    form_write(held, source, relation, key, values, "update")
                    after = gate.snap(source)
                    assert after["rows_returned"] == before["rows_returned"]
                    assert after["digest"] != before["digest"]
            if action == "delete":
                form_write(held, "anpr", "plate_reads", str(read_id), {}, "delete")
                form_write(held, "rto", "registration", plate, {}, "delete")
            observations = []
            for reverse in (False, True):
                result = gate.search(held, plate, reverse)
                assert result["complete"]
                found = [
                    e
                    for e in result["record_pool"]
                    if (
                        e["plate"]["record"]["source_id"] == "rto"
                        and e["plate"]["record"]["key"].get("registration_mark") == plate
                    )
                    or (
                        e["plate"]["record"]["source_id"] == "anpr"
                        and e["plate"]["record"]["key"].get("read_id") == read_id
                    )
                ]
                assert len(found) == (0 if action == "delete" else 2)
                if action != "delete":
                    assert all(e["plate"]["raw"] == plate for e in found)
                    rto = next(e for e in found if e["plate"]["record"]["source_id"] == "rto")
                    assert rto["context"]["model"]["raw"] == "NEXON"
                    assert rto["context"]["colour"]["raw"] == registration["colour"]
                observations.append({"reverse": reverse, "records": found})
            for source in ("rto", "anpr"):
                scan_source(source, gate.snap(source)["digest"])
            checks.append(
                {"action": action, "observations": observations, "cleansing_current": True}
            )
            gate.store_results(
                "unpredictable",
                {
                    "plate": plate,
                    "read_id": read_id,
                    "initial": initial,
                    "checks": checks,
                    "baseline_restored": False,
                },
            )
    assert all(gate.snap(s)["digest"] == v for s, v in baseline.items())
    gate.store_results(
        "unpredictable",
        {
            "plate": plate,
            "read_id": read_id,
            "initial": initial,
            "checks": checks,
            "baseline_restored": True,
            "selection": "random at execution; no fixture ID or expected match list",
        },
    )
    print("Unpredictable values/absence PASS", plate, read_id, flush=True)


def extra_inputs() -> None:
    case_digest = gate.snap("morth")["digest"]
    with gate.client() as held:
        checks = {}
        for name, plate in (
            ("clean", "ZZ0ABA0060"),
            ("noisy", "ZZOABA006O"),
            ("hard_negative", "ZZ0AAA0001"),
            ("no_match", "ZZ9QQQ9999"),
        ):
            started = time.monotonic()
            result = gate.search(held, plate)
            assert result["complete"]
            checks[name] = {
                "query": plate,
                "kind": result["kind"],
                "candidate_count": len(result["candidates"]),
                "elapsed_s": round(time.monotonic() - started, 3),
            }
            gate.store_results("input_paths", checks)
        for name in ("white", "two-plates", "no-plate", "rotated-blurred"):
            fixture = gate.ROOT / "docs/part-b/ocr-fixtures" / (name + ".png")
            response = held.post(
                "/ocr",
                content=fixture.read_bytes(),
                headers={"X-CSRF-Token": gate.csrf(held), "Content-Type": "image/png"},
            )
            response.raise_for_status()
            checks[name] = response.json()
            gate.store_results("input_paths", checks)
    unpredictable()
    rules_and_repairs()
    stale_after_restart()
    assert gate.snap("morth")["digest"] == case_digest
    gate.store_results("approximate_search_has_no_case_side_effect", True)


def rules_and_repairs() -> None:
    from deployment_lifecycle import rpc

    baseline = gate.snap("anpr")["digest"]
    rows = gate.snap("anpr")["records"]
    nested = []
    for row in rows:
        if row["relation"] == "observed_vehicle" and row["values"].get("model_seen") == "GT":
            result = rpc(
                "POST",
                "/cleanse/preview",
                {
                    "scope": "read",
                    "read_id": row["key"]["read_id"],
                },
            )
            assert result["status"] == 200
            p = next(p for p in result["body"]["proposals"] if p["field"] == "model")
            nested.append(p)
    assert {p["suggested"] for p in nested} >= {"GRAND TOURER", "GRAN TOURISMO"}
    gate.store_results("nested_rdr", nested)
    path = "/registry/anpr/state/observed_vehicle/900060"
    old = rpc("GET", path)["body"]["record"]["values"]
    with gate.client() as held:
        changed = dict(old, colour_seen="BLU_EVAL")
        edit = form_write(held, "anpr", "observed_vehicle", "900060", changed, "update")
        body = {
            "target": {"source": "anpr", "field": "colour", "read_id": 900060},
            "label": "Rehearsal unseen colour exception",
            "predicates": [
                {"feature": "value.raw", "op": "equals", "value": "BLU_EVAL"},
                {"feature": "context.make", "op": "equals", "value": "TESTMAKE"},
            ],
            "conclusion": {"action": "propose_value", "value": "BLUE"},
            "rationale": "Reviewed synthetic RTO BLUE witness",
            "actor": "rehearsal-operator",
        }
        draft = rpc("POST", "/cleanse/drafts", body)
        assert draft["status"] == 200, draft
        draft = draft["body"]
        checked = rpc("POST", f"/cleanse/drafts/{draft['id']}/check")
        assert checked["status"] == 200 and checked["body"]["check"]["passed"], checked
        published = rpc(
            "POST",
            f"/cleanse/drafts/{draft['id']}/publish",
            {
                "actor": "rehearsal-operator",
            },
        )
        assert published["status"] == 200, published
        assert rpc("GET", path)["body"]["record"]["values"] == changed
        undo = rpc(
            "POST",
            f"/registry/anpr/audit/{edit['audit_ref']}/undo",
            {
                "reason": "Restore source after knowledge acquisition",
            },
        )
        assert undo["status"] == 200, undo
    gate.store_results(
        "cornerstone_publication",
        {
            "draft": draft,
            "check": checked["body"],
            "published": published["body"],
            "source_unchanged_by_publication": True,
        },
    )
    scan = rpc("POST", "/cleanse/scan", {"scope": "read", "read_id": 900060})
    assert scan["status"] == 200, scan
    review = rpc("POST", "/cleanse/review", {"scan": scan["body"]})
    assert review["status"] == 200, review
    items = review["body"]["items"]
    attrs = {a for item in items for a in item["values"]}
    assert attrs >= {"plate_text", "model_seen", "colour_seen"}, attrs
    applied = rpc(
        "POST",
        "/cleanse/apply",
        {
            "items": items,
            "reason": "Reviewed synthetic plate/model/colour rehearsal",
        },
    )
    assert applied["status"] == 200, applied
    outcomes = applied["body"]["outcomes"]
    assert all(o["status"] == "applied" for o in outcomes), outcomes
    plate = rpc("GET", "/registry/anpr/state/plate_reads/900060")["body"]
    context = rpc("GET", path)["body"]
    assert plate["record"]["values"]["plate_text"] == "ZZ0ABA0060"
    assert context["record"]["values"]["model_seen"] == "TEST MODEL"
    assert context["record"]["values"]["colour_seen"] == "BLUE"
    inverses = []
    for o in reversed(outcomes):
        undo = rpc(
            "POST",
            f"/registry/anpr/audit/{o['audit_ref']}/undo",
            {
                "reason": "Restore reviewed synthetic three-field rehearsal",
            },
        )
        assert undo["status"] == 200, undo
        inverses.append(undo["body"])
    assert gate.snap("anpr")["digest"] == baseline
    gate.store_results(
        "three_field_apply",
        {
            "reviewed": items,
            "outcomes": outcomes,
            "readback": [plate, context],
            "inverses": inverses,
            "baseline_restored": True,
        },
    )
    print("Nested RDR, checked publication, plate/model/colour Apply and Undo PASS", flush=True)


def stale_after_restart() -> None:
    from deployment_lifecycle import persistence, rpc

    baseline = gate.snap("anpr")["digest"]
    gate.execute(
        "anpr", "from manage.part_b_verify import api,ROOT; api(ROOT,'anpr','insert'); print('{}')"
    )
    history = rpc("GET", "/registry/anpr/history/plate_reads/990071")
    assert history["status"] == 200
    ref = history["body"]["entries"][0]["audit_ref"]
    gate.execute(
        "anpr",
        "from manage.part_b_verify import direct,ROOT; direct(ROOT,'anpr','modify'); print('{}')",
    )
    # Includes acquired knowledge and the completed Apply/Undo audits, not just seed rules.
    persistence()
    refused = rpc(
        "POST",
        f"/registry/anpr/audit/{ref}/undo",
        {
            "reason": "Must refuse the pre-restart stale after-image",
        },
    )
    assert refused["status"] == 409, refused
    row = rpc("GET", "/registry/anpr/state/plate_reads/990071")
    assert row["body"]["record"]["values"]["plate_text"] == gate.FAR
    gate.execute(
        "anpr",
        "from manage.part_b_verify import direct,ROOT; direct(ROOT,'anpr','delete'); print('{}')",
    )
    assert gate.snap("anpr")["digest"] == baseline
    gate.store_results(
        "stale_undo_after_restart",
        {
            "status": 409,
            "later_direct_value_retained": gate.FAR,
            "acquired_rules_and_completed_inverse_audits_retained": True,
            "baseline_restored": True,
        },
    )
    print("Retained acquired rules/audits and stale Undo after restart PASS", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("setup", "matrix", "lifecycle", "extra", "stop"))
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--project", required=True)
    args = parser.parse_args()
    configure(args.work, args.project)
    if args.stage == "setup":
        gate.setup(None)
    elif args.stage == "matrix":
        gate.matrix()
    elif args.stage == "lifecycle":
        from deployment_lifecycle import lifecycle

        lifecycle()
    elif args.stage == "extra":
        extra_inputs()
    else:
        gate.compose("down")


if __name__ == "__main__":
    main()
