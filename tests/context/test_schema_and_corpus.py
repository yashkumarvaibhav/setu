"""Part C step 1: every registry holds four or five related tables (`Part C §1`).

Entity information is distributed across tables joined by primary-key/foreign-key edges, so
that context discovery has something to walk. These tests pin four things: each source really
has the tables, the foreign keys resolve, the corpus rows honour them, and adding them did not
move a single Part A value.
"""

from __future__ import annotations

from collections import Counter

import pytest

from common.context import CONTEXT_RELATIONS, core_view
from common.descriptor import SourceDescriptor
from sources.generator.build import Corpus, generate_corpus
from wrappers import anpr, insurance, morth, rto, theft

DESCRIPTORS: dict[str, SourceDescriptor] = {
    "anpr": anpr.DESCRIPTOR,
    "insurance": insurance.DESCRIPTOR,
    "rto": rto.DESCRIPTOR,
    "theft": theft.DESCRIPTOR,
    "morth": morth.DESCRIPTOR,
}
RELATION_COLUMNS = {
    "anpr": anpr.RELATION_COLUMNS,
    "insurance": insurance.RELATION_COLUMNS,
    "rto": rto.RELATION_COLUMNS,
    "theft": theft.RELATION_COLUMNS,
    "morth": {name: tuple(p) for name, p in morth.PROJECTION.items()},
}


@pytest.mark.parametrize("source_id", sorted(DESCRIPTORS))
def test_every_source_has_four_or_five_tables(source_id: str) -> None:
    count = len(DESCRIPTORS[source_id].relations)
    assert count in {4, 5}, f"{source_id} declares {count} relations"


@pytest.mark.parametrize("source_id", sorted(DESCRIPTORS))
def test_the_descriptor_and_the_query_surface_name_the_same_tables(source_id: str) -> None:
    declared = {r.name: [a.name for a in r.attributes] for r in DESCRIPTORS[source_id].relations}
    served = {name: list(columns) for name, columns in RELATION_COLUMNS[source_id].items()}
    assert declared == served


@pytest.mark.parametrize("source_id", sorted(DESCRIPTORS))
def test_some_tables_are_joined_by_foreign_keys_within_the_source(source_id: str) -> None:
    descriptor = DESCRIPTORS[source_id]
    edges = [
        (r.name, a.name, a.references.relation, a.references.attribute)
        for r in descriptor.relations
        for a in r.attributes
        if a.references is not None
    ]
    assert len(edges) >= 3, f"{source_id}: only {len(edges)} PK/FK edge(s): {edges}"
    # An edge may only point inside this source (`§4`): the descriptor model enforces it,
    # and the target must be that relation's primary key.
    for _child, _attr, parent, parent_attr in edges:
        assert parent_attr in descriptor.relation(parent).primary_key


@pytest.mark.parametrize("source_id", sorted(CONTEXT_RELATIONS))
def test_the_extension_relations_hang_off_the_part_a_tables(source_id: str) -> None:
    descriptor = DESCRIPTORS[source_id]
    extension = CONTEXT_RELATIONS[source_id]
    assert extension <= descriptor.relation_names
    core = descriptor.relation_names - extension
    for relation in descriptor.relations:
        for attribute in relation.attributes:
            target = attribute.references
            if target is None:
                continue
            if relation.name in extension:
                assert target.relation in core | extension
            else:
                assert target.relation in core, (
                    f"{source_id}.{relation.name} must not reference an extension relation"
                )


@pytest.mark.parametrize("source_id", sorted(CONTEXT_RELATIONS))
def test_the_part_a_view_of_a_descriptor_hides_the_extension(source_id: str) -> None:
    core = core_view(DESCRIPTORS[source_id])
    assert not (core.relation_names & CONTEXT_RELATIONS[source_id])
    assert core.shared_key == DESCRIPTORS[source_id].shared_key
    # The matcher's input is exactly the Part A relations: 3 + 3 + 4 + 2 + 2 of them.
    assert sum(len(core_view(d).relations) for d in DESCRIPTORS.values()) == 14


def test_the_matcher_input_is_unchanged_by_part_c() -> None:
    from match.offline import FIVE_DESCRIPTORS

    assert sorted(r.name for d in FIVE_DESCRIPTORS for r in d.relations) == sorted(
        [
            "cameras", "plate_reads", "observed_vehicle",
            "insurer", "policy", "claim",
            "owner", "registration", "fitness", "hypothecation",
            "theft_report", "scrappage",
            "enforcement_case", "challan",
        ]
    )


def test_record_matching_snapshots_exclude_the_extension() -> None:
    assert set(anpr.RECORD_RELATIONS) == {"cameras", "plate_reads", "observed_vehicle"}
    assert set(insurance.RECORD_RELATIONS) == {"insurer", "policy", "claim"}
    assert set(rto.RECORD_RELATIONS) == {"owner", "registration", "fitness", "hypothecation"}
    assert set(theft.RECORD_RELATIONS) == {"theft_report", "scrappage"}
    assert set(morth.RECORD_RELATIONS) == {"enforcement_case", "challan"}


# ── the generated rows honour the foreign keys ───────────────────────────────────────────


def _keys(rows: list[dict[str, object]] | list[dict[str, str]], key: str) -> set[str]:
    return {str(row[key]) for row in rows}


