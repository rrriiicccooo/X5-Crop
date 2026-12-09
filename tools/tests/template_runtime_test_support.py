"""Prepared-lane fixtures shared by runtime and replay contract tests."""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from tools.tests.photo_geometry_support import make_native_test_field
from tools.tests.source_scale_fixture_support import shared_source_geometry
from x5crop.configuration.registry import get_detection_configuration
from x5crop.detection.evidence.scan_canvas import observe_scan_canvas
from x5crop.detection.photo_geometry.coarse_strip_support import (
    CoarseAxisSupport,
    CoarseStripSupport,
    CoarseStripSupportReceipt,
    CoarseSupportAuthority,
)
from x5crop.detection.photo_geometry.coarse_enclosing_model import (
    CoarseEnclosingResolution,
    CoarseEnclosingResolutionFailureKind,
)
from x5crop.detection.photo_geometry.measurement_model import (
    PhotoBoundaryCoverageReceipt,
    PhotoBoundaryMeasurementQuery,
    PhotoBoundaryMeasurementSet,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis, QueryPurpose
from x5crop.detection.photo_geometry.registered_measurement import measure_registered_queries
from x5crop.detection.photo_geometry.exterior_region_measurement import ExteriorRegionMeasurement
from x5crop.detection.photo_geometry.observation_types import BasicAxisProfile
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.aggregate_edge_support import resolve_aggregate_edge_support
from x5crop.detection.photo_geometry.search_model import (
    SequenceAnchorDiscoveryDomain,
    SequenceAnchorWindow,
)
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_cross import fit_template_cross
from x5crop.detection.photo_geometry.template_cross_model import TemplateCrossInput
from x5crop.detection.photo_geometry.template_frame_width import (
    SourceFrameWidthAuthority,
    SourceFrameWidthAuthorityFailureKind,
)
from x5crop.detection.photo_geometry.template_measurement_plan import compile_template_measurement_plan
from x5crop.detection.photo_geometry.template_phase_competition import fit_template_phase
from x5crop.detection.photo_geometry.template_phase_model import TemplatePhaseInput
from x5crop.detection.photo_geometry.template_registration import CrossRegistrationWorkReceipt
from x5crop.detection.photo_geometry.template_runtime_model import (
    PreparedTemplateLane,
    RegisteredTemplateLane,
    TemplateMeasurementWorkReceipt,
)
from x5crop.detection.source_core import SourceLaneEvidence, SourceStripValidationDomain
from x5crop.domain import Box, EvidenceState, FiniteInterval, PositiveInterval
from x5crop.formats import FramePhysicalSpec
from tools.tests.template_test_support import unavailable_nominal_grid_prior


def retained_proposal_fixture(placement_id: str, *, generated: bool = True):
    """One synthetic proposal through the production projection/output owners."""

    from tools.tests.template_test_support import (
        placement_compose, placement_cross, placement_direction,
        placement_sequence, placement_template,
    )
    from x5crop.detection.gate_checks import GateGap, failure_fact
    from x5crop.detection.photo_geometry.detector import _materialize_placement_proposal
    from x5crop.detection.photo_geometry.template_acceptability_features import build_placement_acceptability_features
    from x5crop.detection.photo_geometry.template_runtime_model import TemplateProposalState

    prepared = prepared_template_lane()
    template = placement_template(1)
    placement = replace(placement_compose(
        template, placement_sequence(template),
        placement_cross(template, direction=placement_direction()), lane_id="lane:0",
    ), placement_id=placement_id)
    proposal, _ = _materialize_placement_proposal(prepared, placement, layout="horizontal")
    if generated:
        return proposal
    return replace(
        proposal, state=TemplateProposalState.UNAVAILABLE, output_footprints=(),
        direct_use_budget_assessments=(),
        acceptability_features=build_placement_acceptability_features(placement, (), ()),
        failure=failure_fact(GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE),
    )


def runtime_lane() -> SourceLaneEvidence:
    configuration = get_detection_configuration("135")
    canvas = observe_scan_canvas(
        2320,
        322,
        "horizontal",
        configuration.scan_canvas,
    )
    return SourceLaneEvidence(
        SourceStripValidationDomain(
            lane_id="lane:0",
            work_box=Box(0, 0, 2320, 322),
            source_axis_long="x",
            authority_profile_id="135_standard",
        ),
        canvas,
    )


def three_frame_separator_field():
    pixels = np.full((322, 2320), 230, dtype=np.uint8)
    pixels[34:287, 35:2280] = 12
    for start in (445, 835, 1225):
        pixels[40:282, start:start + 360] = 125
    return make_native_test_field(pixels, "horizontal")


def runtime_axis_profile(axis_name: str) -> BasicAxisProfile:
    return BasicAxisProfile(
        axis_name=axis_name,
        coordinate_count=1,
        trace_coordinates_px=(() if axis_name == "sequence" else (0,)),
        runs=(),
    )


def runtime_measurement_set(
    lane_id: str,
    *,
    registration_index: int,
    purpose: QueryPurpose = QueryPurpose.SEQUENCE_ANCHOR_WINDOW,
) -> PhotoBoundaryMeasurementSet:
    query = PhotoBoundaryMeasurementQuery(
        query_id=f"query:{lane_id}:{registration_index}:{purpose.value}",
        registration_index=registration_index,
        lane_id=lane_id,
        purpose=purpose,
        boundary_axis=BoundaryAxis.X,
        trace_positions_px=(0,),
        search_intervals_px=(FiniteInterval(0.0, 10.0),),
        transition_ownership_intervals_px=(FiniteInterval(0.0, 10.0),),
        expected_support_px=1.0,
        boundary_axis_scale_px_per_mm=PositiveInterval.exact(1.0),
        trace_axis_scale_px_per_mm=PositiveInterval.exact(1.0),
        measurement_halo_px=1,
        registration_provenance_ids=(f"intent:{lane_id}",),
    )
    coverage = PhotoBoundaryCoverageReceipt(
        query_id=query.query_id,
        registered_trace_count=1,
        completed_trace_count=1,
        registered_coordinate_count=1,
        completed_coordinate_count=1,
        pixel_query_count=1,
        streaming_block_count=1,
        peak_temporary_bytes=8,
        complete=True,
    )
    return PhotoBoundaryMeasurementSet(
        query=query,
        state=EvidenceState.SUPPORTED,
        transitions=(),
        cross_height_transitions=(),
        coverage=coverage,
    )


def prepared_template_lane() -> PreparedTemplateLane:
    lane = runtime_lane()
    configuration = get_detection_configuration("135")
    scales = lane.scan_canvas.axis_scales
    assert scales is not None
    plan = compile_template_measurement_plan(
        format_spec=configuration.physical_spec,
        frame_spec=configuration.physical_spec.frame,
        count=1,
        full_count=6,
        holder_full_count=6,
        lane_authority=lane.domain,
        layout="horizontal",
        scale_authority=scales,
    )
    template = plan.template_spec
    coarse_long = runtime_measurement_set(
        "lane:0",
        registration_index=0,
        purpose=QueryPurpose.COARSE_STRIP_LONG,
    )
    coarse_short = runtime_measurement_set(
        "lane:0",
        registration_index=1,
        purpose=QueryPurpose.COARSE_STRIP_SHORT,
    )
    precision_queries = []
    for index, purpose in enumerate((
        QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR,
        QueryPurpose.CROSS_BASELINE, QueryPurpose.SEQUENCE_BASELINE,
        QueryPurpose.SEQUENCE_ANCHOR_WINDOW,
    ), start=2):
        query = runtime_measurement_set("lane:0", registration_index=index, purpose=purpose).query
        if purpose in {QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR, QueryPurpose.CROSS_BASELINE}:
            query = replace(query, boundary_axis=BoundaryAxis.Y)
        if purpose == QueryPurpose.CROSS_BASELINE:
            query = replace(
                query, search_intervals_px=(plan.projected_queries.cross_baseline_interval_px,),
                transition_ownership_intervals_px=(plan.projected_queries.cross_baseline_interval_px,),
            )
        precision_queries.append(query)
    measurement_sets = (
        coarse_long, coarse_short,
        *measure_registered_queries(
            make_native_test_field(np.zeros((322, 2320), dtype=np.uint8), "horizontal"),
            tuple(precision_queries), registration_start=2,
        ),
    )
    coverage = tuple(item.coverage for item in measurement_sets)
    exterior = ExteriorRegionMeasurement.not_requested(plan.exterior_region_query)
    aggregate_work = tuple(resolve_aggregate_edge_support((), (), {},
        registered_trace_lattice=next(item.query.trace_positions_px for item in measurement_sets
            if item.query.purpose == QueryPurpose.SEQUENCE_BASELINE),
        aggregate_basis=basis,
        bind_direct_edge=basis == BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        maximum_value_visits=plan.pixel_bounds.max_pixel_queries,
        maximum_temporary_bytes=plan.pixel_bounds.max_peak_temporary_bytes,
        persistent_input_bytes=0).work for basis in (
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE))
    registered = RegisteredTemplateLane(
        exterior_region_measurement=exterior,
        lane=lane,
        layout="horizontal",
        output_slot_count=1,
        measurement_slot_count=6,
        width_axis=BoundaryAxis.X,
        height_axis=BoundaryAxis.Y,
        width_authority_px=FiniteInterval(0.0, 2320.0),
        height_authority_px=FiniteInterval(0.0, 322.0),
        coarse_support=CoarseStripSupport(
            "lane:0",
            CoarseAxisSupport(
                FiniteInterval(0.0, 2319.0),
                None,
                CoarseSupportAuthority.HOLDER_CONSERVATIVE,
                (),
            ),
            CoarseAxisSupport(
                FiniteInterval(0.0, 321.0),
                None,
                CoarseSupportAuthority.HOLDER_CONSERVATIVE,
                (),
            ),
            None,
            None,
            CoarseEnclosingResolution(
                state=EvidenceState.UNAVAILABLE,
                candidates=(),
                selected_candidate=None,
                failure_kind=(
                    CoarseEnclosingResolutionFailureKind.PAIR_UNAVAILABLE
                ),
            ),
            CoarseStripSupportReceipt(2, 2, 2, 2, 8, 2, 2),
        ),
        anchor_domain=SequenceAnchorDiscoveryDomain(
            domain_id="domain:runtime",
            lane_id="lane:0",
            long_axis_extent_px=2320,
            support_interval_px=FiniteInterval(0.0, 2319.0),
            authoritative_sequence_length=6,
            windows=(
                SequenceAnchorWindow(
                    window_id="anchor-window:lane:0:conservative",
                    core_px=FiniteInterval(0.0, 2320.0),
                    measurement_px=FiniteInterval(0.0, 2319.0),
                ),
            ),
            query_execution_order=("anchor-window:lane:0:conservative",),
        ),
        measurement_sets=measurement_sets,
        side_regions=(),
        cross_height_regions=(),
        cross_height_edges=(),
        cross_height_edge_resolutions=(),
        broad_material_regions=(),
        broad_material_edges=(),
        broad_material_edge_resolutions=(),
        top_regions=(),
        bottom_regions=(),
        transition_by_id={},
        sequence_profile=runtime_axis_profile("sequence"),
        cross_height_profile=runtime_axis_profile("sequence"),
        broad_material_profile=runtime_axis_profile("sequence"),
        cross_profile=runtime_axis_profile("cross"),
        sequence_edges=(),
        separator_bands=(),
        raw_material_bands=(),
        outer_material_boundaries=(),
        top_cross_bindings=(),
        bottom_cross_bindings=(),
        raw_cross_observations=(),
        cross_boundary_family_resolutions=(),
        measurement_work=TemplateMeasurementWorkReceipt(
            len(coverage),
            sum(item.pixel_query_count for item in coverage),
            sum(item.complete for item in coverage),
            max(item.peak_temporary_bytes for item in coverage),
            coverage,
            exterior_work=None,
            aggregate_edge_work=aggregate_work,
        ),
        measurement_plan=plan,
    )
    source = shared_source_geometry(
        FramePhysicalSpec(36.0, 24.0, 2.0),
        width_scale_px_per_mm=PositiveInterval.exact(10.0),
        height_scale_px_per_mm=PositiveInterval.exact(10.0),
    )
    phase_input = TemplatePhaseInput(
        observations=(),
        separator_bands=(),
        template=template,
        calibrated_nominal_grid_prior=(
            unavailable_nominal_grid_prior(template)
        ),
        scale_px_per_mm=None,
        holder_span_px=None,
        phase_authority_px=None,
    )
    cross_input = TemplateCrossInput(
        template=template,
        fixed_height_px=240.0,
    )
    return PreparedTemplateLane(
        **registered.__dict__,
        cross_registration_work=CrossRegistrationWorkReceipt(0, 0, 0),
        template_spec=template,
        source_scan_geometry=source,
        source_frame_width_authority=SourceFrameWidthAuthority(
            authority_id="source-width:test:unavailable",
            state=EvidenceState.UNAVAILABLE,
            placement_scope=None,
            placement_integer_slot_offset=None,
            placement_phase_anchor_observation_ids=(),
            supporting_role_observation_ids=(),
            basis=None,
            supporting_frame_ordinals=(),
            supporting_constraint_ids=(),
            width_px=None,
            canonical_width_px=None,
            observation_ids=(),
            failure_kind=(
                SourceFrameWidthAuthorityFailureKind
                .PLACEMENT_HYPOTHESIS_UNAVAILABLE
            ),
            reason="test fixture has no retained placement hypothesis",
        ),
        phase_input=phase_input,
        cross_input=cross_input,
        phase_competition=fit_template_phase((), template),
        cross_competition=fit_template_cross(cross_input),
    )


__all__ = [
    "prepared_template_lane",
    "runtime_axis_profile",
    "runtime_lane",
    "runtime_measurement_set",
]
