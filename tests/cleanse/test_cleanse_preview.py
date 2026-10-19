"""SETU-0069 preview over the generated Part A + B corpus: acceptance cases and boundaries."""

from __future__ import annotations

import ast
import copy
from pathlib import Path

import pytest
from cleanse_corpus import (
    config,
    dictionaries,
    edited,
    fixture_reads,
    native,
    reports,
    seed_knowledge,
)

from cleanse.features import LINK_MAX_DISTANCE, LINK_MIN_MARGIN, Linker
from cleanse.menu import FEATURES
from cleanse.preview import Knowledge, TargetNotFound, preview
from cleanse.proposals import IMAGE_SCOPE, PlateInput, Proposal
from cleanse.rdr import Conclusion, Predicate, add_rule, check_cornerstones
from record_match.measures import weighted_levenshtein
from record_match.rank import comparison

ROOT = Path(__file__).resolve().parents[2]
NOW = "2026-10-19T00:00:00Z"


def run(rows=None, knowledge: Knowledge | None = None, **kwargs):
    return preview(
        reports=reports(rows, down=kwargs.pop("down", ())),
        knowledge=knowledge or seed_knowledge(),
        dictionaries=dictionaries(),
        config=config(),
        **kwargs,
    )


def by_field(result) -> dict[str, Proposal]:
    return {p.field: p for p in result.proposals}


def ocr(text: str, read: int) -> PlateInput:
    return PlateInput(
        text=text,
        origin="ocr",
        hypothesis_id="h-1",
        region_id="r-1",
        image_origin={"kind": "stored ANPR image", "read_id": read, "sha256": "0" * 64},
    )


def test_read_900060_previews_blue_and_test_model_with_rto_witness_and_path() -> None:
    fields = by_field(run(scope="read", read_id=900060))
    colour, model = fields["colour"], fields["model"]
    assert (colour.raw, colour.status, colour.suggested) == ("BLU", "proposed", "BLUE")
    assert (model.raw, model.status, model.suggested) == ("TST MODEL", "proposed", "TEST MODEL")
    for proposal, attribute in ((colour, "colour"), (model, "model")):
        assert (proposal.source, proposal.relation, proposal.key) == (
            "anpr",
            "observed_vehicle",
            {"read_id": 900060},
        )
        [witness] = proposal.witnesses
        assert (witness.source, witness.relation, witness.attribute) == (
            "rto",
            "registration",
            attribute,
        )
        assert witness.key == {"registration_mark": "ZZ-0A-BA-0060"}
        assert witness.link == "approximate" and witness.link_distance == pytest.approx(0.6)
        assert witness.link_origin == "recorded" and witness.link_input == "ZZOABA006O"
        assert proposal.case["witness.value"] == proposal.suggested
        assert len(proposal.content_hash) == 64
        assert proposal.plate_link is not None and proposal.plate_link.state == "linked"
    # Full RDR path: default, missing (false), clean (false), alias (true) → R5 concludes.
    assert [(v.rule_id, v.satisfied, v.next) for v in colour.path] == [
        ("colour-R1", True, "except"),
        ("colour-R2", False, "else"),
        ("colour-R3", False, "else"),
        ("colour-R5", True, "except"),
        ("colour-R6", False, "else"),
        ("colour-R12", False, "stop"),
    ]
    assert colour.rule_id == "colour-R5"
    conflict_check = next(v for v in colour.path if v.rule_id == "colour-R6").predicates
    assert [(r.text, r.result) for r in conflict_check] == [
        ("witness.state equals 'linked'", True),
        ("witness.value differs_from lookup.candidate", False),
    ]
    assert {c.value for c in colour.competing} >= {"BLUE"}
    assert fields["make"].status == fields["body"].status == "clean"


def test_unseen_noisy_colour_becomes_blue_only_after_a_published_contextual_exception() -> None:
    rows = edited(observed={900060: {"colour_seen": "BLU_EVAL"}})
    before = copy.deepcopy(rows)
    first = by_field(run(rows, scope="read", read_id=900060))["colour"]
    assert (first.status, first.status_label, first.suggested) == (
        "unresolved",
        "Unresolved anomaly",
        None,
    )
    assert first.case["lookup.state"] == "partial" and first.case["lookup.residue"] == "EVAL"
    assert first.case["witness.value"] == "BLUE"
    knowledge = seed_knowledge()
    tree, rule, where = add_rule(
        knowledge.trees["colour"],
        first.case,
        label="Partial colour confirmed by the RTO colour",
        predicates=(
            Predicate(feature="lookup.state", op="equals", value="partial"),
            Predicate(feature="witness.source", op="equals", value="rto"),
            Predicate(feature="witness.value", op="same_as", other="lookup.candidate"),
        ),
        conclusion=Conclusion(action="propose_witness"),
        rationale="The RTO colour names the colour the recorded prefix names.",
        actor="evaluator",
        created_at=NOW,
        knowledge_version=2,
    )
    assert (where.parent_id, where.branch) == ("colour-R10", "else")
    assert all(r.passed for r in check_cornerstones(tree, new_rule=rule.id))
    published = Knowledge(version=2, digest="v2", trees={**knowledge.trees, "colour": tree})
    after = by_field(run(rows, published, scope="read", read_id=900060))["colour"]
    assert (after.status, after.suggested, after.raw) == ("proposed", "BLUE", "BLU_EVAL")
    assert after.rule_id == rule.id and after.knowledge_version == 2
    assert rows == before  # preview never changes the native rows it was given
    # The same exception leaves an unrelated unknown value alone.
    unknown = edited(observed={900060: {"colour_seen": "UNKNOWN_COLOUR"}})
    still = by_field(run(unknown, published, scope="read", read_id=900060))["colour"]
    assert (still.status, still.suggested) == ("unresolved", None)


