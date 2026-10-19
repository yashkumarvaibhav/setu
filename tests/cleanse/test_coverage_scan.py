"""Unknown identity and missing context must not be counted as proven noise."""

from pathlib import Path

from cleanse_corpus import reports

from cleanse.dictionary import load_dictionaries
from cleanse.preview import Knowledge
from cleanse.scan import scan
from cleanse.seed import seed_trees
from record_match.rank import load_config

ROOT = Path(__file__).resolve().parents[2]


def test_well_formed_unregistered_plate_is_unverified_not_plate_noise():
    from common.records import SnapshotReport, make_snapshot

    d = load_dictionaries(ROOT / "config/cleanse/dictionaries.json")
    held = reports()
    original = held["anpr"].snapshot
    rows = [
        r for r in original.records if r.relation != "plate_reads" or r.key["read_id"] != 900060
    ]
    old = next(
        r for r in original.records if r.relation == "plate_reads" and r.key["read_id"] == 900060
    )
    rows.append(old.model_copy(update={"values": {**old.values, "plate_text": "ZZ9UNV0074"}}))
    snap = make_snapshot("anpr", [(r.relation, r.key, r.values) for r in rows])
    held["anpr"] = SnapshotReport(source_id="anpr", state="answered", snapshot=snap, latency_ms=0)
    result = scan(
        reports=held,
        knowledge=Knowledge(version=1, digest="test", trees=seed_trees(d)),
        dictionaries=d,
        config=load_config(ROOT),
        read_image=lambda read: {"state": "unavailable"},
        scope="read",
        read_id=900060,
    )
    p = next(p for p in result["proposals"] if p["field"] == "plate")
    assert p["status"] == "unverified" and p["suggested"] is None
    assert p["remaining_reason"] == "identity_unverified"
    assert result["unverified_count"] >= 1
    assert result["missing_count"] == 0
    assert (
        result["listed"]
        == result["noise_count"] + result["unverified_count"] + result["missing_count"]
    )
    assert sum(result["remaining_reasons"].values()) == result["listed"]
    assert "not proof of noise" in p["remaining_explanation"]


def test_large_scan_pages_cards_without_dropping_remaining_counts(gui):
    import re

    page = gui.gui.get("/cleanse")
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text)[1]
    first = gui.gui.post(
        "/cleanse", data={"csrf": csrf, "scope": "all", "item_start": "0"}
    )
    assert first.status_code == 200
    assert first.text.count('class="card cleanse-proposal"') == 50
    assert "Next 50 review items" in first.text and "listed" in first.text
    second = gui.gui.post(
        "/cleanse", data={"csrf": csrf, "scope": "all", "item_page": "50"}
    )
    assert second.status_code == 200
    assert second.text.count('class="card cleanse-proposal"') <= 50
    assert "Previous 50 review items" in second.text
    assert "showing 51" in second.text
