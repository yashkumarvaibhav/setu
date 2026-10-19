"""SETU-0069 mediator API: preview, acquisition, cornerstone check, publish, restart."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from cleanse_corpus import part_b, snapshot
from fastapi.testclient import TestClient

from common.apitoken import HEADER, derive_token
from common.records import make_snapshot
from mediator.app import create_app as mediator_app
from mediator.catalog import SourceCatalog, load_registrations

ROOT = Path(__file__).resolve().parents[2]
SECRET = "synthetic-operator-test-secret-only-123456789"
EXCEPTION = {
    "label": "Partial colour confirmed by the RTO colour",
    "predicates": [
        {"feature": "lookup.state", "op": "equals", "value": "partial"},
        {"feature": "witness.source", "op": "equals", "value": "rto"},
        {"feature": "witness.value", "op": "same_as", "other": "lookup.candidate"},
    ],
    "conclusion": {"action": "propose_witness"},
    "rationale": "The RTO colour names the colour the recorded prefix names.",
    "actor": "evaluator",
}
TARGET = {"source": "anpr", "field": "colour", "read_id": 900060}


def native_rows() -> dict[str, dict[str, list[dict[str, Any]]]]:
    data = part_b().datasets
    return copy.deepcopy(
        {
            "anpr": {r: data["anpr"][r] for r in ("plate_reads", "observed_vehicle", "cameras")},
            "rto": {"registration": data["rto"]["registration"]},
        }
    )


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    root = tmp_path / "main"
    (root / "config" / "cleanse").mkdir(parents=True)
    for name in ("services.toml", "record-matcher.toml", "cleanse/dictionaries.json"):
        shutil.copy(ROOT / "config" / name, root / "config" / name)
    (root / ".env").write_text("GUI_OPERATOR_SECRET=" + SECRET + "\n")
    (root / ".env").chmod(0o600)
    state: dict[str, Any] = {"rows": native_rows(), "down": set(), "methods": []}

    def dispatch(req: httpx.Request) -> httpx.Response:
        state["methods"].append((req.method, req.url.port, req.url.path))
        source = {7101: "anpr", 7103: "rto"}.get(req.url.port or 0)
        if source is None:
            return httpx.Response(200, json=make_snapshot("theft", []).model_dump(mode="json"))
        if source in state["down"]:
            raise httpx.ConnectError(f"{source} unavailable")
        return httpx.Response(
            200, json=snapshot(source, state["rows"][source]).model_dump(mode="json")
        )

    transport = httpx.Client(transport=httpx.MockTransport(dispatch))
    monkeypatch.setattr(
        SourceCatalog,
        "from_app",
        classmethod(
            lambda cls, app_root, client=None: SourceCatalog(
                load_registrations(app_root), client=transport
            )
        ),
    )

    def client() -> TestClient:
        return TestClient(mediator_app(root, autorun=False))

    held = SimpleNamespace(root=root, state=state, client=client(), restart=client)

    def call(method: str, path: str, body: dict | None = None, *, status: int = 200) -> Any:
        response = held.client.request(
            method, path, json=body, headers={HEADER: derive_token(SECRET)}
        )
        assert response.status_code == status, response.text
        return response.json()

    held.call = call
    return held


def colour(result: dict) -> dict:
    return next(p for p in result["proposals"] if p["field"] == "colour")


def read_preview(api: Any, **extra: Any) -> dict:
    return colour(
        api.call("POST", "/cleanse/preview", {"scope": "read", "read_id": 900060, **extra})
    )


def set_colour(api: Any, value: str) -> None:
    for row in api.state["rows"]["anpr"]["observed_vehicle"]:
        if row["read_id"] == 900060:
            row["colour_seen"] = value


def test_writes_require_the_operator_token(api: Any) -> None:
    bodies = {
        "/cleanse/preview": {},
        "/cleanse/case": {"target": TARGET},
        "/cleanse/drafts": {"target": TARGET, **EXCEPTION},
        "/cleanse/drafts/0123456789abcdef/check": None,
        "/cleanse/drafts/0123456789abcdef/publish": {},
        "/cleanse/drafts/0123456789abcdef/discard": None,
    }
    for path, body in bodies.items():
        assert api.client.post(path, json=body).status_code == 401, path
    assert api.client.get("/cleanse/knowledge").status_code == 401
    assert not (api.root / "var/cleanse").exists()


def test_blu_eval_is_unresolved_until_an_exception_is_checked_and_published(api: Any) -> None:
    set_colour(api, "BLU_EVAL")
    first = read_preview(api)
    assert (first["status_label"], first["suggested"]) == ("Unresolved anomaly", None)
    case = api.call("POST", "/cleanse/case", {"target": TARGET})
    assert case["placement"] == {"parent_id": "colour-R7", "branch": "else"}
    assert case["proposal"]["case"]["witness.value"] == "BLUE"
    assert "lookup.state" in case["menu"]["features"] and "eval" not in case["menu"]["operators"]
    draft = api.call("POST", "/cleanse/drafts", {"target": TARGET, **EXCEPTION})
    assert (draft["before"], draft["after"]) == ("unresolved", "proposed BLUE")
    assert draft["rule"]["cornerstone"]["target"]["key"] == {"read_id": 900060}
    assert draft["rule"]["cornerstone"]["case"]["value.raw"] == "BLU_EVAL"
    # The draft can be previewed; the published knowledge is unchanged until publish.
    assert read_preview(api, draft_id=draft["id"])["suggested"] == "BLUE"
    assert read_preview(api)["status"] == "unresolved"
    refused = api.call("POST", f"/cleanse/drafts/{draft['id']}/publish", {}, status=409)
    assert "Check cornerstone" in refused["detail"]
    checked = api.call("POST", f"/cleanse/drafts/{draft['id']}/check")
    assert checked["check"]["passed"] and len(checked["check"]["results"]) == 8
    version = api.call("POST", f"/cleanse/drafts/{draft['id']}/publish", {"actor": "evaluator"})
    assert (version["version"], version["added_rule"], version["field"]) == (
        2,
        "colour-R8",
        "colour",
    )
    after = read_preview(api)
    assert (after["status"], after["suggested"], after["raw"]) == ("proposed", "BLUE", "BLU_EVAL")
    assert after["rule_id"] == "colour-R8" and after["knowledge_version"] == 2
    assert after["path"][-1]["rule_id"] == "colour-R8" and after["path"][-1]["satisfied"]
    # Publishing reached no registry write; the stored raw value is still BLU_EVAL.
    assert {m for m, _, _ in api.state["methods"]} == {"GET"}
    row = next(r for r in api.state["rows"]["anpr"]["observed_vehicle"] if r["read_id"] == 900060)
    assert row["colour_seen"] == "BLU_EVAL"
    # UNKNOWN_COLOUR is still not invented under the published exception.
    set_colour(api, "UNKNOWN_COLOUR")
    assert read_preview(api)["status"] == "unresolved"


def test_knowledge_survives_restart_and_versions_are_append_only(api: Any) -> None:
    set_colour(api, "BLU_EVAL")
    draft = api.call("POST", "/cleanse/drafts", {"target": TARGET, **EXCEPTION})
    api.call("POST", f"/cleanse/drafts/{draft['id']}/check")
    api.call("POST", f"/cleanse/drafts/{draft['id']}/publish", {})
    api.client = api.restart()
    knowledge = api.call("GET", "/cleanse/knowledge")
    assert [v["version"] for v in knowledge["versions"]] == [2, 1]
    assert knowledge["current"]["trees"]["colour"]["rules"]["colour-R8"]["actor"] == "evaluator"
    assert knowledge["drafts"] == []
    assert read_preview(api)["suggested"] == "BLUE"
    assert (api.root / "var/cleanse/knowledge.json").is_file()


def test_a_regressing_rule_fails_its_check_and_cannot_be_published(api: Any) -> None:
    set_colour(api, "BLU_EVAL")
    broad = {
        **EXCEPTION,
        "label": "Always trust RTO",
        "predicates": [{"feature": "witness.value", "op": "is_present"}],
    }
    draft = api.call("POST", "/cleanse/drafts", {"target": TARGET, **broad})
    checked = api.call("POST", f"/cleanse/drafts/{draft['id']}/check")
    assert not checked["check"]["passed"]
    failed = [r for r in checked["check"]["results"] if not r["passed"]]
    assert [r["rule_id"] for r in failed] == ["colour-R1"]
    refused = api.call("POST", f"/cleanse/drafts/{draft['id']}/publish", {}, status=409)
    assert "did not pass" in refused["detail"]
    assert api.call("GET", "/cleanse/knowledge")["current"]["version"] == 1
    api.call("POST", f"/cleanse/drafts/{draft['id']}/discard")
    assert api.call("GET", "/cleanse/knowledge")["drafts"] == []


def test_a_draft_on_an_old_version_must_be_added_again(api: Any) -> None:
    set_colour(api, "BLU_EVAL")
    one = api.call("POST", "/cleanse/drafts", {"target": TARGET, **EXCEPTION})
    two = api.call("POST", "/cleanse/drafts", {"target": TARGET, **EXCEPTION, "label": "duplicate"})
    api.call("POST", f"/cleanse/drafts/{one['id']}/check")
    api.call("POST", f"/cleanse/drafts/{two['id']}/check")
    api.call("POST", f"/cleanse/drafts/{one['id']}/publish", {})
    refused = api.call("POST", f"/cleanse/drafts/{two['id']}/publish", {}, status=409)
    assert "add the exception again" in refused["detail"]


@pytest.mark.parametrize(
    ("change", "status", "message"),
    [
        ({"predicates": [{"feature": "truth.colour", "op": "equals", "value": "BLUE"}]}, 422, ""),
        (
            {"predicates": [{"feature": "lookup.state", "op": "equals", "value": "alias"}]},
            422,
            "must hold",
        ),
        ({"conclusion": {"action": "propose_value", "value": "BLU_EVAL"}}, 422, "dictionary"),
        ({"conclusion": {"action": "exec", "value": "print(1)"}}, 422, ""),
    ],
)
def test_invalid_exceptions_are_refused(api: Any, change: dict, status: int, message: str) -> None:
    set_colour(api, "BLU_EVAL")
    result = api.call(
        "POST", "/cleanse/drafts", {"target": TARGET, **EXCEPTION, **change}, status=status
    )
    assert message in str(result["detail"])


def test_unreadable_knowledge_is_reported_and_never_reseeded(api: Any) -> None:
    api.call("GET", "/cleanse/knowledge")
    path = api.root / "var/cleanse/knowledge.json"
    path.write_text("{not json")
    detail = api.call("GET", "/cleanse/knowledge", status=503)["detail"]
    assert "not reseeded" in detail
    assert path.read_text() == "{not json"


def test_source_outages_and_unknown_targets_are_explicit(api: Any) -> None:
    api.state["down"].add("rto")
    result = api.call("POST", "/cleanse/preview", {"scope": "read", "read_id": 900060})
    assert not result["complete"] and "RTO no response" in result["message"]
    assert colour(result)["case"]["witness.state"] == "unavailable"
    api.state["down"] = {"anpr"}
    gone = api.call("POST", "/cleanse/preview", {"scope": "read", "read_id": 900060}, status=404)
    assert "ANPR no response" in gone["detail"]
    api.state["down"] = set()
    api.call("POST", "/cleanse/preview", {"scope": "read", "read_id": 123}, status=404)
    api.call("POST", "/cleanse/preview", {"scope": "read"}, status=400)
    whole = api.call("POST", "/cleanse/preview", {})
    assert whole["complete"] and whole["source_writes"] == 0
    assert all(p["status"] in ("proposed", "conflict", "unresolved") for p in whole["proposals"])
