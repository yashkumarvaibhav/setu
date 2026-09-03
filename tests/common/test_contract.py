"""The source contract (`§4.7`), and above all the tri-state that `§14.2` rests on.

The verify command for SETU-0002 names this file, so what is asserted here is what the
contract is taken to promise. Tests are grouped by the thing they defend, not by module.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from importlib import import_module

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from common.descriptor import (
    AttributeDescriptor,
    AttributeReference,
    RelationDescriptor,
    SharedKeyDescriptor,
    SourceDescriptor,
)
from common.health import HealthResponse, RelationRowCount, ServiceStatus
from common.model import ContractModel
from common.profile import (
    MAX_SAMPLE_VALUES,
    AlphabetComposition,
    AttributeProfile,
    SourceProfile,
)
from common.query import (
    MAX_IN_VALUES,
    CandidateRequest,
    CandidateResponse,
    EqualityPredicate,
    MembershipPredicate,
    PredicateOp,
    QueryRequest,
    QueryResponse,
    RangePredicate,
)
from common.result import (
    Answered,
    AnsweredEmpty,
    FailureReason,
    NoResponse,
    Outcome,
    SourceResult,
)
from common.vocabulary import (
    DATE_FORMAT_PATTERN,
    AttributeType,
    DateFormat,
    PlateFormat,
    StorageEngine,
    WireFormat,
)
from conftest import ALL_FIVE, MORTH, RTO

NOW = datetime(2026, 9, 3, 12, 0, tzinfo=UTC)

Rows = tuple[dict[str, str], ...]
RESULT: TypeAdapter[SourceResult[Rows]] = TypeAdapter(SourceResult[Rows])


def answered(rows: Rows) -> Answered[Rows]:
    return Answered[Rows](source_id="rto", retrieved_at=NOW, latency_ms=11.5, payload=rows)


def answered_empty() -> AnsweredEmpty:
    return AnsweredEmpty(source_id="insurance", retrieved_at=NOW, latency_ms=9.0)


def no_response(reason: FailureReason = FailureReason.TIMEOUT) -> NoResponse:
    return NoResponse(
        source_id="insurance",
        retrieved_at=NOW,
        latency_ms=2000.0,
        reason=reason,
        detail="per-source budget of 2000ms expired",
    )


# ── The tri-state ───────────────────────────────────────────────────────────────────────
# §14.2, D-007. "The source answered nothing" and "the source did not answer" are different
# facts about the world, and the design's central claim is that Setu never confuses them.


class TestTriState:
    def test_answered_empty_is_not_no_response(self) -> None:
        assert answered_empty() != no_response()

    def test_neither_is_none(self) -> None:
        """`Optional[list[Row]]` is the representation this type exists to replace: it makes
        the two cases indistinguishable once they are `None` and `[]`."""
        assert answered_empty() is not None
        assert no_response() is not None

    @pytest.mark.parametrize(
        "result",
        [answered(()), answered(({"a": "1"},)), answered_empty(), no_response()],
        ids=["answered-no-rows", "answered-rows", "answered-empty", "no-response"],
    )
    def test_truthiness_is_refused_rather_than_answered_wrongly(
        self, result: SourceResult[Rows]
    ) -> None:
        """`if not result` is the exact line that turns a timeout into a fine.

        Any truth value at all would let it run: `True` silently treats a dead source as
        one that answered, `False` silently treats it as one that answered nothing. So the
        type refuses, loudly, at the line that made the mistake.
        """
        with pytest.raises(TypeError, match="no truth value"):
            bool(result)

        with pytest.raises(TypeError, match=re.escape("§14.2")):
            if not result:
                pass

    def test_only_answered_carries_a_payload(self) -> None:
        """There is no empty container on the other two to be mistaken for "found nothing"."""
        assert not hasattr(answered_empty(), "payload")
        assert not hasattr(no_response(), "payload")

    def test_a_source_that_did_not_answer_always_says_why(self) -> None:
        """`§16.1`, `§16.2`: the GUI names the missing source *and* what happened to it."""
        with pytest.raises(ValidationError):
            NoResponse(source_id="theft", retrieved_at=NOW, latency_ms=1.0)  # type: ignore[call-arg]

    def test_unsupported_is_a_non_answer_not_an_empty_answer(self) -> None:
        """`D-012`: a source with no identity column cannot serve `/candidates`. It has not
        told us there are no candidates — it has told us it cannot be asked."""
        unsupported = no_response(FailureReason.NOT_SUPPORTED)
        assert isinstance(unsupported, NoResponse)
        assert unsupported.outcome is Outcome.NO_RESPONSE

    def test_the_union_is_exhaustive_and_matchable(self) -> None:
        seen: list[str] = []
        for result in (answered(({"a": "1"},)), answered_empty(), no_response()):
            match result:
                case Answered(payload=rows):
                    seen.append(f"answered:{len(rows)}")
                case AnsweredEmpty():
                    seen.append("empty")
                case NoResponse(reason=reason):
                    seen.append(f"silent:{reason.value}")
        assert seen == ["answered:1", "empty", "silent:TIMEOUT"]

    @pytest.mark.parametrize(
        "result",
        [answered(({"registration_mark": "X"},)), answered_empty(), no_response()],
        ids=["answered", "answered-empty", "no-response"],
    )
    def test_round_trips_through_json_as_its_own_case(self, result: SourceResult[Rows]) -> None:
        """The distinction has to survive the wire, or it only holds inside one process."""
        restored = RESULT.validate_json(RESULT.dump_json(result))
        assert restored == result
        assert type(restored) is type(result)

    def test_json_keeps_the_two_absences_apart(self) -> None:
        empty = RESULT.dump_json(answered_empty())
        silent = RESULT.dump_json(no_response())
        assert empty != silent
        assert b"ANSWERED_EMPTY" in empty
        assert b"NO_RESPONSE" in silent

    def test_results_are_frozen(self) -> None:
        """Later pipeline stages read these; one that rewrote a result in place would make
        `§15`'s provenance describe something the source never said."""
        with pytest.raises(ValidationError):
            answered_empty().source_id = "somewhere-else"


