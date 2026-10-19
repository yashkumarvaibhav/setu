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


def test_cap_no_match_and_error_states_in_both_directions(chain: Any, monkeypatch) -> None:  # noqa: F811
    import httpx

    from common.records import make_snapshot
    from mediator.catalog import SourceCatalog

    token = csrf(chain.gui, "/match")
    for reverse in (False, True):
        response = chain.gui.post(
            "/match/query", json={"csrf": token, "plate": "FARAWAY987654321", "reverse": reverse}
        )
        assert response.status_code == 200 and response.json()["kind"] == "no_match"
        assert response.json()["complete"] and not response.json()["candidates"]
    assert chain.gui.post("/match/query", json={"csrf": token, "plate": ""}).status_code == 400
    held = SourceCatalog.from_app(chain.root)

    def dispatch(request):
        if request.url.port == 7103:
            capped = make_snapshot(
                "rto",
                [
                    ("registration", {"registration_mark": TARGET}, {"registration_mark": TARGET}),
                    (
                        "registration",
                        {"registration_mark": "ZZ0AAA0002"},
                        {"registration_mark": "ZZ0AAA0002"},
                    ),
                ],
                cap=1,
            )
            return httpx.Response(200, json=capped.model_dump(mode="json"))
        return held.client.send(request)

    transport = httpx.Client(transport=httpx.MockTransport(dispatch))
    monkeypatch.setattr(
        SourceCatalog,
        "from_app",
        classmethod(
            lambda cls, root, client=None: SourceCatalog(held.registrations, client=transport)
        ),
    )
    for reverse in (False, True):
        response = chain.gui.post(
            "/match/query", json={"csrf": token, "plate": TARGET, "reverse": reverse}
        )
        result = response.json()
        assert result["message"] == "Results incomplete: source row cap exceeded"
        assert result["sources"][0]["state"] == "incomplete"
        assert result["sources"][0]["snapshot"]["cap"] == 1
        assert result["candidates"]
    page = chain.gui.get("/match/records", params={"plate": TARGET})
    assert "Results incomplete: source row cap exceeded" in page.text
