"""Pinned evaluator vocabulary and conservative decisions, without generator truth."""

from pathlib import Path

import pytest

from cleanse.dictionary import load_dictionaries
from cleanse.features import Witness, build_case
from cleanse.rdr import check_cornerstones, evaluate
from cleanse.seed import seed_trees

ROOT = Path(__file__).resolve().parents[2]

# field, raw, recorded make, independent witness, status, proposed canonical value
CASES = [
    ("model", "Hundai Creta", "Hyundai", None, "proposed", "CRETA"),
    ("make", "Hundai", None, None, "proposed", "HYUNDAI"),
    ("model", "Maruti Suzki Swfit", "Maruti Suzuki", None, "proposed", "SWIFT"),
    ("model", "Swfit", "Maruti Suzuki", None, "proposed", "SWIFT"),
    ("colour", "WHT", None, None, "proposed", "WHITE"),
    ("colour", "BLK", None, None, "proposed", "BLACK"),
    ("colour", "SLVR", None, None, "proposed", "SILVER"),
    ("colour", "GRY", None, None, "proposed", "GREY"),
    ("colour", "Pearl Arctic White", None, None, "proposed", "WHITE"),
    ("colour", "Polar White", None, None, "proposed", "WHITE"),
    ("colour", "Midnight Black", None, None, "proposed", "BLACK"),
    ("colour", "gray", None, None, "proposed", "GREY"),
    ("model", "  cReTa  ", "Hyundai", None, "clean", None),
    ("make", " maruti   suzuki ", None, None, "clean", None),
    ("model", "Royal Enfield Classic 350", "Royal Enfield", None, "proposed", "CLASSIC 350"),
    ("model", "Tata Ace", "Tata", None, "proposed", "ACE"),
    ("model", "Creta", "Toyota", None, "conflict", None),
    ("model", "Hyundai Creta", "Toyota", None, "conflict", None),
    ("model", "Swfit", "Toyota", None, "conflict", None),
    ("colour", "Pearl Arctic White", None, "BLUE", "conflict", None),
    ("model", "Uncatalogued Prototype", "Hyundai", None, "unverified", None),
    ("colour", "Mystic Aurora", None, None, "unverified", None),
    ("colour", "BLU_EVAL", None, "BLUE", "unresolved", None),
    ("colour", "BULE", None, None, "proposed", "BLUE"),
    ("model", "TSET MODEL", None, None, "proposed", "TEST MODEL"),
    ("colour", None, None, "BLUE", "missing", None),
    ("colour", "   ", None, "BLUE", "missing", None),
    ("model", "GT", "TESTMAKE_B", "GRAN TOURISMO", "proposed", "GRAN TOURISMO"),
    ("model", "GT", "TESTMAKE_A", "GRAND TOURER", "proposed", "GRAND TOURER"),
    ("colour", "White Black", None, None, "unresolved", None),
    ("colour", "Pearl Arctic White with Midnight Black Roof", None, None, "unresolved", None),
]


@pytest.fixture(scope="module")
def knowledge():
    d = load_dictionaries(ROOT / "config/cleanse/dictionaries.json")
    return d, seed_trees(d)


@pytest.mark.parametrize("field,raw,make,seen,status,suggested", CASES)
def test_evaluator_inputs(knowledge, field, raw, make, seen, status, suggested):
    d, trees = knowledge
    make_value = d.lookup("make", make).candidate if make else None
    lookup = d.lookup(field, raw, context_make=make_value)
    case = build_case(
        field_name=field,
        source="anpr",
        relation="observed_vehicle",
        lookup=lookup,
        context_make=make_value,
        witness=Witness(state="linked" if seen else "no_link", value=seen),
    )
    result = evaluate(trees[field], case)
    assert result.outcome.status == status, (lookup, result)
    assert result.outcome.value == suggested
    assert result.visits and result.rule_id


def test_every_acquired_cornerstone_passes(knowledge):
    _, trees = knowledge
    for tree in trees.values():
        assert all(r.passed for r in check_cornerstones(tree))