# ── The descriptor ──────────────────────────────────────────────────────────────────────
# §4.7. The matcher never reads a CREATE TABLE and the planner never reads a config file:
# both work from what the source says about itself here.


class TestDescriptorExpressesTheFiveSources:
    def test_every_source_declares_its_own_name_for_the_shared_key(
        self, five_sources: tuple[SourceDescriptor, ...]
    ) -> None:
        """`H1`, `§4.6` — one shared column, five names for it."""
        named = {s.source_id: s.shared_key.attribute for s in five_sources}
        assert named == {
            "anpr": "plate_text",
            "insurance": "vehicle_regn",
            "rto": "registration_mark",
            "theft": "veh_reg_num",
            "morth": "vehicle_id",
        }

    def test_every_source_declares_its_own_spelling_of_the_value(
        self, five_sources: tuple[SourceDescriptor, ...]
    ) -> None:
        """`H2`. `§10.2` inverts a canonical predicate into the source's own literal, so the
        spelling has to be declared rather than discovered — otherwise the mediator would
        fetch whole relations and filter locally, which is federation given up on."""
        spelled = {s.source_id: s.shared_key.plate_format for s in five_sources}
        assert spelled == {
            "anpr": PlateFormat.SPACED_UPPER,
            "insurance": PlateFormat.COMPACT_UPPER,
            "rto": PlateFormat.HYPHENATED_UPPER,
            "theft": PlateFormat.COMPACT_LOWER,
            "morth": PlateFormat.COMPACT_UPPER,
        }

    def test_four_technologies_across_five_isolated_stores(
        self, five_sources: tuple[SourceDescriptor, ...]
    ) -> None:
        """`D-016`. The claim is isolation, not variety; five engines would be padding."""
        assert len(five_sources) == 5
        assert len({s.engine for s in five_sources}) == 4

    def test_three_wire_formats(self, five_sources: tuple[SourceDescriptor, ...]) -> None:
        """`D-003`. Five identical JSON calls would demonstrate nothing about rubric item 7."""
        assert {s.wire_format for s in five_sources} == {
            WireFormat.JSON,
            WireFormat.XML,
            WireFormat.CSV,
        }

    def test_morth_documents_flatten_into_relations_that_remember_their_origin(self) -> None:
        """`H8`. One bounded query surface has to cover a document store too, and a
        projection whose origin is forgotten cannot be checked against the source."""
        case = MORTH.relation("enforcement_case")
        assert case.document_path == "enforcement_case"
        by_name = {a.name: a for a in case.attributes}
        assert by_name["reported_by_first_name"].document_path == "reported_by.first_name"
        assert by_name["reported_by_last_name"].document_path == "reported_by.last_name"

    def test_the_granularity_conflict_is_visible_in_the_descriptors(self) -> None:
        """`H4`. One `owner_full_name` in `rto` against two name columns in `morth`. `§9`
        cannot write a derived mapping for a conflict the descriptors do not show it."""
        rto_names = RTO.relation("owner").attribute_names
        morth_names = MORTH.relation("enforcement_case").attribute_names
        assert "owner_full_name" in rto_names
        assert {"reported_by_first_name", "reported_by_last_name"} <= morth_names

    def test_only_the_identity_anchor_serves_candidates(
        self, five_sources: tuple[SourceDescriptor, ...]
    ) -> None:
        """`D-012`, `§12.1`. Stage 1 resolves a damaged plate against `rto` alone; `§10.3`
        prunes the rest before dispatch so they are never asked and never blamed."""
        assert [s.source_id for s in five_sources if s.serves_candidates] == ["rto"]

    def test_the_four_date_spellings_are_all_declared_somewhere(
        self, five_sources: tuple[SourceDescriptor, ...]
    ) -> None:
        """`H3`. Four formats exist across the sources, and `§11.2` reads each from here."""
        declared = {
            a.date_format
            for s in five_sources
            for r in s.relations
            for a in r.attributes
            if a.date_format is not None
        }
        assert declared == {
            DateFormat.ISO_DATE,
            DateFormat.ISO_TIMESTAMP_UTC,
            DateFormat.DMY_DASH,
            DateFormat.YMD_SLASH,
            DateFormat.DMY_SLASH,
        }

    @pytest.mark.parametrize("source", ALL_FIVE, ids=lambda s: s.source_id)
    def test_each_descriptor_round_trips_through_json(self, source: SourceDescriptor) -> None:
        """`/descriptor` crosses a wire in three formats; what survives is the contract."""
        restored = SourceDescriptor.model_validate_json(source.model_dump_json())
        assert restored == source


