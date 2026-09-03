"""The source contract (`§4.7`), and above all the tri-state that `§14.2` rests on.

The verify command for SETU-0002 names this file, so what is asserted here is what the
contract is taken to promise. Tests are grouped by the thing they defend, not by module.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter, ValidationError

from common.descriptor import (
    AttributeDescriptor,
    AttributeReference,
    RelationDescriptor,
    SharedKeyDescriptor,
    SourceDescriptor,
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
