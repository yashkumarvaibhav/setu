"""A partial witness set cannot prove a unique cleansing identity."""

from pathlib import Path

from cleanse.features import Linker
from common.records import make_snapshot
from record_match.rank import load_config

ROOT = Path(__file__).resolve().parents[2]


def test_partial_rto_snapshot_never_claims_unique_witness():
    row = {"registration_mark": "ZZ0AAA0001", "model": "TEST MODEL", "colour": "BLUE"}
    snapshot = make_snapshot(
        "rto", [("registration", {"registration_mark": row["registration_mark"]}, row)], cap=0
    )
    # Keep the visible matching row but declare the genuine cap boundary.
    snapshot = snapshot.model_copy(
        update={
            "records": make_snapshot(
                "rto", [("registration", {"registration_mark": row["registration_mark"]}, row)]
            ).records
        }
    )
    from cleanse.proposals import PlateInput

    link, record = Linker(snapshot, load_config(ROOT)).link(
        (PlateInput(text="ZZ0AAA0001", origin="recorded"),)
    )
    assert record is None and link.state == "unavailable"
    assert "incomplete" in link.explanation.lower()