class TestDescriptorRefusesWhatWouldBeWrong:
    def test_a_cross_source_foreign_key_cannot_be_declared(self) -> None:
        """`§4`, `§6.3`. The five sources are isolated; an agent "simplifying" that away has
        deleted the assignment. Relating sources is `§8`'s job — matched, reviewed, and
        recorded as a correspondence, never asserted as a key."""
        with pytest.raises(ValidationError, match="sources are isolated"):
            SourceDescriptor(
                source_id="anpr",
                authority="State Traffic Police",
                engine=StorageEngine.SQLITE,
                wire_format=WireFormat.JSON,
                schema_version="1.0.0",
                shared_key=SharedKeyDescriptor(
                    attribute="plate_text",
                    plate_format=PlateFormat.SPACED_UPPER,
                    relations=("plate_reads",),
                ),
                relations=(
                    RelationDescriptor(
                        name="plate_reads",
                        primary_key=("read_id",),
                        attributes=(
                            AttributeDescriptor(
                                name="read_id",
                                declared_type=AttributeType.INTEGER,
                                nullable=False,
                                is_key=True,
                            ),
                            AttributeDescriptor(
                                name="plate_text",
                                declared_type=AttributeType.STRING,
                                nullable=False,
                                is_foreign_key=True,
                                references=AttributeReference(
                                    relation="registration",  # rto's, not ours
                                    attribute="registration_mark",
                                ),
                            ),
                        ),
                    ),
                ),
            )

    def test_a_source_cannot_claim_a_shared_key_it_does_not_have(self) -> None:
        """The planner would push a predicate into a column that is not there, the source
        would answer nothing, and `§14.2`'s confusion would arrive by a side door."""
        with pytest.raises(ValidationError, match="does not declare the shared key"):
            SourceDescriptor(
                source_id="theft",
                authority="NCRB",
                engine=StorageEngine.SQLITE,
                wire_format=WireFormat.CSV,
                schema_version="1.0.0",
                shared_key=SharedKeyDescriptor(
                    attribute="veh_reg_num",
                    plate_format=PlateFormat.COMPACT_LOWER,
                    relations=("theft_report",),
                ),
                relations=(
                    RelationDescriptor(
                        name="theft_report",
                        primary_key=("fir_no",),
                        attributes=(
                            AttributeDescriptor(
                                name="fir_no",
                                declared_type=AttributeType.STRING,
                                nullable=False,
                                is_key=True,
                            ),
                        ),
                    ),
                ),
            )

    def test_a_date_column_must_say_which_spelling_it_uses(self) -> None:
        """`§11.2`. `03-09-2026` and `09-03-2026` are both valid and mean different days; a
        guess here is a wrong enforcement date on someone's record."""
        with pytest.raises(ValidationError, match="must declare its format"):
            AttributeDescriptor(
                name="registered_on", declared_type=AttributeType.DATE, nullable=False
            )

    def test_a_number_cannot_carry_a_date_format(self) -> None:
        with pytest.raises(ValidationError, match="cannot carry a date format"):
            AttributeDescriptor(
                name="premium_inr",
                declared_type=AttributeType.DECIMAL,
                nullable=True,
                date_format=DateFormat.ISO_DATE,
            )

    def test_a_foreign_key_without_a_target_is_not_evidence(self) -> None:
        """`C§4.4` counts keys and foreign keys as matching evidence. A flag with no target
        is a claim the matcher cannot use and cannot check."""
        with pytest.raises(ValidationError, match="without a target"):
            AttributeDescriptor(
                name="camera_id",
                declared_type=AttributeType.STRING,
                nullable=False,
                is_foreign_key=True,
            )

    def test_the_two_statements_of_the_primary_key_must_agree(self) -> None:
        with pytest.raises(ValidationError, match="the primary key is"):
            RelationDescriptor(
                name="cameras",
                primary_key=("camera_id",),
                attributes=(
                    AttributeDescriptor(
                        name="camera_id", declared_type=AttributeType.STRING, nullable=False
                    ),
                ),
            )

    def test_a_key_attribute_cannot_be_nullable(self) -> None:
        with pytest.raises(ValidationError, match="cannot be nullable"):
            RelationDescriptor(
                name="cameras",
                primary_key=("camera_id",),
                attributes=(
                    AttributeDescriptor(
                        name="camera_id",
                        declared_type=AttributeType.STRING,
                        nullable=True,
                        is_key=True,
                    ),
                ),
            )

    def test_a_flat_table_cannot_pretend_its_columns_came_from_a_document(self) -> None:
        with pytest.raises(ValidationError, match="claim a document origin"):
            RelationDescriptor(
                name="cameras",
                primary_key=("camera_id",),
                attributes=(
                    AttributeDescriptor(
                        name="camera_id",
                        declared_type=AttributeType.STRING,
                        nullable=False,
                        is_key=True,
                        document_path="camera.id",
                    ),
                ),
            )


