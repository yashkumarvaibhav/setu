"""Named field truth, planted ambiguity and entity-disjoint labels, never runtime features."""

from __future__ import annotations

import json

from sources.generator import FIXTURE_SCRAPPED_STILL_SIGHTED, generate_corpus
from sources.generator.part_b import COHORT_SIZES, generate_part_b


def test_named_ocr_fixture_and_context_cornerstones() -> None:
    corpus = generate_part_b()
    fixture = corpus.truth["fixtures"]["FIXTURE_B_OCR_SUBSTITUTION"]
    entity = next(e for e in corpus.truth["entities"] if e["id"] == fixture)
    assert entity["clean"] == {
        "plate": "ZZ0ABA0060",
        "make": "TESTMAKE",
        "model": "TEST MODEL",
        "colour": "BLUE",
        "body": "SEDAN",
    }
    read = next(r for r in corpus.datasets["anpr"]["plate_reads"] if r["read_id"] == 900060)
    assert read["plate_text"] == "ZZOABA006O"
    observation = next(
        r for r in corpus.datasets["anpr"]["observed_vehicle"] if r["read_id"] == 900060
    )
    assert (observation["make_seen"], observation["model_seen"], observation["colour_seen"]) == (
        "TESTMAKE",
        "TST MODEL",
        "BLU",
    )
    cornerstone = {
        e["clean"]["make"]: e for e in corpus.truth["entities"] if e["cohort"] == "cornerstone"
    }
    for make, model in [("TESTMAKE_A", "GRAND TOURER"), ("TESTMAKE_B", "GRAN TOURISMO")]:
        assert cornerstone[make]["clean"]["model"] == model
        assert any(r["recorded"].get("model_seen") == "GT" for r in cornerstone[make]["records"])


def test_every_cohort_has_named_entities_and_exact_field_truth() -> None:
    corpus = generate_part_b()
    for cohort, size in COHORT_SIZES.items():
        entities = [e for e in corpus.truth["entities"] if e["cohort"] == cohort]
        assert len(entities) == size, cohort
        assert all(e["fixture"].startswith("FIXTURE_B_") for e in entities)
    for entity in corpus.truth["entities"]:
        for record in entity["records"]:
            rows = corpus.datasets[record["source"]][record["relation"]]
            native = next(row for row in rows if all(row[k] == v for k, v in record["key"].items()))
            assert {k: native[k] for k in record["recorded"]} == record["recorded"]
            assert set(record["expected"]) == set(record["recorded"])
            assert set(record["noise"]) == {
                k for k in record["recorded"] if record["recorded"][k] != record["expected"][k]
            }
    for source in ("anpr", "rto", "insurance", "theft", "morth"):
        assert any(
            r["noise"]
            for e in corpus.truth["entities"]
            for r in e["records"]
            if r["source"] == source
        ), source
    rto_noise = {
        field
        for e in corpus.truth["entities"]
        for r in e["records"]
        if r["source"] == "rto"
        for field in r["noise"]
    }
    assert {"model", "colour"} <= rto_noise


def test_orphans_negatives_duplicates_and_no_match_have_labels() -> None:
    corpus = generate_part_b()
    entities = {e["id"]: e for e in corpus.truth["entities"]}
    for entity in entities.values():
        if entity["cohort"] == "orphan":
            assert not any(r["source"] == "rto" for r in entity["records"])
        if entity["cohort"] == "clean":
            reads = [r for r in entity["records"] if r["relation"] == "plate_reads"]
            assert len(reads) == 3
            assert reads[0]["recorded"] == reads[2]["recorded"]
    for pair in corpus.truth["hard_negatives"]:
        a, b = [entities[e] for e in pair]
        assert a["clean"]["plate"] != b["clean"]["plate"]
        assert (
            sum(x != y for x, y in zip(a["clean"]["plate"], b["clean"]["plate"], strict=True)) == 1
        )
        assert a["split"] == b["split"]
    assert len(corpus.truth["no_match"]) == 8
    assert all(q["expected_entities"] == [] for q in corpus.truth["no_match"])


def test_source_rows_have_no_truth_features_or_plate_derived_opaque_ids() -> None:
    corpus = generate_part_b()
    forbidden = {
        "entity_id",
        "truth_id",
        "canonical_plate",
        "expected",
        "split",
        "cohort",
        "fixture",
    }
    for relations in corpus.datasets.values():
        for rows in relations.values():
            for row in rows:
                assert not forbidden & row.keys()
    for entity in corpus.truth["entities"]:
        plate = entity["clean"]["plate"]
        for relations in corpus.datasets.values():
            for rows in relations.values():
                for row in rows:
                    for field in ("image_ref", "chassis_no", "engine_no", "evidence_bundle"):
                        assert plate not in str(row.get(field, ""))


def test_part_a_named_fixture_unchanged_and_part_b_is_reproducible() -> None:
    before = generate_corpus()
    a = generate_part_b()
    b = generate_part_b()
    assert json.dumps(a.truth, sort_keys=True) == json.dumps(b.truth, sort_keys=True)
    assert a.datasets == b.datasets
    assert before == generate_corpus()
    assert any(v.canon == FIXTURE_SCRAPPED_STILL_SIGHTED for v in before.vehicles)


def test_reserved_allocation_has_only_declared_close_neighbours() -> None:
    from sources.generator.part_b import FIXTURE_B_OCR_SUBSTITUTION, _distance
    from sources.generator.plates import RESERVED_PLATE

    corpus = generate_part_b()
    baseline = [v.canon for v in generate_corpus().vehicles]
    entities = corpus.truth["entities"]
    allowed = {frozenset(pair) for pair in corpus.truth["hard_negatives"]}
    for i, entity in enumerate(entities):
        plate = entity["clean"]["plate"]
        assert RESERVED_PLATE.fullmatch(plate)
        if plate != FIXTURE_B_OCR_SUBSTITUTION:
            assert all(_distance(plate, p) >= 4 for p in baseline)
        for other in entities[:i]:
            if frozenset((entity["id"], other["id"])) not in allowed:
                assert _distance(plate, other["clean"]["plate"]) >= 4


def test_generated_documents_allow_raw_noise_without_a_reserved_plate_validator() -> None:
    from sources.morth.schema import validate

    for relations in [generate_part_b().datasets["morth"]]:
        for relation, rows in relations.items():
            for row in rows:
                validate(relation, row)
    validate(
        "challan",
        {
            "challan_no": "TEST",
            "vehicle_id": "dl 8c ab 1234?",
            "issued_on": "01/01/2026",
            "section": "TEST",
            "amount_inr": 1,
            "paid": True,
        },
    )


def test_native_keys_are_unique_and_default_threshold_neighbours_are_planted() -> None:
    from mediator.resolve import confusion_distance

    corpus = generate_part_b()
    for relations in corpus.datasets.values():
        for rows in relations.values():
            keys = [next(iter(row.values())) for row in rows]
            assert len(keys) == len(set(keys))
    baseline = [v.canon for v in generate_corpus().vehicles]
    entities = corpus.truth["entities"]
    allowed = {frozenset(pair) for pair in corpus.truth["hard_negatives"]}
    for i, entity in enumerate(entities):
        plate = entity["clean"]["plate"]
        if plate != "ZZ0ABA0060":
            assert all(confusion_distance(plate, p) > 2 for p in baseline)
        for other in entities[:i]:
            if frozenset((entity["id"], other["id"])) not in allowed:
                assert confusion_distance(plate, other["clean"]["plate"]) > 2