def test_every_extension_row_points_at_a_real_parent(corpus: Corpus) -> None:
    ctx = corpus.context
    reads = {int(str(r["read_id"])) for r in corpus.plate_reads}
    assert {int(str(v["read_id"])) for v in ctx.speed_violation} <= reads
    assert _keys(ctx.violation_notice, "violation_id") <= _keys(ctx.speed_violation, "violation_id")

    assert _keys(ctx.surveyor, "insurer_code") <= _keys(corpus.insurers, "insurer_code")
    assert _keys(ctx.claim_assessment, "claim_id") <= _keys(corpus.claims, "claim_id")
    assert _keys(ctx.claim_assessment, "surveyor_id") <= _keys(ctx.surveyor, "surveyor_id")

    owners = {int(str(o["owner_id"])) for o in corpus.owners}
    assert _keys(ctx.ownership_transfer, "registration_mark") <= _keys(
        corpus.registrations, "registration_mark"
    )
    assert {int(str(t["from_owner_id"])) for t in ctx.ownership_transfer} <= owners
    assert {int(str(t["to_owner_id"])) for t in ctx.ownership_transfer} <= owners
    assert all(t["from_owner_id"] != t["to_owner_id"] for t in ctx.ownership_transfer)

    assert _keys(ctx.theft_investigation, "fir_no") <= _keys(corpus.theft_reports, "fir_no")
    assert _keys(ctx.recovery_event, "fir_no") <= _keys(corpus.theft_reports, "fir_no")
    assert _keys(ctx.scrap_inspection, "cert_no") <= _keys(corpus.scrappage, "cert_no")

    assert _keys(ctx.case_action, "case_ref") <= _keys(corpus.enforcement_cases, "case_ref")
    assert _keys(ctx.case_action, "officer_id") <= _keys(ctx.officer, "officer_id")
    assert _keys(ctx.challan_payment, "challan_no") <= _keys(corpus.challans, "challan_no")


def test_every_extension_key_is_unique(corpus: Corpus) -> None:
    ctx = corpus.context
    for rows, key in (
        (ctx.speed_violation, "violation_id"),
        (ctx.violation_notice, "notice_id"),
        (ctx.surveyor, "surveyor_id"),
        (ctx.claim_assessment, "assessment_id"),
        (ctx.ownership_transfer, "transfer_id"),
        (ctx.theft_investigation, "investigation_id"),
        (ctx.recovery_event, "recovery_id"),
        (ctx.scrap_inspection, "inspection_id"),
        (ctx.officer, "officer_id"),
        (ctx.case_action, "action_id"),
        (ctx.challan_payment, "receipt_no"),
    ):
        counts = Counter(str(row[key]) for row in rows)
        assert max(counts.values()) == 1, (key, counts.most_common(1))


def test_a_recovery_exists_only_for_a_recovered_report(corpus: Corpus) -> None:
    status = {r["fir_no"]: r["recovery_status"] for r in corpus.theft_reports}
    for recovery in corpus.context.recovery_event:
        assert status[recovery["fir_no"]] == "RECOVERED"
    recovered = {fir for fir, value in status.items() if value == "RECOVERED"}
    assert {r["fir_no"] for r in corpus.context.recovery_event} == recovered


def test_a_claim_is_assessed_by_a_surveyor_of_the_policys_insurer(corpus: Corpus) -> None:
    insurer_of_policy = {p["policy_no"]: p["insurer_code"] for p in corpus.policies}
    policy_of_claim = {c["claim_id"]: c["policy_no"] for c in corpus.claims}
    employer = {s["surveyor_id"]: s["insurer_code"] for s in corpus.context.surveyor}
    for assessment in corpus.context.claim_assessment:
        policy = policy_of_claim[assessment["claim_id"]]
        assert employer[assessment["surveyor_id"]] == insurer_of_policy[policy]


def test_the_named_fixtures_have_context_to_discover(corpus: Corpus) -> None:
    from sources.generator import FIXTURE_STOLEN_UNRECOVERED

    mark = f"{FIXTURE_STOLEN_UNRECOVERED[:2]}-{FIXTURE_STOLEN_UNRECOVERED[2:4]}-" \
           f"{FIXTURE_STOLEN_UNRECOVERED[4:6]}-{FIXTURE_STOLEN_UNRECOVERED[6:]}"
    assert any(t["registration_mark"] == mark for t in corpus.context.ownership_transfer)
    spaced = f"{FIXTURE_STOLEN_UNRECOVERED[:2]} {FIXTURE_STOLEN_UNRECOVERED[2:4]} " \
             f"{FIXTURE_STOLEN_UNRECOVERED[4:6]} {FIXTURE_STOLEN_UNRECOVERED[6:]}"
    read_ids = {r["read_id"] for r in corpus.plate_reads if r["plate_text"] == spaced}
    assert any(v["read_id"] in read_ids for v in corpus.context.speed_violation)


def test_part_c_leaves_every_part_a_value_unchanged(corpus: Corpus, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The extension is drawn from independent streams, so no Part A row can depend on it."""
    import sources.generator.build as build
    from sources.generator.context import ContextCorpus

    monkeypatch.setattr(build, "build_context_corpus", lambda _corpus: ContextCorpus())
    monkeypatch.setattr(build, "build_documents", lambda _corpus: [])
    bare = generate_corpus()
    for name in (
        "cameras", "plate_reads", "observed_vehicle", "insurers", "policies", "claims",
        "owners", "registrations", "fitness", "hypothecation", "theft_reports",
        "scrappage", "enforcement_cases", "challans",
    ):
        assert getattr(bare, name) == getattr(corpus, name), name


def test_the_corpus_is_reproducible_byte_for_byte() -> None:
    first, second = generate_corpus(), generate_corpus()
    assert first.context.counts() == second.context.counts()
    assert first.documents == second.documents
    assert first.context.speed_violation == second.context.speed_violation