class TestVocabulariesAreComplete:
    def test_every_date_format_knows_how_it_is_parsed(self) -> None:
        """A sixth format must not be addable without telling `§11.2` what it parses with."""
        assert set(DATE_FORMAT_PATTERN) == set(DateFormat)

    def test_every_declared_date_format_actually_parses_its_own_shape(self) -> None:
        """A pattern that does not match the format it claims would be a wrong date
        everywhere it was used, and nothing else in the system would notice."""
        samples = {
            DateFormat.ISO_DATE: "2026-09-03",
            DateFormat.ISO_TIMESTAMP_UTC: "2026-09-03T14:32:05Z",
            DateFormat.DMY_DASH: "03-09-2026",
            DateFormat.YMD_SLASH: "2026/09/03",
            DateFormat.DMY_SLASH: "03/09/2026",
        }
        for fmt, sample in samples.items():
            parsed = datetime.strptime(sample, DATE_FORMAT_PATTERN[fmt])
            assert (parsed.year, parsed.month, parsed.day) == (2026, 9, 3)


# ── The profile ─────────────────────────────────────────────────────────────────────────
# §4.7's instance evidence, bounded by construction: the matcher never pulls bulk data.


def a_profile(**overrides: object) -> AttributeProfile:
    fields: dict[str, object] = {
        "relation": "registration",
        "attribute": "registration_mark",
        "row_count": 500,
        "null_count": 0,
        "distinct_count": 500,
        "min_value": "AA-00-AA-0000",
        "max_value": "ZZ-99-ZZ-9999",
        "length_histogram": {13: 500},
        "alphabet": AlphabetComposition(
            digits=0.4, letters_upper=0.37, letters_lower=0.0, whitespace=0.0, other=0.23
        ),
        "sample_values": (),
    }
    fields.update(overrides)
    return AttributeProfile.model_validate(fields)


