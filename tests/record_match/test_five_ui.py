from typing import Any

from test_routes import TARGET, chain, csrf  # noqa: F401


def test_reverse_screen_and_refresh_keep_five_source_coverage(chain: Any) -> None:  # noqa: F811
    reverse = chain.rpc("POST", "/match/records", {"plate": TARGET})
    assert reverse["direction"] == "reverse"
    assert {s["source_id"] for s in reverse["sources"]} == {
        "rto",
        "anpr",
        "insurance",
        "theft",
        "morth",
    }
    assert any(c["plate"]["record"]["source_id"] == "anpr" for c in reverse["candidates"])
    page = chain.gui.get("/match/records", params={"plate": TARGET})
    assert page.status_code == 200
    assert "Noisy records" in page.text and "Refresh results" in page.text
    assert "match_results.js" in page.text
    assert "data-match-payload" in page.text
    token = csrf(chain.gui, "/match")
    updated = chain.gui.post(
        "/match/query",
        json={
            "csrf": token,
            "plate": TARGET,
            "reverse": True,
            "context": {"model": "Swfit", "colour": "BLU"},
        },
    )
    assert updated.status_code == 200
    assert updated.json()["query_context"]["model"] == "Swfit"
    chain.state["rto_down"] = True
    down = chain.gui.get("/match/records", params={"plate": TARGET})
    assert "Results incomplete" in down.text and "no response" in down.text
    assert chain.gui.post("/match/query", json={"plate": TARGET}).status_code == 403