def test_a_broad_take_the_witness_rule_regresses_a_cornerstone() -> None:
    rows = edited(observed={900060: {"colour_seen": "BLU_EVAL"}})
    case = by_field(run(rows, scope="read", read_id=900060))["colour"].case
    tree, rule, _ = add_rule(
        seed_knowledge().trees["colour"],
        case,
        label="Always trust RTO",
        predicates=(Predicate(feature="witness.value", op="is_present"),),
        conclusion=Conclusion(action="propose_witness"),
        rationale="too broad",
        actor="evaluator",
        created_at=NOW,
        knowledge_version=2,
    )
    failed = [r for r in check_cornerstones(tree, new_rule=rule.id) if not r.passed]
    assert [r.rule_id for r in failed] == ["colour-R1"]
    assert failed[0].expected.status == "unresolved"
    assert failed[0].actual.key() == ("proposed", "BLUE")


def test_unknown_colour_stays_unresolved_rather_than_invented() -> None:
    rows = edited(observed={900060: {"colour_seen": "UNKNOWN_COLOUR"}})
    colour = by_field(run(rows, scope="read", read_id=900060))["colour"]
    assert (colour.status, colour.suggested, colour.rule_id) == ("unresolved", None, "colour-R1")
    assert colour.case["witness.value"] == "BLUE"  # a witness exists and is still not used


def test_plate_image_evidence_links_but_never_observes_make_or_colour() -> None:
    [missing_read, _] = fixture_reads("FIXTURE_B_CONTEXT_MISSING_CONFLICT_01")
    result = run(scope="read", read_id=missing_read, inputs=(ocr("ZZ0RKS2330", missing_read),))
    for proposal in result.proposals:
        assert proposal.raw is None and proposal.status == "missing"
        assert proposal.suggested is None and proposal.image_scope == IMAGE_SCOPE
        assert proposal.observation_origin.startswith("ANPR roadside classifier")
        assert proposal.plate_evidence[0].origin == "ocr"
    assert by_field(result)["colour"].case["witness.value"] == "BLUE"
    # A damaged recorded plate (adjacent swap, distance 2) has no witness; an OCR read of
    # the image links it, and the ANPR observation, not the image, supplies the colour.
    [swapped, _] = fixture_reads("FIXTURE_B_TRANSPOSITION_01")
    recorded = by_field(run(scope="read", read_id=swapped))["colour"]
    assert recorded.plate_link.state == "no_link" and recorded.witnesses == ()
    linked = by_field(run(scope="read", read_id=swapped, inputs=(ocr("ZZ0IDW1816", swapped),)))
    colour = linked["colour"]
    assert colour.status == "clean" and colour.witnesses[0].link_origin == "ocr"
    assert colour.plate_link.input.image_origin["kind"] == "stored ANPR image"
    assert all(p.observation_origin.startswith("ANPR") for p in linked.values())


def test_gt_nested_exception_on_the_corpus_cornerstones() -> None:
    expected = {"FIXTURE_B_GT_A": "GRAND TOURER", "FIXTURE_B_GT_B": "GRAN TOURISMO"}
    for fixture, value in expected.items():
        for read in fixture_reads(fixture):
            model = by_field(run(scope="read", read_id=read))["model"]
            assert (model.raw, model.status, model.suggested) == ("GT", "proposed", value)
            assert model.rule_id == ("model-R8" if value == "GRAND TOURER" else "model-R9")
    # GT on a make with no published expansion stays unresolved.
    read = fixture_reads("FIXTURE_B_CLEAN_01")[0]
    rows = edited(observed={read: {"model_seen": "GT"}})
    model = by_field(run(rows, scope="read", read_id=read))["model"]
    assert (model.status, model.rule_id) == ("unresolved", "model-R10")


