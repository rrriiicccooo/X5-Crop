from __future__ import annotations
from tools.tests.photo_geometry_support import make_native_test_field

from dataclasses import replace
from contextlib import ExitStack
import unittest
from unittest.mock import patch

import numpy as np

from tools.tests.template_runtime_test_support import (
    prepared_template_lane as _prepared,
    runtime_measurement_set as _measurement_set,
)
from tools.tests.template_test_support import (
    placement_compose,
    placement_cross,
    placement_direction,
    placement_sequence,
    placement_template,
)
from x5crop.detection.gate_checks import GateGap, TypedAssessment, failure_fact
from x5crop.configuration.registry import get_detection_configuration
from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.detector import (
    _materialize_placement_proposal, reconstruct_photo_geometry,
)
from x5crop.detection.photo_geometry.measurement_model import (
    BroadMaterialTraceObservation,
    MaterialBackgroundSide,
)
from x5crop.detection.photo_geometry.broad_material_association import (
    BroadAssociationResult, BroadAssociationState, BroadAssociationWork,
)
from x5crop.detection.photo_geometry.template_acceptability_features import (
    PLACEMENT_FEATURE_DEFINITIONS,
    build_placement_acceptability_features,
)
from x5crop.detection.photo_geometry.template_output import (
    output_footprint_from_template_placement,
    template_direct_use_budget_assessment,
)
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.source_geometry import SourceGeometryReconciliation
from x5crop.detection.photo_geometry.model import (
    BoundaryRole,
    QueryPurpose,
)
from x5crop.detection.photo_geometry.output_model import (
    BoundaryProtectionFact,
    JointPlacementEnvelope,
    OutputBoundaryUse,
    OutputFootprint,
    ResolvedOutputSlots,
    SequenceProjectionConstraintBasis,
)
from x5crop.detection.photo_geometry.template_model import (
    PhaseLatticeAuthority,
    TemplateSpec,
)
from x5crop.detection.photo_geometry.template_enclosing_support_aperture import (
    not_applicable_enclosing_support_aperture_authority,
)
from x5crop.detection.photo_geometry.template_nominal_grid_authority import (
    assess_calibrated_nominal_grid_authority,
)
from x5crop.detection.photo_geometry.template_nominal_grid_model import (
    CalibratedNominalGridAuthority,
    NominalGridFailureKind,
)
from x5crop.detection.photo_geometry.template_runtime_model import (
    PhotoGeometryDetectionResult,
    PreparedTemplateLane,
    TemplateLaneReconstruction,
    TemplateMeasurementWorkReceipt,
    TemplatePlacementCompetition,
    TemplatePlacementProposal,
    TemplatePlacementWorkReceipt,
    TemplateProposalState,
    TemplateSourceProposal,
    TemplateSourceSelection,
    source_lane_proposal,
)
from x5crop.domain import Box, EvidenceState, WorkspaceExtent
def _unresolved_result() -> PhotoGeometryDetectionResult:
    prepared = _prepared()
    competition = TemplatePlacementCompetition(
        placements=(),
        selected_placement_id=None,
        runner_up_placement_id=None,
        state=EvidenceState.UNAVAILABLE,
        failure=failure_fact(GateGap.PHASE_ANCHOR_UNAVAILABLE),
    )
    proposal = TemplatePlacementProposal(
        lane_id="lane:0",
        state=TemplateProposalState.UNAVAILABLE,
        placement_id=None,
        output_footprints=(),
        direct_use_budget_assessments=(),
        acceptability_features=None,
        failure=failure_fact(GateGap.PHASE_ANCHOR_UNAVAILABLE),
    )
    reconstruction = TemplateLaneReconstruction(
        lane_id="lane:0",
        prepared=prepared,
        placement_competition=competition,
        placement_proposal=proposal,
        alternative_placement_proposals=(),
        selected_placement=None,
        output_footprints=(),
        calibrated_nominal_grid_authority=(
            assess_calibrated_nominal_grid_authority(
                None,
                placement_id=None,
                output_geometry_ids=(),
            )
        ),
        enclosing_support_aperture_authority=(
            not_applicable_enclosing_support_aperture_authority()
        ),
        direct_use_budget_assessments=(),
        holder_fill_assessment=None,
        content_veto_facts=(),
        work=TemplatePlacementWorkReceipt(0, 0, 0, 0, 0, 0, 0, 0),
    )
    selection = TemplateSourceSelection(
        lane_ids=("lane:0",),
        selected_placement_ids=(None,),
        shared_scan_geometry=None,
        state=EvidenceState.UNAVAILABLE,
        failure=failure_fact(GateGap.PLACEMENT_UNRESOLVED),
        runner_up_placement_ids=(None,),
    )
    return PhotoGeometryDetectionResult(
        resolved_output_slots=None,
        lane_reconstructions=(reconstruction,),
        source_placement_proposal=TemplateSourceProposal(
            lane_ids=("lane:0",),
            placement_ids=(None,),
            state=TemplateProposalState.UNAVAILABLE,
            failure=failure_fact(GateGap.PHASE_ANCHOR_UNAVAILABLE),
        ),
        source_placement_selection=selection,
        output_slot_identities=(),
        assessment_facts={
            "selected_placement": TypedAssessment(
                EvidenceState.UNAVAILABLE, GateGap.PLACEMENT_UNRESOLVED
            )
        },
    )