class TestProfile:
    def test_the_value_sample_is_capped_by_the_contract(self) -> None:
        """`§4.7`: the matcher never pulls bulk data. Enforced here so that no wrapper can
        decide locally that a slightly larger sample would be more accurate."""
        with pytest.raises(ValidationError):
            a_profile(sample_values=tuple(str(i) for i in range(MAX_SAMPLE_VALUES + 1)))

    def test_a_sample_at_the_cap_is_allowed(self) -> None:
        profiled = a_profile(sample_values=tuple(str(i) for i in range(MAX_SAMPLE_VALUES)))
        assert len(profiled.sample_values) == MAX_SAMPLE_VALUES

    def test_null_rate_is_derived_from_exact_counts(self) -> None:
        """`§4.7` asks for a rate; the wire carries counts because 1-in-3 and 100-in-300 are
        different evidence to `Isim` and both round to 0.33."""
        counted = a_profile(
            row_count=300, null_count=100, distinct_count=200, length_histogram={13: 200}
        )
        assert counted.null_rate == 1 / 3

    def test_an_empty_relation_reports_no_nulls_rather_than_dividing_by_zero(self) -> None:
        empty = a_profile(row_count=0, null_count=0, distinct_count=0, length_histogram={})
        assert empty.null_rate == 0.0

    def test_more_nulls_than_rows_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="nulls in"):
            a_profile(row_count=10, null_count=11, distinct_count=0, length_histogram={})

    def test_more_distinct_values_than_non_null_ones_is_rejected(self) -> None:
        """A cardinality above the non-null count is the signal `C§4.4` reads as a candidate
        key, so an impossible one would invent a key that is not there."""
        with pytest.raises(ValidationError, match="distinct values"):
            a_profile(row_count=10, null_count=5, distinct_count=6, length_histogram={5: 5})

    def test_a_histogram_must_cover_every_non_null_value(self) -> None:
        """A partial histogram is a distribution of something other than the column, and
        `Isim` would compare it as though it were the whole (`C§4.5`)."""
        with pytest.raises(ValidationError, match="length histogram covers"):
            a_profile(row_count=500, null_count=0, distinct_count=500, length_histogram={13: 499})

    def test_alphabet_fractions_must_be_a_distribution(self) -> None:
        with pytest.raises(ValidationError, match=r"not 1\.0"):
            AlphabetComposition(
                digits=0.9, letters_upper=0.9, letters_lower=0.0, whitespace=0.0, other=0.0
            )

    def test_an_unprofilable_column_may_report_all_zeros(self) -> None:
        nothing = AlphabetComposition(
            digits=0.0, letters_upper=0.0, letters_lower=0.0, whitespace=0.0, other=0.0
        )
        assert nothing.digits == 0.0

    def test_a_source_profile_round_trips(self) -> None:
        profile = SourceProfile(
            source_id="rto",
            schema_version="1.0.0",
            generated_at=NOW,
            attributes=(a_profile(),),
        )
        assert SourceProfile.model_validate_json(profile.model_dump_json()) == profile

    def test_an_attribute_cannot_be_profiled_twice(self) -> None:
        with pytest.raises(ValidationError, match="profiled more than once"):
            SourceProfile(
                source_id="rto",
                schema_version="1.0.0",
                generated_at=NOW,
                attributes=(a_profile(), a_profile()),
            )


# ── The bounded query surface ───────────────────────────────────────────────────────────
# §10.4. Wrappers accept predicates, not SQL. The mediator holds no dialect knowledge, which
# is what lets §4.7 claim engine independence and D-009 keep it credential-free.


