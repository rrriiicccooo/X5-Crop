"""Synthetic contracts for native photo Frame-height calibration.

Only typed synthetic ledgers are used here.  These tests do not read TIFFs,
goldens, references, release samples, or production detections.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
import math
import unittest

from tools.tests.template_test_support import (
    cross_binding,
    phase_edge,
    placement_direction,
)
from tools.tests.source_scale_fixture_support import shared_source_geometry
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementQuery
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse, SharedStripDirection
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossEvidence,
    CrossFit,
    CrossHeightInferenceBasis,
    CrossHeightProjectionBasis,
    CrossPairSupportMode,
)
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    DirectRoleAuthorityFact,
    DirectRoleBindingAuthority,
)
from x5crop.detection.photo_geometry.template_direct_role_aperture_domain import (
    DirectRoleApertureDomainBasis,
)
from x5crop.detection.photo_geometry.template_frame_width import (
    SourceFrameWidthAuthority,
    SourceFrameWidthAuthorityPlacementScope,
)
from x5crop.detection.photo_geometry.template_model import (
    SequenceBindingUse,
    SequenceRoleBinding,
    SourceFrameWidthAuthorityBasis,
)
from x5crop.detection.photo_geometry.template_photo_frame_height import (
    NativePhotoFrameHeightCalibration,
    frame_binding_projection,
    frame_partial_role_aperture_authority,
    native_frame_height_members,
    native_photo_frame_height_calibration,
)
from x5crop.detection.photo_geometry.template_photo_frame_measurement import (
    PhotoFrameMeasurementScope,
)
from x5crop.detection.photo_geometry.template_photo_frame_support import (
    native_photo_frame_domains,
)
from x5crop.detection.photo_geometry.template_photo_support import (
    native_sequence_projection,
)
from x5crop.formats import FramePhysicalSpec


SOURCE_EXTENT = WorkspaceExtent(900, 300)
FRAME_COORDINATES = (20.0, 80.0, 100.0, 160.0, 180.0, 240.0)
TRACE_LATTICE = (25, 40, 55, 70, 105, 120, 135, 150, 185, 200, 215, 230)
TRACE_LATTICE_WITH_TAIL = (25, 40, 55, 70, 80, 105, 120, 135, 150, 185, 200, 215, 230)
SOURCE_SPEC = FramePhysicalSpec(36.0, 6.0, None)


def _native_edge(name: str, coordinate: float, *, slope: float = 0.0):
    """Complete native edge with marginal direction and original joint states."""

    base = phase_edge(name, coordinate)
    position = FiniteInterval(coordinate - 0.5, coordinate + 0.5)
    direction = FiniteInterval(-0.1, 0.1)
    return replace(
        base,
        discovery_interval_px=position,
        reference_trace_px=10.0,
        canonical_position_px=coordinate,
        fit_position_interval_px=position,
        full_position_interval_px=position,
        canonical_direction_degrees=0.0,
        fit_direction_interval_degrees=direction,
        full_direction_interval_degrees=direction,
        physical_line_region=PhysicalLineRegion(
            10.0,
            ((coordinate - 0.5, slope), (coordinate + 0.5, slope)),
        ),
    )


def _frame_fixture(
    *,
    source_extent: WorkspaceExtent = SOURCE_EXTENT,
    partial_trace_coordinates: tuple[int, ...] | None = None,
    trace_lattice: tuple[int, ...] = TRACE_LATTICE,
    partial_edge_slope: float = 0.0,
):
    """Build three complete typed Frame domains with disjoint interiors."""

    edges = []
    for index, coordinate in enumerate(FRAME_COORDINATES):
        edge = _native_edge(
            f"native-height:edge:{index}",
            coordinate,
            slope=partial_edge_slope if partial_trace_coordinates is not None and index == 1 else 0.0,
        )
        if partial_trace_coordinates is not None and index == 1:
            edge = replace(
                edge,
                trace_coordinates_px=tuple(partial_trace_coordinates),
            )
        edges.append(edge)
    edges = tuple(edges)
    bindings = []
    facts = []
    for index, edge in enumerate(edges):
        group = ObservationId(f"native-height:group:{index}")
        bindings.append(
            SequenceRoleBinding(
                use=SequenceBindingUse.PHASE_ANCHOR,
                observation_id=edge.observation_id,
                evidence_group_id=group,
                canonical_position_px=edge.canonical_position_px,
                fit_position_interval_px=edge.fit_position_interval_px,
                full_position_interval_px=edge.full_position_interval_px,
                line_evidence=None,
            )
        )
        partial = partial_trace_coordinates is not None and index == 1
        facts.append(
            DirectRoleAuthorityFact(
                role_index=index,
                lane_ordinal=index // 2 + 1,
                role=BoundaryRole.START if index % 2 == 0 else BoundaryRole.END,
                observation_id=edge.observation_id,
                evidence_group_id=group,
                independent_support_region_count=2 if partial else 3,
                bases=(
                    (DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR,)
                    if partial
                    else (DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,)
                ),
                blocking_material_conflict_ids=(),
                state=EvidenceState.SUPPORTED,
                trace_coordinates_px=(
                    tuple(partial_trace_coordinates) if partial else ()
                ),
            )
        )
    sequence = SimpleNamespace(
        template=SimpleNamespace(count=3, direction=1),
        phase_lattice_fit=SimpleNamespace(integer_slot_offset=0),
        role_bindings=tuple(bindings),
        adjacency_relations=(),
    )
    direct = DirectRoleBindingAuthority(
        EvidenceState.SUPPORTED, tuple(facts), (), None
    )
    width_authority = (
        None if partial_trace_coordinates is None
        else _independent_width_authority(sequence)
    )
    domains = native_photo_frame_domains(
        sequence,
        direct,
        edges,
        source_extent=source_extent,
        width_axis=BoundaryAxis.X,
        source_width_authority=width_authority,
    )
    if len(domains) != 3:
        raise AssertionError(f"expected three synthetic Frame domains, got {domains!r}")

    top_query = _query(
        QueryPurpose.TOP_CORRIDOR,
        "top" if partial_trace_coordinates is None else "partial-top",
        traces=trace_lattice,
    )
    bottom_query = _query(
        QueryPurpose.BOTTOM_CORRIDOR,
        "bottom" if partial_trace_coordinates is None else "partial-bottom",
        traces=trace_lattice,
    )
    scopes = tuple(
        PhotoFrameMeasurementScope(
            f"native-height:scope:{ordinal}",
            domain,
            top_query,
            bottom_query,
            tuple(
                trace
                for trace in trace_lattice
                if domain.common_interior_px.contains(float(trace))
            ),
        )
        for ordinal, domain in enumerate(domains, 1)
    )
    if any(len(scope.registered_trace_coordinates_px) < 2 for scope in scopes):
        raise AssertionError("synthetic Frame scope lost its complete trace lattice")
    return sequence, direct, edges, scopes


def _partial_frame_fixture(
    *,
    trace_coordinates: tuple[int, ...] = (40, 55),
    trace_lattice: tuple[int, ...] = TRACE_LATTICE,
    edge_slope: float = 0.0,
):
    sequence, direct, edges, scopes = _frame_fixture(
        partial_trace_coordinates=trace_coordinates,
        trace_lattice=trace_lattice,
        partial_edge_slope=edge_slope,
    )
    fact = next(fact for fact in direct.facts if fact.role_index == 1)
    return sequence, direct, edges, scopes, fact


def _query(
    purpose: QueryPurpose,
    tag: str,
    *,
    traces: tuple[int, ...] = TRACE_LATTICE,
) -> PhotoBoundaryMeasurementQuery:
    return PhotoBoundaryMeasurementQuery(
        query_id=f"native-height:query:{tag}",
        registration_index=0 if purpose == QueryPurpose.TOP_CORRIDOR else 1,
        lane_id="native-height:lane",
        purpose=purpose,
        boundary_axis=BoundaryAxis.Y,
        trace_positions_px=traces,
        search_intervals_px=tuple(FiniteInterval(0.0, 299.0) for _ in traces),
        transition_ownership_intervals_px=tuple(
            FiniteInterval(0.0, 299.0) for _ in traces
        ),
        expected_support_px=60.0,
        boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
        trace_axis_scale_px_per_mm=PositiveInterval.exact(1.0),
        measurement_halo_px=2,
        registration_provenance_ids=(f"native-height:registration:{tag}",),
    )


def _independent_width_authority(sequence) -> SourceFrameWidthAuthority:
    roles = sequence.role_bindings
    support_indices = (2, 3, 4, 5)
    support_ids = tuple(
        roles[index].observation_id
        for index in support_indices
        if roles[index] is not None
    )
    support_id_set = set(support_ids)
    anchors = tuple(
        binding.observation_id
        if binding is not None and binding.use == SequenceBindingUse.PHASE_ANCHOR
        else None
        for binding in roles
    )
    supporting_roles = tuple(
        binding.observation_id
        if binding is not None and binding.observation_id in support_id_set
        else None
        for binding in roles
    )
    return SourceFrameWidthAuthority(
        authority_id="native-height:independent-w-from-frames-2-3",
        state=EvidenceState.SUPPORTED,
        placement_scope=SourceFrameWidthAuthorityPlacementScope.RESOLVED_PLACEMENT,
        placement_integer_slot_offset=sequence.phase_lattice_fit.integer_slot_offset,
        placement_phase_anchor_observation_ids=anchors,
        supporting_role_observation_ids=supporting_roles,
        basis=SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
        supporting_frame_ordinals=(2, 3),
        supporting_constraint_ids=(),
        width_px=FiniteInterval(59.0, 61.0),
        canonical_width_px=60.0,
        observation_ids=tuple(sorted(support_ids, key=str)),
        failure_kind=None,
        reason=None,
    )


def _binding(
    scope: PhotoFrameMeasurementScope,
    role: BoundaryRole,
    coordinate: float,
    *,
    qualified: bool = True,
    conditional: bool = False,
    slope: float = 0.0,
    name: str = "binding",
):
    traces = tuple(scope.registered_trace_coordinates_px)
    if len(traces) < 2:
        raise AssertionError("synthetic Frame scope needs its complete view lattice")
    scope_id = scope.scope_id
    base = cross_binding(
        role,
        f"native-height:{scope_id}:{name}:{role.value}",
        coordinate,
        traces=traces,
        angle=0.0,
        angle_interval=FiniteInterval(-0.1, 0.1),
        full_angle_interval=FiniteInterval(-0.1, 0.1),
        independent_regions=3 if qualified else 2,
        source_spanning=True if qualified else False,
        role_authorized=True,
    )
    interval = FiniteInterval(coordinate - 0.5, coordinate + 0.5)
    return replace(
        base,
        observation_id=ObservationId(
            f"native-height:{scope_id}:{name}:{role.value}:{coordinate}"
        ),
        coordinate_interval_px=interval,
        fit_interval_px=interval,
        full_interval_px=interval,
        trace_position_intervals_px=tuple(
            FiniteInterval(
                coordinate + slope * (trace - 10.0) - 0.2,
                coordinate + slope * (trace - 10.0) + 0.2,
            )
            for trace in traces
        ),
        physical_line_region=PhysicalLineRegion(
            10.0,
            ((coordinate - 0.5, slope), (coordinate + 0.5, slope)),
        ),
        conditional_family_ids=(
            f"native-height:conditional:{scope_id}:{name}",
        ) if conditional else (),
        measurement_scope_id=scope_id,
    )


def _direct_fit(
    scope: PhotoFrameMeasurementScope,
    top_coordinate: float,
    bottom_coordinate: float,
    *,
    qualified: bool = True,
    conditional: bool = False,
    name: str = "direct",
    top_slope: float = 0.0,
    bottom_slope: float = 0.0,
    selected_direction: SharedStripDirection | None = None,
) -> CrossFit:
    top = _binding(
        scope,
        BoundaryRole.TOP,
        top_coordinate,
        qualified=qualified,
        conditional=conditional,
        slope=top_slope,
        name=name,
    )
    bottom = _binding(
        scope,
        BoundaryRole.BOTTOM,
        bottom_coordinate,
        qualified=qualified,
        conditional=conditional,
        slope=bottom_slope,
        name=name,
    )
    return CrossFit(
        template_id="native-height:template",
        lane_reference_trace_px=10.0,
        fixed_height_px=FiniteInterval(59.0, 63.0),
        top_canonical_px=top_coordinate,
        bottom_canonical_px=bottom_coordinate,
        top_fit_interval_px=top.fit_interval_px,
        bottom_fit_interval_px=bottom.fit_interval_px,
        top_full_interval_px=top.full_interval_px,
        bottom_full_interval_px=bottom.full_interval_px,
        direct_bindings=(top, bottom),
        inferred_bindings=(),
        selected_direction=selected_direction,
        direct_pair=True,
        shared_trace_support_count=2,
        continuous_support_fraction=1.0,
        residual_sum_px=0.0,
        boundary_use=OutputBoundaryUse.APERTURE_PAIR,
        pair_support_mode=CrossPairSupportMode.SHARED_TRACES,
        height_projection_basis=CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL,
        height_compatibility_px=FiniteInterval(45.0, 75.0),
    )


def _single_side_fit(
    scope: PhotoFrameMeasurementScope, top_coordinate: float = 20.0
) -> CrossFit:
    top = _binding(
        scope,
        BoundaryRole.TOP,
        top_coordinate,
        name="single-side",
    )
    inferred = replace(
        _binding(
            scope,
            BoundaryRole.BOTTOM,
            top_coordinate + 60.0,
            name="single-side-inferred",
        ),
        evidence=CrossEvidence.ASPECT_RATIO_HEIGHT_INFERRED,
        source_observation_ids=(top.observation_id,),
        measurement_scope_id=scope.scope_id,
        independent_support_region_count=0,
        source_spanning_continuous=False,
        role_authorized=False,
    )
    return CrossFit(
        template_id="native-height:template",
        lane_reference_trace_px=10.0,
        fixed_height_px=FiniteInterval(59.0, 63.0),
        top_canonical_px=top_coordinate,
        bottom_canonical_px=top_coordinate + 60.0,
        top_fit_interval_px=top.fit_interval_px,
        bottom_fit_interval_px=inferred.fit_interval_px,
        top_full_interval_px=top.full_interval_px,
        bottom_full_interval_px=inferred.full_interval_px,
        direct_bindings=(top,),
        inferred_bindings=(inferred,),
        selected_direction=None,
        direct_pair=False,
        shared_trace_support_count=2,
        continuous_support_fraction=1.0,
        residual_sum_px=0.0,
        boundary_use=OutputBoundaryUse.APERTURE_PAIR,
        pair_support_mode=None,
        height_projection_basis=CrossHeightProjectionBasis.RETAINED_REVIEW_CANONICAL_HEIGHT,
        height_inference_basis=CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO,
        single_side_inferred=True,
        height_compatibility_px=FiniteInterval(45.0, 75.0),
    )


def _source() -> SourceScanGeometry:
    return shared_source_geometry(
        SOURCE_SPEC,
        width_scale_px_per_mm=PositiveInterval.exact(10.0),
        height_scale_px_per_mm=PositiveInterval.exact(10.0),
    )


def _members(scopes, *, include_alternatives: bool = False):
    fits = []
    for ordinal, scope in enumerate(scopes, 1):
        top = FRAME_COORDINATES[2 * (ordinal - 1)]
        bottom = FRAME_COORDINATES[2 * (ordinal - 1) + 1]
        local = [
            _direct_fit(
                scope,
                top,
                bottom,
                name="canonical",
            )
        ]
        if include_alternatives:
            local.append(
                _direct_fit(
                    scope,
                    top,
                    bottom + (1.0 if ordinal == 1 else -0.5),
                    conditional=True,
                    name="conditional",
                )
            )
        fits.append(tuple(local))
    return tuple(fits)


def _calibration(scopes, *, include_alternatives: bool = False):
    source = _source()
    members = _members(scopes, include_alternatives=include_alternatives)
    calibration = native_photo_frame_height_calibration(source, scopes, members)
    if calibration is None:
        raise AssertionError("synthetic complete donors should calibrate native H")
    return source, members, calibration


class NativePhotoFrameHeightContractTest(unittest.TestCase):
    def test_complete_frame_collection_and_unique_count_one_pair(self):
        _, _, _, scopes = _frame_fixture()
        source, members, calibration = _calibration(scopes)
        records = native_frame_height_members(scopes, members)
        self.assertEqual(len(records), 3)
        self.assertEqual(
            tuple(record[0] for record in records),
            calibration.donor_frame_ordinals,
        )
        self.assertEqual(
            tuple(record[1] for record in records),
            calibration.member_observation_pairs,
        )
        self.assertEqual(calibration.donor_frame_ordinals, (1, 2, 3))

        _, _, _, one_scopes = _frame_fixture()
        one_scope = replace(
            one_scopes[0],
            domain=replace(
                one_scopes[0].domain,
                role_observation_ids=one_scopes[0].domain.role_observation_ids[:2],
                phase_anchor_observation_ids=one_scopes[0].domain.phase_anchor_observation_ids[:2],
                frame_ordinal=1,
            ),
        )
        # A count-one collection must use a genuinely complete pair; only the
        # matching first Frame scope is accepted by the owner.
        one_records = native_frame_height_members((one_scope,), (members[0],))
        self.assertEqual(len(one_records), 1)
        one_source = _source()
        one_calibration = native_photo_frame_height_calibration(
            one_source, (one_scope,), members[:1]
        )
        self.assertIsNotNone(one_calibration)
        self.assertEqual(one_calibration.donor_frame_ordinals, (1,))

    def test_single_side_and_noncontinuous_pairs_remain_frozen_but_are_not_donors(self):
        _, _, _, scopes = _frame_fixture()
        source = _source()
        members = []
        for ordinal, scope in enumerate(scopes, 1):
            top = FRAME_COORDINATES[2 * (ordinal - 1)]
            bottom = FRAME_COORDINATES[2 * (ordinal - 1) + 1]
            members.append(
                (
                    _direct_fit(scope, top, bottom, name="canonical"),
                    _single_side_fit(scope, top),
                    _direct_fit(
                        scope, top, bottom,
                        qualified=False,
                        name="raw2-noncontinuous",
                    ),
                )
            )
        records = native_frame_height_members(scopes, tuple(members))
        self.assertEqual(len(records), 3)
        self.assertEqual(
            tuple(record[0] for record in records),
            (1, 2, 3),
        )
        self.assertEqual(
            sum(len(fits) for fits in members),
            9,
            "all complete member alternatives remain in the frozen input ledger",
        )
        calibration = native_photo_frame_height_calibration(source, scopes, tuple(members))
        self.assertIsNotNone(calibration)
        self.assertEqual(calibration.frozen_member_fits, tuple(members))

    def test_same_scope_id_cannot_carry_a_foreign_or_unregistered_frame_trace(self):
        _, _, _, scopes = _frame_fixture()
        _, members, _ = _calibration(scopes)
        base_fit = members[0][0]
        top = base_fit.direct_bindings[0]
        for extra_trace in (scopes[1].registered_trace_coordinates_px[0], 71):
            with self.subTest(extra_trace=extra_trace):
                tampered_top = replace(
                    top,
                    trace_coordinates_px=(
                        *top.trace_coordinates_px,
                        extra_trace,
                    ),
                    trace_position_intervals_px=(
                        *top.trace_position_intervals_px,
                        FiniteInterval(19.8, 20.2),
                    ),
                )
                tampered_fit = replace(
                    base_fit,
                    direct_bindings=(tampered_top, base_fit.direct_bindings[1]),
                )
                with self.assertRaisesRegex(
                    ValueError, "foreign Frame fit"
                ):
                    native_frame_height_members(
                        scopes,
                        ((tampered_fit,), members[1], members[2]),
                    )

    def test_canonical_and_conditional_donors_use_the_complete_or_hull(self):
        _, _, _, scopes = _frame_fixture()
        source, members, calibration = _calibration(scopes, include_alternatives=True)
        records = native_frame_height_members(scopes, members)
        self.assertEqual(len(records), 6)
        expected = FiniteInterval(
            min(height.minimum for _, _, height in records),
            max(height.maximum for _, _, height in records),
        )
        self.assertEqual(calibration.height_hull_px, expected)
        self.assertEqual(calibration.member_height_evaluation_count, 6)
        self.assertEqual(
            tuple(pair for _, pair, _ in records),
            calibration.member_observation_pairs,
        )
        self.assertLess(
            min(height.minimum for _, _, height in records),
            calibration.height_hull_px.maximum,
        )
        self.assertGreater(
            max(height.maximum for _, _, height in records),
            calibration.height_hull_px.minimum,
        )

    def test_projection_keeps_marginal_angle_joint_and_raw_extrema(self):
        _, _, _, scopes = _frame_fixture()
        binding = _binding(
            scopes[0],
            BoundaryRole.TOP,
            100.0,
            slope=0.08,
            name="joint",
        )
        binding = replace(
            binding,
            full_interval_px=FiniteInterval(99.0, 101.0),
            trace_coordinates_px=(0, 100),
            trace_position_intervals_px=(
                FiniteInterval(94.0, 106.0),
                FiniteInterval(96.0, 104.0),
            ),
        )
        trace_domain = FiniteInterval(0.0, 100.0)
        projected = frame_binding_projection(binding, 10.0, trace_domain)
        marginal = (
            min(
                position + math.tan(math.radians(angle)) * (trace - 10.0)
                for position in (99.0, 101.0)
                for angle in (-0.1, 0.1)
                for trace in (0.0, 100.0)
            ),
            max(
                position + math.tan(math.radians(angle)) * (trace - 10.0)
                for position in (99.0, 101.0)
                for angle in (-0.1, 0.1)
                for trace in (0.0, 100.0)
            ),
        )
        self.assertLessEqual(projected.minimum, marginal[0])
        self.assertGreaterEqual(projected.maximum, marginal[1])
        self.assertLessEqual(projected.minimum, 94.0)
        self.assertGreaterEqual(projected.maximum, 106.0)
        self.assertGreaterEqual(
            projected.maximum,
            max(binding.effective_physical_line_region.project(trace).maximum
                for trace in (0.0, 100.0)),
        )
        no_joint = replace(binding, physical_line_region=None)
        raw_only = frame_binding_projection(no_joint, 10.0, trace_domain)
        self.assertLessEqual(raw_only.minimum, 94.0)
        self.assertGreaterEqual(raw_only.maximum, 106.0)

    def test_foreign_count_scope_and_source_geometry_are_rejected(self):
        _, _, _, scopes = _frame_fixture()
        source, members, calibration = _calibration(scopes)

        with self.assertRaises(ValueError):
            native_frame_height_members(scopes[:2], members[:2])

        _, _, _, foreign_scopes = _frame_fixture(
            source_extent=WorkspaceExtent(901, 300)
        )
        with self.assertRaises(ValueError):
            native_frame_height_members(
                (foreign_scopes[0], scopes[1], scopes[2]),
                members,
            )

        changed_width = source.width_state.intersect_observed_extent(
            FiniteInterval(359.0, 359.5),
            observation_ids=(ObservationId("native-height:foreign-width"),),
        )
        foreign_source = SourceScanGeometry.from_axis_states(
            source.frame_spec, changed_width, source.height_state,
            scale_authority=source.scale_authority,
        )
        with self.assertRaises(ValueError):
            replace(calibration, source_geometry=foreign_source)

    def test_existing_height_state_is_not_replaced_and_hull_or_donor_metadata_cannot_be_trimmed(self):
        _, _, _, scopes = _frame_fixture()
        source, members, calibration = _calibration(scopes)
        observed_height_source = SourceScanGeometry.from_axis_states(
            source.frame_spec,
            source.width_state,
            source.height_state.intersect_observed_extent(
                FiniteInterval(59.0, 61.0),
                observation_ids=(ObservationId("native-height:preexisting-h"),),
            ),
            scale_authority=source.scale_authority,
        )
        self.assertIsNone(
            native_photo_frame_height_calibration(
                observed_height_source, scopes, members
            )
        )
        with self.assertRaises(ValueError):
            replace(
                calibration,
                height_hull_px=FiniteInterval(
                    calibration.height_hull_px.minimum,
                    calibration.height_hull_px.maximum - 0.1,
                ),
            )
        with self.assertRaises(ValueError):
            replace(
                calibration,
                donor_frame_ordinals=calibration.donor_frame_ordinals[:-1],
            )
        with self.assertRaises(ValueError):
            replace(
                calibration,
                member_observation_pairs=calibration.member_observation_pairs[:-1],
            )

    def test_partial_roles_need_two_other_frame_donors_and_same_scope_anchor(self):
        sequence, direct, _, scopes, fact = _partial_frame_fixture()
        self.assertEqual(
            scopes[0].domain.source_width_authority.supporting_frame_ordinals,
            (2, 3),
        )
        self.assertIs(scopes[0].domain.end.fact, fact)
        source, members, calibration = _calibration(scopes)
        anchor_cross = _single_side_fit(scopes[0])
        authority = frame_partial_role_aperture_authority(
            sequence,
            direct,
            scopes[0],
            anchor_cross,
            calibration,
        )
        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            authority.facts[0].basis,
            DirectRoleApertureDomainBasis.INDEPENDENT_NATIVE_FRAME_HEIGHT,
        )

        one_other_members = (
            members[0],
            members[1],
            (
                _direct_fit(
                    scopes[2],
                    FRAME_COORDINATES[4],
                    FRAME_COORDINATES[5],
                    qualified=False,
                    name="missing-third-donor",
                ),
            ),
        )
        limited = native_photo_frame_height_calibration(
            _source(), scopes, one_other_members
        )
        self.assertIsNotNone(limited)
        limited_authority = frame_partial_role_aperture_authority(
            sequence,
            direct,
            scopes[0],
            anchor_cross,
            limited,
        )
        self.assertEqual(limited_authority.state, EvidenceState.UNAVAILABLE)

        foreign_cross = _single_side_fit(scopes[1])
        with self.assertRaises(ValueError):
            frame_partial_role_aperture_authority(
                sequence,
                direct,
                scopes[0],
                foreign_cross,
                calibration,
            )

    def test_partial_native_joint_at_actual_trace_span_is_not_reference_only(self):
        sequence, direct, edges, scopes, fact = _partial_frame_fixture(
            trace_coordinates=(55, 72),
            trace_lattice=tuple(sorted(set(TRACE_LATTICE + (72,)))),
            edge_slope=0.08,
        )
        _, _, calibration = _calibration(scopes)
        anchor = _single_side_fit(scopes[0])
        angle = FiniteInterval(-4.0, 4.0)
        anchor_binding = replace(
            anchor.direct_bindings[0],
            fit_direction_interval_degrees=angle,
            full_direction_interval_degrees=angle,
            observed_direction_interval_degrees=angle,
        )
        anchor = replace(anchor, direct_bindings=(anchor_binding,))

        native_trace_span = FiniteInterval(
            float(min(fact.trace_coordinates_px)) - 0.5,
            float(max(fact.trace_coordinates_px)) + 0.5,
        )
        native_positions = native_sequence_projection(
            edges[1].effective_full_position_interval_px,
            edges[1].full_direction_interval_degrees,
            edges[1].reference_trace_px,
            edges[1].physical_line_region,
            native_trace_span,
        )
        reference_position = sequence.role_bindings[1].full_position_interval_px
        self.assertGreater(native_positions.maximum, reference_position.maximum + 1.0)
        self.assertGreater(
            edges[1].physical_line_region.project(72.0).maximum,
            reference_position.maximum + 1.0,
        )

        reference_projection = frame_binding_projection(
            anchor_binding,
            anchor.lane_reference_trace_px,
            reference_position,
        )
        reference_height = calibration.height_px
        reference_aperture = FiniteInterval(
            reference_projection.maximum,
            reference_projection.minimum + reference_height.minimum,
        )
        self.assertTrue(
            reference_aperture.contains(native_trace_span.minimum)
            and reference_aperture.contains(native_trace_span.maximum)
        )

        authority = frame_partial_role_aperture_authority(
            sequence,
            direct,
            scopes[0],
            anchor,
            calibration,
        )
        self.assertEqual(authority.state, EvidenceState.CONTRADICTED)
        self.assertEqual(
            authority.facts[0].failure_kind.value,
            "support_outside_aperture_domain",
        )

    def test_partial_proof_rejects_deleting_the_end_trace_from_the_original_fact(self):
        sequence, direct, _, scopes, fact = _partial_frame_fixture(
            trace_coordinates=(40, 55, 70),
        )
        _, _, calibration = _calibration(scopes)
        shortened = replace(
            fact,
            trace_coordinates_px=fact.trace_coordinates_px[:-1],
        )
        tampered_direct = replace(direct, facts=(shortened,))
        with self.assertRaisesRegex(ValueError, "complete original role fact"):
            frame_partial_role_aperture_authority(
                sequence,
                tampered_direct,
                scopes[0],
                _single_side_fit(scopes[0]),
                calibration,
            )

    def test_partial_role_rejects_format_height_only_and_one_pixel_overflow(self):
        sequence, direct, _, scopes, _ = _partial_frame_fixture()
        _, _, calibration = _calibration(scopes)
        cross = _single_side_fit(scopes[0])
        unavailable = frame_partial_role_aperture_authority(
            sequence, direct, scopes[0], cross, None
        )
        self.assertEqual(unavailable.state, EvidenceState.UNAVAILABLE)

        sequence, overflow, _, overflow_scopes, _ = _partial_frame_fixture(
            trace_coordinates=(40, 55, 80),
            trace_lattice=TRACE_LATTICE_WITH_TAIL,
        )
        _, _, overflow_calibration = _calibration(overflow_scopes)
        overflow_cross = _single_side_fit(overflow_scopes[0])
        contradicted = frame_partial_role_aperture_authority(
            sequence,
            overflow,
            overflow_scopes[0],
            overflow_cross,
            overflow_calibration,
        )
        self.assertEqual(contradicted.state, EvidenceState.CONTRADICTED)
        self.assertEqual(
            contradicted.facts[0].failure_kind.value,
            "support_outside_aperture_domain",
        )

    def test_global_direct_pair_still_uses_direct_aperture_basis(self):
        sequence, direct, _, scopes, _ = _partial_frame_fixture()
        cross = _direct_fit(
            scopes[0],
            FRAME_COORDINATES[0],
            FRAME_COORDINATES[1],
            selected_direction=placement_direction(),
            name="global-direct",
        )
        authority = frame_partial_role_aperture_authority(
            sequence, direct, scopes[0], cross, None
        )
        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            authority.facts[0].basis.value,
            "direct_aperture_pair",
        )
        self.assertNotEqual(
            authority.facts[0].basis.value,
            "independent_native_frame_height",
        )


if __name__ == "__main__":
    unittest.main()