def test_families_and_synthetic_vocabulary_survive(knowledge):
    d, _ = knowledge
    for make in (
        "MARUTI SUZUKI",
        "HYUNDAI",
        "TATA",
        "MAHINDRA",
        "HONDA",
        "TOYOTA",
        "KIA",
        "MG",
        "RENAULT",
        "SKODA",
        "VOLKSWAGEN",
        "HERO",
        "BAJAJ",
        "TVS",
        "ROYAL ENFIELD",
        "ASHOK LEYLAND",
        "EICHER",
        "BHARATBENZ",
        "ZIPMOTO",
        "VAHAN",
    ):
        assert d.lookup("make", make).state == "canonical"
    assert d.lookup("model", "TEST MODEL").state == "canonical"
    assert d.lookup("colour", "BLU").candidate == "BLUE"


def test_dictionary_upgrade_appends_and_preserves_operator_versions_and_drafts(tmp_path):
    from dataclasses import replace

    from cleanse.knowledge import KnowledgeStore, State, Version, version_digest
    from cleanse.rdr import Conclusion, Predicate, Target
    from cleanse.seed import case, seed_tree

    d = load_dictionaries(ROOT / "config/cleanse/dictionaries.json")
    old = replace(d, version="cleanse-dict-2", digest="legacy-digest")
    trees = {f: seed_tree(old, f) for f in old.fields}
    store = KnowledgeStore(tmp_path, old)
    initial = Version(
        version=1,
        parent=None,
        created_at="2026-10-19T00:00:00Z",
        actor="seed",
        rationale="Legacy knowledge",
        dictionary_version=old.version,
        dictionary_digest=old.digest,
        trees=trees,
        digest=version_digest(trees, old.digest),
    )
    store._write(State(versions=(initial,)))
    draft = store.add_draft(
        case=case(old, "colour", "BLU_EVAL", "BLUE"),
        target=Target(
            source="anpr",
            relation="observed_vehicle",
            key={"read_id": 900060},
            attribute="colour_seen",
        ),
        label="Operator exception",
        predicates=(Predicate(feature="value.normalized", op="equals", value="BLU EVAL"),),
        conclusion=Conclusion(action="propose_value", value="BLUE"),
        rationale="Reviewed synthetic case",
        actor="operator",
    )
    store.check(draft.id)
    store.publish(draft.id, "operator")
    pending = store.add_draft(
        case=case(old, "colour", "BLU_NEW", "BLUE"),
        target=draft.target,
        label="Pending operator exception",
        predicates=(Predicate(feature="value.normalized", op="equals", value="BLU NEW"),),
        conclusion=Conclusion(action="propose_value", value="BLUE"),
        rationale="Pending synthetic case",
        actor="operator",
    )
    before = store.state()
    upgraded = KnowledgeStore(tmp_path, d).state()
    assert upgraded.versions[:-1] == before.versions
    assert upgraded.drafts == before.drafts and pending.id in upgraded.drafts
    assert upgraded.versions[-1].dictionary_digest == d.digest
    assert upgraded.versions[-1].parent == 2
    assert (
        evaluate(
            upgraded.versions[-1].trees["colour"], case(d, "colour", "BLU_EVAL", "BLUE")
        ).outcome.value
        == "BLUE"
    )
    assert (
        evaluate(
            upgraded.versions[-1].trees["colour"], case(d, "colour", "BULE", None)
        ).outcome.value
        == "BLUE"
    )
    assert KnowledgeStore(tmp_path, d).state() == upgraded


def test_matching_dictionary_candidate_cannot_override_make_family(knowledge):
    d, trees = knowledge
    lookup = d.lookup("model", "Swfit", context_make="TOYOTA")
    case = build_case(
        field_name="model",
        source="anpr",
        relation="observed_vehicle",
        lookup=lookup,
        context_make="TOYOTA",
        witness=Witness(state="linked", value="SWIFT"),
    )
    assert evaluate(trees["model"], case).outcome.status == "conflict"