class TestQuerySurface:
    def test_there_is_no_field_for_sql(self) -> None:
        """The acceptance criterion, tested two ways: no field exists, and `extra="forbid"`
        means one cannot be smuggled in as an unknown key either."""
        assert "sql" not in QueryRequest.model_fields
        assert not any("sql" in name.lower() for name in QueryRequest.model_fields)
        with pytest.raises(ValidationError):
            QueryRequest.model_validate(
                {"relation": "policy", "sql": "SELECT * FROM policy; DROP TABLE policy"}
            )

    def test_the_vocabulary_is_exactly_equality_membership_and_range(self) -> None:
        """`D-012` had to add a whole operation rather than a `LIKE`, because a prefix
        predicate here would let any query scan any source."""
        assert {op.value for op in PredicateOp} == {"EQ", "IN", "RANGE"}

    def test_a_predicate_round_trips_as_its_own_kind(self) -> None:
        request = QueryRequest(
            relation="policy",
            predicates=(
                EqualityPredicate(attribute="vehicle_regn", value="AA00AA0000"),
                RangePredicate(attribute="end_dt", lower="01-01-2026", upper="31-12-2026"),
                MembershipPredicate(attribute="pol_status", values=("A", "X")),
            ),
        )
        restored = QueryRequest.model_validate_json(request.model_dump_json())
        assert restored == request
        assert [type(p) for p in restored.predicates] == [
            EqualityPredicate,
            RangePredicate,
            MembershipPredicate,
        ]

    def test_a_membership_predicate_is_bounded(self) -> None:
        with pytest.raises(ValidationError):
            MembershipPredicate(
                attribute="vehicle_regn",
                values=tuple(str(i) for i in range(MAX_IN_VALUES + 1)),
            )

    def test_a_range_with_no_bounds_is_not_a_restriction(self) -> None:
        with pytest.raises(ValidationError, match="unbounded range"):
            RangePredicate(attribute="end_dt")

    def test_null_is_not_a_predicate_literal(self) -> None:
        """`= NULL` is not a restriction. A wrapper translating one would return nothing,
        and nothing looks exactly like a source that holds nothing (`§14.2`)."""
        with pytest.raises(ValidationError):
            EqualityPredicate(attribute="vehicle_regn", value=None)  # type: ignore[arg-type]

    def test_two_restrictions_on_one_attribute_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="same attribute"):
            QueryRequest(
                relation="policy",
                predicates=(
                    EqualityPredicate(attribute="vehicle_regn", value="AA00AA0000"),
                    EqualityPredicate(attribute="vehicle_regn", value="BB11BB1111"),
                ),
            )

    def test_a_query_with_no_predicates_is_allowed(self) -> None:
        """`GET /profile` is not the only way to see a small relation; `insurer` and
        `cameras` are lookup tables the planner legitimately reads whole."""
        assert QueryRequest(relation="insurer").predicates == ()


class TestQueryResponseReportsCompletenessHonestly:
    def test_a_full_result_is_not_marked_truncated(self) -> None:
        response = QueryResponse(
            relation="policy", rows=({"policy_no": "P1"},), matched_row_count=1
        )
        assert response.truncated is False

    def test_holding_back_rows_without_saying_so_is_rejected(self) -> None:
        """`C§1.3`, `§16.2`: a partial answer that says it is partial is usable; one that
        presents itself as complete is worse than no answer at all."""
        with pytest.raises(ValidationError, match="without marking the result truncated"):
            QueryResponse(relation="policy", rows=({"policy_no": "P1"},), matched_row_count=9)

    def test_claiming_truncation_while_returning_everything_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="returned every matched row"):
            QueryResponse(
                relation="policy",
                rows=({"policy_no": "P1"},),
                matched_row_count=1,
                truncated=True,
            )

    def test_returning_more_rows_than_matched_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="claims"):
            QueryResponse(
                relation="policy",
                rows=({"policy_no": "P1"}, {"policy_no": "P2"}),
                matched_row_count=1,
            )

    def test_an_empty_answer_is_a_response_not_an_absence(self) -> None:
        """This is the payload of an ANSWERED_EMPTY's sibling: the source answered, and
        holds nothing. A source that did not answer produces no QueryResponse at all."""
        response = QueryResponse(relation="policy", rows=(), matched_row_count=0)
        assert response.rows == ()