class TemplateRuntimeModelContractTest(unittest.TestCase):
    def test_registered_lane_rejects_measured_or_falsely_completed_exterior_plan(self) -> None:
        from x5crop.detection.photo_geometry.exterior_region_measurement import (
            ExteriorRegionAvailability, measure_exterior_region,
        )

        prepared = _prepared()
        region = prepared.exterior_region_measurement
        self.assertEqual(region.availability, ExteriorRegionAvailability.NOT_REQUESTED)
        self.assertIsNone(prepared.measurement_work.exterior_work)
        coverage = prepared.measurement_work.coverage_receipts
        self.assertEqual(prepared.measurement_work.measurement_query_count, len(coverage))
        self.assertEqual(prepared.measurement_work.completed_query_count, sum(item.complete for item in coverage))
        measured = measure_exterior_region(
            make_native_test_field(np.zeros((322, 2320), dtype=np.uint8), "horizontal"), region.query,
        )
        with self.assertRaisesRegex(ValueError, "unrequested exterior query"):
            replace(prepared, exterior_region_measurement=measured)
        forged_work = replace(
            prepared.measurement_work, exterior_work=region.work,
            measurement_query_count=len(coverage) + 1,
            completed_query_count=sum(item.complete for item in coverage) + 1,
        )
        with self.assertRaisesRegex(ValueError, "unrequested exterior query"):
            replace(prepared, measurement_work=forged_work)

    def test_complete_runner_forms_source_proposal_without_acquiring_eligibility(self) -> None:
        prepared = _prepared()
        template = placement_template(1)
        runner = placement_compose(
            template, placement_sequence(template),
            placement_cross(template, direction=placement_direction()), lane_id="lane:0",
        )
        failure = failure_fact(GateGap.PHASE_TEMPLATE_MISMATCH)
        competition = TemplatePlacementCompetition(
            (runner,), None, runner.placement_id, EvidenceState.UNAVAILABLE, failure,
        )
        content = ContentOccupancyObservationSet("lane:0", (), None, None, 0, 0, 0, None, None)
        owner = "x5crop.detection.photo_geometry.detector."
        with ExitStack() as stack:
            for name, value in (
                ("resolve_output_slots", ResolvedOutputSlots((1,))),
                ("prepare_template_lane", prepared),
                ("_source_reconciliation", SourceGeometryReconciliation(
                    ("lane:0",), (runner.source_scan_geometry,))),
                ("_placements", (None, runner, None, None)),
                ("select_lane_template_placement", competition),
            ):
                stack.enter_context(patch(owner + name, return_value=value))
            result = reconstruct_photo_geometry(
                make_native_test_field(np.zeros((322, 2320), dtype=np.uint8), "horizontal"),
                (prepared.lane,), (content,), layout="horizontal",
                configuration=get_detection_configuration("135"), resolved_slot_count=None,
            )
        lane = result.lane_reconstructions[0]
        self.assertEqual(result.source_placement_proposal.state, TemplateProposalState.GENERATED)
        self.assertEqual(result.source_placement_proposal.placement_ids, (runner.placement_id,))
        self.assertEqual(lane.placement_proposal.state, TemplateProposalState.UNAVAILABLE)
        self.assertIs(lane.source_proposal, lane.alternative_placement_proposals[0])
        self.assertEqual(lane.placement_competition, competition)
        self.assertEqual(result.source_placement_selection.failure, failure)
        self.assertIs(lane.prepared.phase_competition, prepared.phase_competition)
        self.assertIsNone(lane.selected_placement)
        self.assertEqual(result.output_footprints, ())
        self.assertEqual(lane.direct_use_budget_assessments, ())
        self.assertEqual(lane.work.proposal_projection_count, 1)
        self.assertEqual(lane.work.proposal_output_evaluation_count, 1)
        with self.assertRaisesRegex(ValueError, "source proposal disagrees"):
            replace(result, source_placement_proposal=replace(
                result.source_placement_proposal, placement_ids=("unknown:placement",),
            ))

    def test_source_proposal_keeps_primary_and_excludes_incomplete_or_conditional_runner(self) -> None:
        from tools.tests.template_runtime_test_support import retained_proposal_fixture

        primary = retained_proposal_fixture("primary")
        runner = retained_proposal_fixture("runner")
        missing = retained_proposal_fixture("primary", generated=False)
        unavailable_runner = retained_proposal_fixture("runner", generated=False)
        conditional = retained_proposal_fixture("conditional")
        self.assertIs(source_lane_proposal(primary, (runner,), runner_id="runner"), primary)
        self.assertIs(source_lane_proposal(missing, (runner,), runner_id="runner"), runner)
        self.assertIs(source_lane_proposal(missing, (unavailable_runner, conditional), runner_id="runner"), missing)
        self.assertIs(source_lane_proposal(missing, (conditional,), runner_id=None), missing)

    def test_failed_primary_projection_withholds_otherwise_selected_winner(self) -> None:
        prepared = _prepared()
        template = placement_template(1)
        placement = placement_compose(
            template, placement_sequence(template),
            placement_cross(template, direction=placement_direction()), lane_id="lane:0",
        )
        competition = TemplatePlacementCompetition(
            (placement,), placement.placement_id, None, EvidenceState.SUPPORTED, None,
        )
        content = ContentOccupancyObservationSet("lane:0", (), None, None, 0, 0, 0, None, None)
        owner = "x5crop.detection.photo_geometry.detector."
        # Isolate the materialization-to-selection join. Projection fails after
        # the fit owners have supplied an otherwise eligible canonical winner.
        with ExitStack() as stack:
            for name, value in (
                ("resolve_output_slots", ResolvedOutputSlots((1,))),
                ("prepare_template_lane", prepared),
                ("_source_reconciliation", SourceGeometryReconciliation(
                    ("lane:0",), (placement.source_scan_geometry,))),
                ("_placements", (placement, None, None, None)),
                ("select_lane_template_placement", competition),
            ):
                stack.enter_context(patch(owner + name, return_value=value))
            project = stack.enter_context(patch(
                owner + "project_format_placement", side_effect=ValueError("physical projection failure"),
            ))
            result = reconstruct_photo_geometry(
                make_native_test_field(np.zeros((322, 2320), dtype=np.uint8), "horizontal"),
                (prepared.lane,), (content,), layout="horizontal",
                configuration=get_detection_configuration("135"), resolved_slot_count=None,
            )
        project.assert_called_once_with(placement)
        lane = result.lane_reconstructions[0]
        self.assertIsNone(lane.selected_placement)
        self.assertEqual(result.output_footprints, ())
        self.assertEqual(lane.placement_competition.placements, (placement,))
        failure = lane.placement_proposal.failure
        self.assertEqual(failure.gap, GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE)
        self.assertEqual(failure.detail, "physical projection failure")
        self.assertEqual(result.source_placement_selection.failure, failure)
        self.assertEqual(lane.work.proposal_projection_count, 1)
        self.assertEqual(lane.work.proposal_output_evaluation_count, 0)

    def test_broad_association_bound_withholds_otherwise_selected_winner(self) -> None:
        from x5crop.domain import FiniteInterval, ObservationId

        prepared = _prepared()
        measured = prepared.measurement_sets[-1]
        query = measured.query
        raw = BroadMaterialTraceObservation(
            ObservationId("broad:bound"), query.query_id, 0, 0, query.trace_positions_px[0],
            5.0, FiniteInterval(4.5, 5.5), FiniteInterval(4.0, 6.0), (0.25, 0.5),
            (8.0, 8.0), 8.0, 6.0, 1.0, 10.0, 20.0, 1.0, 5.0, 1,
            MaterialBackgroundSide.LEFT, 1.0, 8.0, 1.0,
        )
        # Inject the producer's typed failure at the measurement-to-selection
        # boundary. Enumeration tests independently exercise a real bound.
        association = BroadAssociationResult(
            BroadAssociationState.BOUND_EXCEEDED, (raw.transition_id,), query.trace_positions_px,
            float(query.trace_positions_px[0]), (), BroadAssociationWork(), "charged_work_bound",
        )
        measured = replace(measured, broad_material_transitions=(raw,), broad_material_association=association)
        prepared = replace(prepared, measurement_sets=(*prepared.measurement_sets[:-1], measured),
                           transition_by_id={str(raw.transition_id): raw})
        template = placement_template(1)
        placement = placement_compose(template, placement_sequence(template),
            placement_cross(template, direction=placement_direction()), lane_id="lane:0")
        competition = TemplatePlacementCompetition(
            (placement,), placement.placement_id, None, EvidenceState.SUPPORTED, None)
        content = ContentOccupancyObservationSet("lane:0", (), None, None, 0, 0, 0, None, None)
        owner = "x5crop.detection.photo_geometry.detector."
        with ExitStack() as stack:
            for name, value in (
                ("resolve_output_slots", ResolvedOutputSlots((1,))),
                ("prepare_template_lane", prepared),
                ("_source_reconciliation", SourceGeometryReconciliation(
                    ("lane:0",), (placement.source_scan_geometry,))),
                ("_placements", (placement, None, None, None)),
                ("select_lane_template_placement", competition),
            ):
                stack.enter_context(patch(owner + name, return_value=value))
            result = reconstruct_photo_geometry(
                make_native_test_field(np.zeros((322, 2320), dtype=np.uint8), "horizontal"),
                (prepared.lane,), (content,), layout="horizontal",
                configuration=get_detection_configuration("135"), resolved_slot_count=None,
            )
        lane = result.lane_reconstructions[0]
        self.assertIsNone(lane.selected_placement)
        self.assertEqual(result.output_footprints, ())
        self.assertEqual(lane.prepared.measurement_sets[-1].broad_material_transitions, (raw,))
        self.assertEqual(result.source_placement_selection.failure.gap, GateGap.PRODUCER_BOUND_EXCEEDED)
        for name in ("observation_completeness", "producer_coverage"):
            self.assertEqual(result.assessment_facts[name].failure.gap, GateGap.PRODUCER_BOUND_EXCEEDED)
        with self.assertRaisesRegex(ValueError, "incomplete broad association"):
            replace(lane, selected_placement=placement)

    def test_prepared_lane_is_fitted_and_mapping_is_frozen(self) -> None:
        prepared = _prepared()
        self.assertEqual(prepared.phase_competition.template, prepared.template_spec)
        with self.assertRaises(TypeError):
            prepared.transition_by_id["new"] = object()  # type: ignore[index]
        with self.assertRaises(ValueError):
            PreparedTemplateLane(
                **{
                    **prepared.__dict__,
                    "template_spec": TemplateSpec(
                        template_id="other",
                        frame_width_px=100.0,
                        pitch_px=120.0,
                        frame_height_px=240.0,
                        count=1,
                        phase_lattice_authority=PhaseLatticeAuthority(
                            period_px=120.0,
                            cycle_origin_px=0.0,
                            minimum_slot_offset=-1,
                            maximum_slot_offset=20,
                        ),
                        nominal_gap_px=20.0,
                    ),
                }
            )

    def test_source_broad_region_cannot_drop_a_complete_path_member(self) -> None:
        from tools.tests.measurement_fixture_support import _broad_point
        from x5crop.detection.photo_geometry.broad_material_association import associate_registered_broad_material
        from x5crop.detection.photo_geometry.registered_measurement import measure_registered_queries
        from x5crop.detection.photo_geometry.profile_adapters import sequence_profile_from_regions
        from x5crop.detection.photo_geometry.transition_tracking import track_broad_material_transition_regions

        prepared = _prepared()
        traces = tuple(range(0, 81, 10))
        queries = tuple(
            replace(measured.query, trace_positions_px=traces,
                search_intervals_px=measured.query.search_intervals_px * len(traces),
                transition_ownership_intervals_px=(
                    measured.query.transition_ownership_intervals_px * len(traces)))
            if measured.query.purpose in {
                QueryPurpose.SEQUENCE_BASELINE, QueryPurpose.SEQUENCE_ANCHOR_WINDOW,
            } else measured.query
            for measured in prepared.measurement_sets[2:]
        )
        measurements = (*prepared.measurement_sets[:2], *measure_registered_queries(
            make_native_test_field(np.zeros((322, 2320), dtype=np.uint8), "horizontal"),
            queries, registration_start=2,
        ))
        query = measurements[-1].query
        raw = tuple(_broad_point(traces, ordinal, 5.0, query_id=query.query_id).transition
                    for ordinal in range(len(traces)))
        measured = replace(measurements[-1], broad_material_transitions=raw,
            broad_material_association=associate_registered_broad_material(query, raw))
        measurements = (*measurements[:-1], measured)
        coverage = tuple(item.coverage for item in measurements)
        work = replace(prepared.measurement_work, coverage_receipts=coverage,
            pixel_query_count=sum(item.pixel_query_count for item in coverage),
            peak_temporary_bytes=max(item.peak_temporary_bytes for item in coverage))

        def regions(item):
            return track_broad_material_transition_regions((item,), reference_trace_px=40.0,
                boundary_axis_scale_px_per_mm=query.boundary_axis_scale_px_per_mm)

        transitions = {str(item.transition_id): item for item in raw}
        original_regions = regions(measured)
        prepared = replace(prepared, measurement_sets=measurements, measurement_work=work,
            transition_by_id=transitions, broad_material_regions=original_regions,
            broad_material_profile=sequence_profile_from_regions(original_regions,
                coordinate_count=prepared.sequence_profile.coordinate_count, transition_by_id=transitions))
        partial = replace(measured, broad_material_transitions=raw[:-1],
            broad_material_association=associate_registered_broad_material(query, raw[:-1]))
        partial_regions = regions(partial)
        self.assertEqual(len(partial_regions), 1)
        self.assertEqual(len(partial_regions[0].transition_ids), len(raw) - 1)
        # The shortened region still has three regional majorities and valid
        # geometry. It must fail because the source association kept all raw.
        with self.assertRaisesRegex(ValueError, "complete association"):
            replace(prepared, broad_material_regions=partial_regions)

    def test_measurement_queries_are_lane_local(self) -> None:
        prepared = _prepared()
        measurement = _measurement_set("lane:0", registration_index=len(prepared.measurement_sets))
        measurements = (*prepared.measurement_sets, measurement)
        coverage = tuple(item.coverage for item in measurements)
        valid = replace(
            prepared,
            measurement_sets=measurements,
            measurement_work=TemplateMeasurementWorkReceipt(
                len(coverage),
                sum(item.pixel_query_count for item in coverage),
                sum(item.complete for item in coverage),
                max(item.peak_temporary_bytes for item in coverage),
                coverage,
                exterior_work=None,
                aggregate_edge_work=prepared.measurement_work.aggregate_edge_work,
            ),
        )
        self.assertEqual(valid.measurement_sets[-1].query.lane_id, "lane:0")
        foreign = replace(measurement, query=replace(measurement.query, lane_id="lane:foreign"))
        with self.assertRaises(ValueError):
            replace(
                valid,
                measurement_sets=(*prepared.measurement_sets, foreign),
            )

    def test_unsupported_result_exposes_no_selected_outputs(self) -> None:
        result = _unresolved_result()
        self.assertEqual(result.output_footprints, ())
        self.assertEqual(result.direct_use_budget_assessments, ())
        with self.assertRaises(TypeError):
            result.assessment_facts["new"] = object()  # type: ignore[index]

    def test_lane_rejects_missing_baseline_even_with_recomputed_ledger(self) -> None:
        prepared = _prepared()
        for purpose in (QueryPurpose.CROSS_BASELINE, QueryPurpose.SEQUENCE_BASELINE):
            measurements = tuple(
                item for item in prepared.measurement_sets if item.query.purpose != purpose
            )
            measurements = tuple(
                replace(item, query=replace(item.query, registration_index=index))
                for index, item in enumerate(measurements)
            )
            coverage = tuple(item.coverage for item in measurements)
            work = TemplateMeasurementWorkReceipt(
                len(coverage), sum(item.pixel_query_count for item in coverage),
                sum(item.complete for item in coverage),
                max(item.peak_temporary_bytes for item in coverage), coverage,
                exterior_work=None,
                aggregate_edge_work=prepared.measurement_work.aggregate_edge_work,
            )
            with self.subTest(purpose=purpose), self.assertRaisesRegex(ValueError, "baseline"):
                replace(prepared, measurement_sets=measurements, measurement_work=work)

    def test_each_retained_proposal_projects_once_and_counts_partial_failure(self) -> None:
        prepared = _prepared()
        template = placement_template(2)
        placement = placement_compose(
            template, placement_sequence(template),
            placement_cross(template, direction=placement_direction()), lane_id="lane:0",
        )
        projection = project_format_placement(placement)
        outputs = tuple(
            output_footprint_from_template_placement(
                placement, projection, lane=prepared.lane, lane_ordinal=ordinal, layout="horizontal",
            ) for ordinal in (1, 2)
        )
        for failure_at in (None, 0, 2):
            with self.subTest(failure_at=failure_at), patch(
                "x5crop.detection.photo_geometry.detector.project_format_placement",
                side_effect=ValueError("projection unavailable") if failure_at == 0 else None,
            ) as project, patch(
                "x5crop.detection.photo_geometry.detector.output_footprint_from_template_placement",
                side_effect=(outputs[0], ValueError("slot unavailable")) if failure_at == 2 else outputs,
            ) as footprint, patch(
                "x5crop.detection.photo_geometry.detector.template_direct_use_budget_assessment",
                wraps=template_direct_use_budget_assessment,
            ) as budget:
                proposal, evaluations = _materialize_placement_proposal(prepared, placement, layout="horizontal")
                project.assert_called_once_with(placement)
                self.assertEqual(evaluations, 0 if failure_at == 0 else 2)
                self.assertEqual(footprint.call_count, evaluations)
                self.assertEqual(proposal.placement_id, placement.placement_id)
                self.assertEqual(proposal.output_footprints, outputs if failure_at is None else ())
                self.assertEqual(proposal.state, TemplateProposalState.GENERATED if failure_at is None else TemplateProposalState.UNAVAILABLE)
                self.assertEqual(budget.call_count, len(proposal.output_footprints))
                self.assertEqual(len(proposal.acceptability_features.values), len(PLACEMENT_FEATURE_DEFINITIONS))

    def test_generated_proposal_survives_withheld_eligibility(self) -> None:
        prepared = _prepared()
        template = placement_template(1)
        placement = placement_compose(
            template,
            placement_sequence(template),
            placement_cross(template, direction=placement_direction()),
            lane_id="lane:0",
        )
        output = output_footprint_from_template_placement(
            placement, project_format_placement(placement),
            lane=prepared.lane, lane_ordinal=1, layout="horizontal",
        )
        failure = failure_fact(GateGap.PLACEMENT_UNRESOLVED)
        budgets = (template_direct_use_budget_assessment(placement, output),)
        proposal = TemplatePlacementProposal(
            lane_id="lane:0",
            state=TemplateProposalState.GENERATED,
            placement_id=placement.placement_id,
            output_footprints=(output,),
            direct_use_budget_assessments=budgets,
            acceptability_features=build_placement_acceptability_features(placement, (output,), budgets),
            failure=None,
        )
        reconstruction = TemplateLaneReconstruction(
            lane_id="lane:0",
            prepared=prepared,
            placement_competition=TemplatePlacementCompetition(
                placements=(placement,),
                selected_placement_id=None,
                runner_up_placement_id=None,
                state=EvidenceState.UNAVAILABLE,
                failure=failure,
            ),
            placement_proposal=proposal,
            alternative_placement_proposals=(),
            selected_placement=None,
            output_footprints=(),
            calibrated_nominal_grid_authority=(
                assess_calibrated_nominal_grid_authority(
                    None,
                    placement_id=None,
                    output_geometry_ids=(),
                )
            ),
            enclosing_support_aperture_authority=(
                not_applicable_enclosing_support_aperture_authority()
            ),
            direct_use_budget_assessments=(),
            holder_fill_assessment=None,
            content_veto_facts=(),
            work=TemplatePlacementWorkReceipt(1, 4, 0, 0, 1, 1, 1, len(PLACEMENT_FEATURE_DEFINITIONS)),
        )
        result = PhotoGeometryDetectionResult(
            resolved_output_slots=None,
            lane_reconstructions=(reconstruction,),
            source_placement_proposal=TemplateSourceProposal(
                lane_ids=("lane:0",),
                placement_ids=(placement.placement_id,),
                state=TemplateProposalState.GENERATED,
                failure=None,
            ),
            source_placement_selection=TemplateSourceSelection(
                lane_ids=("lane:0",),
                selected_placement_ids=(None,),
                shared_scan_geometry=None,
                state=EvidenceState.UNAVAILABLE,
                failure=failure,
                runner_up_placement_ids=(None,),
            ),
            output_slot_identities=(),
            assessment_facts={
                "selected_placement": TypedAssessment(
                    EvidenceState.UNAVAILABLE,
                    GateGap.PLACEMENT_UNRESOLVED,
                )
            },
        )

        self.assertEqual(
            result.source_placement_proposal.state,
            TemplateProposalState.GENERATED,
        )
        self.assertEqual(result.output_footprints, ())

        runner = replace(placement, placement_id="placement:runner")
        runner_output = replace(output, envelope=replace(output.envelope, placement_id=runner.placement_id))
        runner_budgets = (template_direct_use_budget_assessment(runner, runner_output),)
        runner_proposal = replace(
            proposal, placement_id=runner.placement_id, output_footprints=(runner_output,),
            direct_use_budget_assessments=runner_budgets,
            acceptability_features=build_placement_acceptability_features(runner, (runner_output,), runner_budgets),
        )
        retained = replace(
            reconstruction,
            placement_competition=replace(
                reconstruction.placement_competition,
                placements=(placement, runner), runner_up_placement_id=runner.placement_id,
            ),
            alternative_placement_proposals=(runner_proposal,),
            work=replace(
                reconstruction.work, proposal_projection_count=2, proposal_output_evaluation_count=2,
                proposal_budget_evaluation_count=2, placement_feature_evaluation_count=2 * len(PLACEMENT_FEATURE_DEFINITIONS),
            ),
        )
        self.assertEqual(retained.output_footprints, ())
        self.assertIs(retained.placement_proposal, proposal)
        with self.assertRaisesRegex(ValueError, "exactly one proposal|must retain"):
            replace(retained, alternative_placement_proposals=())
        with self.assertRaisesRegex(ValueError, "retain the runner"):
            replace(retained, alternative_placement_proposals=(proposal,))
        with self.assertRaisesRegex(ValueError, "work exceeds"):
            replace(retained, work=replace(retained.work, proposal_projection_count=1))
        with self.assertRaisesRegex(ValueError, "work exceeds"):
            replace(retained, work=replace(retained.work, proposal_output_evaluation_count=3))
        for field in ("proposal_budget_evaluation_count", "placement_feature_evaluation_count"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "work exceeds"):
                replace(retained, work=replace(retained.work, **{field: getattr(retained.work, field) + 1}))
        conditional_cross = replace(
            placement.cross_fit,
            direct_bindings=tuple(
                replace(binding, conditional_family_ids=("family:test",))
                for binding in placement.cross_fit.direct_bindings
            ),
        )
        conditional = replace(
            placement, placement_id="placement:conditional", cross_fit=conditional_cross,
        )
        conditional_proposal, evaluations = _materialize_placement_proposal(
            prepared, conditional, layout="horizontal",
        )
        self.assertEqual(evaluations, 1)
        self.assertEqual(conditional_proposal.state, TemplateProposalState.GENERATED)
        three = replace(
            retained,
            placement_competition=replace(
                retained.placement_competition, placements=(placement, runner, conditional),
                conditional_proposal_placement_id=conditional.placement_id,
            ),
            alternative_placement_proposals=(runner_proposal, conditional_proposal),
            work=replace(
                retained.work, proposal_projection_count=3, proposal_output_evaluation_count=3,
                proposal_budget_evaluation_count=3,
                placement_feature_evaluation_count=3 * len(PLACEMENT_FEATURE_DEFINITIONS),
            ),
        )
        self.assertIs(three.placement_proposal, proposal)
        self.assertEqual(three.output_footprints, ())
        with self.assertRaisesRegex(ValueError, "conditional placement"):
            replace(three.placement_competition, conditional_proposal_placement_id=None)
        with self.assertRaisesRegex(ValueError, "conditional placement"):
            replace(three.placement_competition, runner_up_placement_id=conditional.placement_id)
        with self.assertRaisesRegex(ValueError, "conditional placement"):
            replace(three.placement_competition, selected_placement_id=conditional.placement_id)
        with self.assertRaisesRegex(ValueError, "work exceeds"):
            replace(three, work=retained.work)
        cross_runner = replace(placement, placement_id="placement:cross-runner")
        four = replace(
            three.placement_competition,
            placements=(placement, runner, cross_runner, conditional),
            cross_runner_proposal_placement_id=cross_runner.placement_id,
        )
        self.assertEqual(len(four.placements), 4)
        for field in ("selected_placement_id", "runner_up_placement_id", "conditional_proposal_placement_id"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "canonical eligibility"):
                replace(four, **{field: cross_runner.placement_id})
        with self.assertRaisesRegex(ValueError, "canonical eligibility"):
            replace(four, cross_runner_proposal_placement_id=None)
        with self.assertRaisesRegex(ValueError, "identities"):
            replace(four, placements=(*four.placements, replace(placement, placement_id="fifth")))
        unavailable_primary = replace(
            proposal, state=TemplateProposalState.UNAVAILABLE, output_footprints=(),
            failure=failure_fact(GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE),
            direct_use_budget_assessments=(),
            acceptability_features=build_placement_acceptability_features(placement, (), ()),
        )
        self.assertIs(source_lane_proposal(unavailable_primary, (runner_proposal,), runner_id=None),
                      unavailable_primary)
        unavailable_runner = replace(
            runner_proposal, state=TemplateProposalState.UNAVAILABLE,
            output_footprints=(), failure=failure_fact(GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE),
            direct_use_budget_assessments=(),
            acceptability_features=build_placement_acceptability_features(runner, (), ()),
        )
        replace(
            retained, alternative_placement_proposals=(unavailable_runner,),
            work=replace(retained.work, proposal_budget_evaluation_count=1),
        )

    def test_unresolved_lane_retains_nominal_grid_counterevidence(self) -> None:
        prepared = _prepared()
        competition = TemplatePlacementCompetition(
            placements=(),
            selected_placement_id=None,
            runner_up_placement_id=None,
            state=EvidenceState.UNAVAILABLE,
            failure=failure_fact(GateGap.PLACEMENT_UNRESOLVED),
        )

        reconstruction = TemplateLaneReconstruction(
            lane_id="lane:0",
            prepared=prepared,
            placement_competition=competition,
            placement_proposal=TemplatePlacementProposal(
                lane_id="lane:0",
                state=TemplateProposalState.UNAVAILABLE,
                placement_id=None,
                output_footprints=(),
                direct_use_budget_assessments=(),
                acceptability_features=None,
                failure=failure_fact(GateGap.PLACEMENT_UNRESOLVED),
            ),
            alternative_placement_proposals=(),
            selected_placement=None,
            output_footprints=(),
            calibrated_nominal_grid_authority=(
                CalibratedNominalGridAuthority(
                    authority_id="nominal-grid-authority:contradicted",
                    state=EvidenceState.CONTRADICTED,
                    evidence_id="nominal-grid-evidence:contradicted",
                    placement_id=None,
                    output_geometry_ids=(),
                    failure_kind=NominalGridFailureKind.COUNTEREVIDENCE,
                    reason="direct counterevidence rejects the nominal Grid",
                )
            ),
            enclosing_support_aperture_authority=(
                not_applicable_enclosing_support_aperture_authority()
            ),
            direct_use_budget_assessments=(),
            holder_fill_assessment=None,
            content_veto_facts=(),
            work=TemplatePlacementWorkReceipt(0, 0, 0, 0, 0, 0, 0, 0),
        )

        self.assertEqual(
            reconstruction.calibrated_nominal_grid_authority.state,
            EvidenceState.CONTRADICTED,
        )

    def test_output_footprints_are_selected_only(self) -> None:
        prepared = _prepared()
        competition = TemplatePlacementCompetition(
            placements=(),
            selected_placement_id=None,
            runner_up_placement_id=None,
            state=EvidenceState.UNAVAILABLE,
            failure=failure_fact(GateGap.PLACEMENT_UNRESOLVED),
        )
        output = _output_footprint()
        with self.assertRaises(ValueError):
            TemplateLaneReconstruction(
                lane_id="lane:0",
                prepared=prepared,
                placement_competition=competition,
                placement_proposal=TemplatePlacementProposal(
                    lane_id="lane:0",
                    state=TemplateProposalState.UNAVAILABLE,
                    placement_id=None,
                    output_footprints=(),
                    direct_use_budget_assessments=(),
                    acceptability_features=None,
                    failure=failure_fact(GateGap.PLACEMENT_UNRESOLVED),
                ),
                alternative_placement_proposals=(),
                selected_placement=None,
                output_footprints=(output,),
                calibrated_nominal_grid_authority=(
                    assess_calibrated_nominal_grid_authority(
                        None,
                        placement_id=None,
                        output_geometry_ids=(),
                    )
                ),
                enclosing_support_aperture_authority=(
                    not_applicable_enclosing_support_aperture_authority()
                ),
                direct_use_budget_assessments=(),
                holder_fill_assessment=None,
                content_veto_facts=(),
                work=TemplatePlacementWorkReceipt(0, 0, 0, 0, 0, 0, 0, 0),
            )

    def test_source_selection_rejects_partial_authority(self) -> None:
        with self.assertRaises(ValueError):
            TemplateSourceSelection(
                lane_ids=("lane:0",),
                selected_placement_ids=("placement:0",),
                shared_scan_geometry=None,
                state=EvidenceState.SUPPORTED,
                failure=None,
            )

    def test_empty_source_selection_is_a_valid_unresolved_result(self) -> None:
        selection = TemplateSourceSelection(
            lane_ids=(),
            selected_placement_ids=(),
            shared_scan_geometry=None,
            state=EvidenceState.UNAVAILABLE,
            failure=failure_fact(GateGap.OUTPUT_SLOT_COUNT_UNAVAILABLE),
        )
        self.assertEqual(selection.lane_ids, ())

