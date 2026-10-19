"""SETU-0069 offline field-level report on the validation split (labels used only here)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_tool():
    spec = importlib.util.spec_from_file_location(
        "cleanse_report", ROOT / "tools/cleanse_report.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_validation_has_no_clean_false_positives_or_wrong_corrections() -> None:
    result = load_tool().report("validation")
    assert result["errors"] == []
    for field, counts in result["fields"].items():
        assert counts.get("clean_false_positive", 0) == 0, field
        assert counts.get("wrong_correction", 0) == 0, field
    fields = result["fields"]
    assert fields["colour"]["corrected"] == 32 and fields["model"]["corrected"] == 36
    # Abstentions stay visible rather than being guessed away.
    assert fields["colour"].get("abstained_unresolved", 0) == 0
    assert fields["body"]["abstained_clean"] == 4  # wrong canonical body, no RTO body witness
    assert all(k.endswith(":clean") for k in result["part_a_baseline_unlabelled"])
    # The committed summary is exactly what the tool produces.
    committed = json.loads((ROOT / "docs/part-b/cleansing-validation.json").read_text())
    assert committed == json.loads(json.dumps(result, sort_keys=True))