class TestCandidatesAreBounded:
    def test_the_caller_cannot_ask_for_a_size(self) -> None:
        """`D-012`: `k` is capped by the wrapper, never by the caller. A caller-supplied
        `k` would make the bound a request rather than a guarantee."""
        assert set(CandidateRequest.model_fields) == {"plate_length", "state_code"}

    def test_the_request_carries_only_what_a_damaged_read_can_show(self) -> None:
        request = CandidateRequest(plate_length=10, state_code="DL")
        assert CandidateRequest.model_validate_json(request.model_dump_json()) == request

    def test_a_malformed_state_code_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            CandidateRequest(plate_length=10, state_code="dl")

    def test_the_response_carries_identity_values_and_nothing_else(self) -> None:
        """Not rows. A blocking operation returning records would be a way to read a source
        around `/query`, and `§12.1` ranks on the identity string itself."""
        response = CandidateResponse(candidates=("AA-00-AA-0000",), k_cap=25)
        assert set(CandidateResponse.model_fields) == {"candidates", "k_cap", "truncated"}
        assert response.candidates == ("AA-00-AA-0000",)

    def test_exceeding_the_wrappers_own_cap_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="against a cap"):
            CandidateResponse(candidates=("A", "B", "C"), k_cap=2)

    def test_duplicate_candidates_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="duplicate candidate"):
            CandidateResponse(candidates=("A", "A"), k_cap=5)

    def test_a_truncated_candidate_set_says_so(self) -> None:
        """`§12.1` reads truncation as `AMBIGUOUS` rather than choosing from a partial set:
        the best match may be one of the candidates that did not fit."""
        response = CandidateResponse(candidates=("A", "B"), k_cap=2, truncated=True)
        assert response.truncated is True


# ── Health ──────────────────────────────────────────────────────────────────────────────


class TestHealth:
    def test_health_names_the_store_the_wrapper_is_bound_to(self) -> None:
        """A wrapper pointed at the wrong database answers, answers plausibly, and is
        believed. `bin/check` compares this against what the source is supposed to own."""
        health = HealthResponse(
            source_id="rto",
            status=ServiceStatus.HEALTHY,
            engine=StorageEngine.POSTGRESQL,
            database="setu_rto",
            schema_version="1.0.0",
            row_counts=(RelationRowCount(relation="registration", row_count=500),),
            server_time=NOW,
        )
        assert HealthResponse.model_validate_json(health.model_dump_json()) == health
        assert health.engine is StorageEngine.POSTGRESQL

    def test_a_wrapper_can_be_up_without_being_well(self) -> None:
        """"Up" and "answering correctly" are different. A wrapper that can serve its
        descriptor but cannot reach its store should say which, not fail every query as
        though the mediator had asked something wrong."""
        degraded = HealthResponse(
            source_id="theft",
            status=ServiceStatus.DEGRADED,
            engine=StorageEngine.SQLITE,
            database="var/theft.sqlite3",
            schema_version="1.0.0",
            server_time=NOW,
            detail="database file is locked",
        )
        assert degraded.status is ServiceStatus.DEGRADED
        assert degraded.detail


# ── The contract as a whole ─────────────────────────────────────────────────────────────


class TestEveryContractModelSharesTheSameGuarantees:
    """Frozen and closed, package-wide.

    A model added later that quietly subclassed `BaseModel` instead would accept unknown
    fields and permit mutation, and both of those are guarantees other components rely on:
    `§10.4` needs a request that cannot carry a smuggled `sql` key, and `§15` needs a
    response no later stage rewrote.
    """

    @staticmethod
    def _contract_models() -> list[type[BaseModel]]:
        found: list[type[BaseModel]] = []
        for module_name in ("descriptor", "health", "model", "profile", "query", "result"):
            module = import_module(f"common.{module_name}")
            for value in vars(module).values():
                if (
                    isinstance(value, type)
                    and issubclass(value, BaseModel)
                    and value.__module__ == module.__name__
                    and value is not ContractModel
                ):
                    found.append(value)
        return found

    def test_the_sweep_finds_the_models(self) -> None:
        """A test that silently found nothing would pass for the wrong reason."""
        names = {m.__name__ for m in self._contract_models()}
        assert {"SourceDescriptor", "QueryRequest", "AttributeProfile", "NoResponse"} <= names

    def test_all_of_them_forbid_unknown_fields_and_refuse_mutation(self) -> None:
        for model in self._contract_models():
            assert issubclass(model, ContractModel), f"{model.__name__} is not a ContractModel"
            assert model.model_config.get("extra") == "forbid", model.__name__
            assert model.model_config.get("frozen") is True, model.__name__