def test_real_preview_parses_compound_models_and_preserves_unknown_missing(api):
    obs = next(r for r in api.state["rows"]["anpr"]["observed_vehicle"] if r["read_id"] == 900060)
    reg = next(
        r
        for r in api.state["rows"]["rto"]["registration"]
        if r["registration_mark"] == "ZZ-0A-BA-0060"
    )
    obs.update(make_seen="Hyundai", model_seen="Hundai Creta", colour_seen="Pearl Arctic White")
    reg.update(make="HYUNDAI", model="CRETA", colour="WHITE")
    result = api.call("POST", "/cleanse/preview", {"scope": "read", "read_id": 900060})
    fields = {p["field"]: p for p in result["proposals"]}
    assert fields["model"]["suggested"] == "CRETA" and fields["colour"]["suggested"] == "WHITE"
    assert fields["model"]["case"]["lookup.parsed_make"] == "HYUNDAI"
    obs["make_seen"] = "Toyota"
    result = api.call("POST", "/cleanse/preview", {"scope": "read", "read_id": 900060})
    assert next(p for p in result["proposals"] if p["field"] == "model")["status"] == "conflict"
    obs.update(model_seen="Uncatalogued Prototype", colour_seen=None)
    result = api.call("POST", "/cleanse/preview", {"scope": "read", "read_id": 900060})
    fields = {p["field"]: p for p in result["proposals"]}
    assert fields["model"]["status"] == "unverified" and fields["colour"]["status"] == "missing"
    assert fields["model"]["suggested"] is None and fields["colour"]["suggested"] is None


@pytest.mark.parametrize(
    "field,raw",
    [
        ("colour", "BLUE"),
        ("colour", "BLU"),
        ("colour", "BULE"),
        ("make", "HYUNDAI"),
        ("make", "MSIL"),
        ("make", "Hundai"),
        ("model", "CRETA"),
        ("model", "Hyundai Creta"),
        ("model", "Swfit"),
    ],
)
def test_disagreeing_independent_witnesses_block_dictionary_repairs(knowledge, field, raw):
    d, trees = knowledge
    lookup = d.lookup(field, raw)
    case = build_case(
        field_name=field,
        source="rto",
        relation="registration",
        lookup=lookup,
        context_make=None,
        witness=Witness(state="conflict", raw="two different independent values"),
    )
    assert evaluate(trees[field], case).outcome.status == "conflict"


def test_dictionary_upgrade_refuses_operator_cornerstone_regression_without_writing(tmp_path):
    from dataclasses import replace

    from cleanse.knowledge import (
        KnowledgeStore,
        KnowledgeUnreadable,
        State,
        Version,
        version_digest,
    )
    from cleanse.rdr import Conclusion, Predicate, Target
    from cleanse.seed import case, seed_tree

    d = load_dictionaries(ROOT / "config/cleanse/dictionaries.json")
    old = replace(d, version="cleanse-dict-2", digest="legacy-digest")
    trees = {f: seed_tree(old, f) for f in old.fields}
    store = KnowledgeStore(tmp_path, old)
    store._write(
        State(
            versions=(
                Version(
                    version=1,
                    parent=None,
                    created_at="2026-10-19",
                    actor="seed",
                    rationale="Legacy knowledge",
                    dictionary_version=old.version,
                    dictionary_digest=old.digest,
                    trees=trees,
                    digest=version_digest(trees, old.digest),
                ),
            )
        )
    )
    draft = store.add_draft(
        case=case(old, "colour", "BULE", None),
        target=Target(
            source="anpr",
            relation="observed_vehicle",
            key={"read_id": 900060},
            attribute="colour_seen",
        ),
        label="Operator override",
        predicates=(Predicate(feature="value.normalized", op="equals", value="BULE"),),
        conclusion=Conclusion(action="propose_value", value="RED"),
        rationale="Explicit operator cornerstone",
        actor="operator",
    )
    store.check(draft.id)
    store.publish(draft.id, "operator")
    # A genuine pre-coverage store has no derived coverage features in frozen cases.
    legacy = store.state()
    versions = []
    derived = {"lookup.safe_typo", "lookup.plausible", "lookup.family", "lookup.parsed_make"}
    for version in legacy.versions:
        legacy_trees = {}
        for field, tree in version.trees.items():
            rules = {}
            for rule_id, rule in tree.rules.items():
                stone = rule.cornerstone
                if stone is not None:
                    stone = stone.model_copy(
                        update={"case": {k: v for k, v in stone.case.items() if k not in derived}}
                    )
                rules[rule_id] = rule.model_copy(update={"cornerstone": stone})
            legacy_trees[field] = tree.model_copy(update={"rules": rules})
        versions.append(
            version.model_copy(
                update={"trees": legacy_trees, "digest": version_digest(legacy_trees, old.digest)}
            )
        )
    store._write(legacy.model_copy(update={"versions": tuple(versions)}))
    before = store.path.read_bytes()
    with pytest.raises(KnowledgeUnreadable, match="regresses cornerstone"):
        KnowledgeStore(tmp_path, d).current()
    assert store.path.read_bytes() == before