def _output_footprint():
    from x5crop.detection.photo_geometry.source_geometry import SourceFixedOutputSize
    from x5crop.detection.photo_geometry.model import BoundaryAxis
    polygon = ((0.0, 0.0), (9.0, 0.0), (9.0, 9.0), (0.0, 9.0))
    envelope = JointPlacementEnvelope(
        placement_id="placement:0",
        projection_id="projection:0",
        lane_id="lane:0",
        lane_ordinal=1,
        boundary_use=OutputBoundaryUse.APERTURE_PAIR,
        canonical_source_footprint=polygon,
        feasible_source_footprint=polygon,
        extreme_evaluation_count=8,
        sequence_constraint_basis=(
            SequenceProjectionConstraintBasis.MODEL_INTERVALS
        ),
        global_lattice_constraint_ids=(),
    )
    return OutputFootprint(
        geometry_id="geometry:0",
        fixed_size=SourceFixedOutputSize("geometry:0", 9.0 / 1.06, 9.0 / 1.06),
        width_axis=BoundaryAxis.X,
        sequence_direction=1,
        envelope=envelope,
        mandatory_source_footprint=polygon,
        requested_source_footprint=polygon,
        required_source_footprint=polygon,
        boundary_protections=tuple(
            BoundaryProtectionFact(role, 0.0, 0.0, 0.0)
            for role in (
                BoundaryRole.START,
                BoundaryRole.END,
                BoundaryRole.TOP,
                BoundaryRole.BOTTOM,
            )
        ),
        maximum_same_state_cross_alignment_padding_px=None,
        enclosing_support_aperture_risk=None,
        saturation_facts=(),
        sampling_authority_box=Box(0, 0, 10, 10),
        source_extent=WorkspaceExtent(10, 10),
        authority_profile_id="135_standard",
    )


if __name__ == "__main__":
    unittest.main()