def test_live_insert_modify_and_delete_are_reflected_on_the_next_preview() -> None:
    rows = edited()
    rows["anpr"]["plate_reads"].append(
        {"read_id": 990069, "plate_text": "ZZ 6Q HR 4803", "camera_id": "CAM", "image_ref": None}
    )
    rows["anpr"]["observed_vehicle"].append(
        {
            "read_id": 990069,
            "colour_seen": "BLUEE",
            "make_seen": "TESTMAKE",
            "model_seen": None,
            "body_type": "SEDAN",
            "axle_count": 2,
        }
    )
    inserted = by_field(run(rows, scope="read", read_id=990069))
    assert (inserted["colour"].status, inserted["colour"].suggested) == ("proposed", "BLUE")
    assert inserted["colour"].rule_id == "colour-R7" and inserted["model"].status == "missing"
    old_hash = inserted["colour"].content_hash
    rows["anpr"]["observed_vehicle"][-1]["colour_seen"] = "RED"
    modified = by_field(run(rows, scope="read", read_id=990069))["colour"]
    assert modified.status == "conflict" and modified.content_hash != old_hash
    whole = run(rows)
    assert any(p.key == {"read_id": 990069} for p in whole.proposals)
    rows["anpr"]["observed_vehicle"].pop()
    rows["anpr"]["plate_reads"].pop()
    with pytest.raises(TargetNotFound):
        run(rows, scope="read", read_id=990069)
    assert not any(p.key == {"read_id": 990069} for p in run(rows).proposals)


def test_rto_outage_keeps_anpr_preview_with_unavailable_witnesses() -> None:
    result = run(scope="read", read_id=900060, down=("rto",))
    assert not result.complete and "RTO no response" in result.message
    colour = by_field(result)["colour"]
    assert colour.case["witness.state"] == "unavailable"
    # The alias needs no witness; a witness-dependent fuzzy correction is withheld.
    assert (colour.status, colour.suggested) == ("proposed", "BLUE")
    rows = edited(observed={900060: {"colour_seen": "BLUEE"}})
    fuzzy = by_field(run(rows, scope="read", read_id=900060, down=("rto",)))["colour"]
    assert (fuzzy.status, fuzzy.suggested) == ("proposed", "BLUE")
    whole = run(down=("rto",))
    assert whole.counts["colour"]["proposed"] > 0 and not whole.complete
    with pytest.raises(TargetNotFound, match="RTO no response"):
        run(scope="registration", registration_mark="ZZ0ABA0060", down=("rto",))


def test_rto_desk_typos_are_corrected_only_with_the_anpr_witness() -> None:
    result = run(scope="registration", registration_mark="ZZ9TVG0350")
    fields = by_field(result)
    assert (fields["colour"].raw, fields["colour"].suggested) == ("BULE", "BLUE")
    assert (fields["model"].raw, fields["model"].suggested) == ("TSET MODEL", "TEST MODEL")
    assert {w.source for w in fields["colour"].witnesses} == {"anpr"}
    assert len(fields["colour"].witnesses) == 2


def test_whole_corpus_preview_lists_anomalies_and_counts_everything() -> None:
    result = run()
    total = sum(sum(c.values()) for c in result.counts.values())
    assert total == 4 * len(native()["anpr"]["observed_vehicle"]) + 3 * len(
        native()["rto"]["registration"]
    )
    assert {p.status for p in result.proposals} <= {"proposed", "conflict", "unresolved"}
    assert result.source_writes == 0 and result.complete
    assert result.elapsed_ms < 20_000


def test_case_features_come_only_from_the_published_menu() -> None:
    for proposal in run(scope="read", read_id=900060).proposals:
        assert set(proposal.case) == set(FEATURES)


def test_witness_links_equal_an_exhaustive_oracle() -> None:
    rto = reports()["rto"].snapshot
    linker = Linker(rto, config())
    values = sorted(
        {
            comparison(str(r.values["registration_mark"]))
            for r in rto.records
            if r.relation == "registration"
        }
    )
    queries = [comparison(r["plate_text"]) for r in native()["anpr"]["plate_reads"][::7]]
    queries += ["ZZOABA006O", "ZZ0AAA0O01", "ZZ0IDW1816", "ZZI0DW1816", "XZ0ABA0060"]
    for query in queries:
        link, row = linker.link((PlateInput(text=query, origin="typed"),))
        distances = sorted(
            (weighted_levenshtein(query, v, config=linker.measure_config).distance, v)
            for v in values
        )
        best, value = distances[0]
        if best > LINK_MAX_DISTANCE:
            assert link.state == "no_link", query
            continue
        rivals = [d for d, v in distances[1:] if d < best + LINK_MIN_MARGIN]
        assert link.state == ("ambiguous_link" if rivals else "linked"), query
        assert link.distance == pytest.approx(best)
        if row is not None:
            assert comparison(str(row.values["registration_mark"])) == value


def test_request_time_cleansing_never_reads_truth() -> None:
    for path in sorted((ROOT / "src" / "cleanse").glob("*.py")):
        text = path.read_text()
        tree = ast.parse(text)
        modules = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        modules += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
        assert not any(m.startswith(("sources", "wrappers", "mediator", "gui")) for m in modules), (
            path
        )
        assert "benchmarks" not in text and "manifest" not in text and "FIXTURE_" not in text, path
