"""Contracts for projecting complete coherent texture votes onto old roles."""

import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np

from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, WorkspaceExtent
from x5crop.detection.photo_geometry.coherent_exterior_flanks import (
    measure_pairs, planned_pairs, verify_opposite_proposals,
)
from x5crop.detection.photo_geometry.coherent_sequence_roles import (
    project_coherent_sequence_roles,
)
from x5crop.detection.photo_geometry.measurement_model import (
    NATIVE_COHERENT_TEXTURE_REVISION,
    NativeBackgroundTexture,
    NativeBackgroundTextureQuery,
    PhotoBoundaryMeasurementField,
)
from x5crop.detection.photo_geometry.model import BoundaryRole, BoundaryAxis
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis,
    BoundaryEdgeObservation,
)
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.transition_peak_source import (
    TransitionPeakGroupSource, TransitionPeakReference, TransitionPeakTraceSource,
)


TRACE_LATTICE = (100, 101, 102, 103, 104, 105)


def _query(transition_id: str, trace: int, *, coherent_supported: bool = True):
    return NativeBackgroundTextureQuery(
        query_id=f"query:{transition_id}",
        boundary_axis=BoundaryAxis.X,
        trace_coordinate_px=trace,
        boundary_coordinate_px=200,
        source_extent=WorkspaceExtent(width=1000, height=1000),
        window_px=12,
        gap_px=2,
        trace_radius_px=3 if coherent_supported else 2,
    )


def _native_texture(
    transition_id: str,
    trace: int,
    direction: int,
    *,
    coherent_supported: bool = True,
):
    query = _query(transition_id, trace, coherent_supported=coherent_supported)
    if direction < 0:
        left, right = 10.0, 20.0
    elif direction > 0:
        left, right = 20.0, 10.0
    else:
        left = right = 10.0
    if coherent_supported:
        coherent_state = EvidenceState.SUPPORTED
        coherent_left, coherent_right = left, right
    else:
        coherent_state = EvidenceState.UNAVAILABLE
        coherent_left = coherent_right = None
    return NativeBackgroundTexture(
        query=query,
        state=EvidenceState.SUPPORTED,
        left_texture_mean=left,
        right_texture_mean=right,
        coherent_state=coherent_state,
        coherent_left_texture_mean=coherent_left,
        coherent_right_texture_mean=coherent_right,
        coherent_basis=NATIVE_COHERENT_TEXTURE_REVISION,
    )


def _point(transition_id: str, trace: int, direction: int, *, coherent_supported: bool = True):
    # These are the complete fields consumed by project_coherent_sequence_roles.
    return SimpleNamespace(
        transition_id=ObservationId(transition_id),
        trace_coordinate_px=trace,
        gradient_z=4.0,
        tone_z=4.0,
        texture_z=4.0,
        native_background_texture=_native_texture(
            transition_id,
            trace,
            direction,
            coherent_supported=coherent_supported,
        ),
    )


def _edge(
    edge_id: str,
    traces=TRACE_LATTICE,
    *,
    directions=None,
    roles=(BoundaryRole.END,),
    measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
    physical=True,
):
    traces = tuple(traces)
    directions = tuple(directions if directions is not None else (-1,) * len(traces))
    transition_ids = tuple(
        ObservationId(f"{edge_id}:transition:{index}")
        for index in range(len(directions))
    )
    return BoundaryEdgeObservation(
        observation_id=ObservationId(edge_id),
        run_id=f"run:{edge_id}",
        discovery_interval_px=FiniteInterval(90.0, 110.0),
        reference_trace_px=100.0,
        canonical_position_px=100.0,
        fit_position_interval_px=FiniteInterval(99.0, 101.0),
        full_position_interval_px=FiniteInterval(90.0, 110.0),
        transition_ids=transition_ids,
        trace_coordinates_px=traces,
        polarity=-1,
        support_fraction=1.0,
        continuous_support_fraction=1.0,
        fit_residual_px=0.0,
        canonical_direction_degrees=0.0,
        fit_direction_interval_degrees=FiniteInterval(-1.0, 1.0),
        full_direction_interval_degrees=FiniteInterval(-2.0, 2.0),
        measurement_basis=measurement_basis,
        qualified_anchor_roles=tuple(roles),
        physical_line_region=(
            PhysicalLineRegion(100.0, ((100.0, 0.0), (101.0, 0.0)))
            if physical
            else None
        ),
    )


def _raw_for_edge(
    edge,
    directions=None,
    *,
    coherent_supported=True,
    omit=None,
    duplicate_trace=False,
):
    directions = tuple(directions if directions is not None else (-1,) * len(edge.transition_ids))
    raw = {}
    for index, transition_id in enumerate(edge.transition_ids):
        if omit is not None and transition_id == omit:
            continue
        if duplicate_trace:
            trace = edge.trace_coordinates_px[0] if index < 2 else edge.trace_coordinates_px[index - 1]
        else:
            trace = edge.trace_coordinates_px[index % len(edge.trace_coordinates_px)]
        raw[transition_id] = _point(
            str(transition_id),
            trace,
            directions[index],
            coherent_supported=coherent_supported,
        )
    return raw


def _balanced_peak_measurement(edge, *, blocked_traces=(), distinct_source=False, gradient_delta=0.0):
    groups = []
    points = []
    partners = []
    for identity, trace in zip(edge.transition_ids, edge.trace_coordinates_px, strict=True):
        source = TransitionPeakTraceSource(
            "registered-source", WorkspaceExtent(1000, 1000), BoundaryAxis.X,
            trace, (20, 980), 12, 2, 4.0, 3.0, "a" * 64,
        )
        partner = ObservationId(f"partner:{trace}")
        partners.append(partner)
        for point_id, coordinate, polarity, direction in (
            (partner, 197, 1, -1), (identity, 200, -1, 1),
        ):
            point_source = replace(source, signal_sha256="b" * 64) if distinct_source and polarity == 1 else source
            group = TransitionPeakGroupSource(
                point_source, (20, 980), (coordinate, coordinate),
                ((polarity, (coordinate,)),), (coordinate,), "gradient", False,
            )
            point = _point(str(point_id), trace, direction)
            if polarity == 1:
                point.gradient_z += gradient_delta
            point.peak_source = TransitionPeakReference(group.primitive_id, 0, coordinate, polarity)
            native = point.native_background_texture
            native_query = replace(native.query, query_id="registered-query", boundary_coordinate_px=coordinate)
            point.native_background_texture = replace(native, query=native_query)
            if polarity == -1:
                point.native_background_texture = replace(
                    point.native_background_texture,
                    left_texture_mean=30.0, right_texture_mean=20.0,
                    coherent_left_texture_mean=30.0, coherent_right_texture_mean=20.0,
                )
            points.append(point)
            groups.append(group)
        if trace in blocked_traces:
            groups.append(TransitionPeakGroupSource(
                source, (20, 980), (198, 198), (), (198,), "secondary", False,
            ))
    return SimpleNamespace(transitions=tuple(points), peak_source_groups=tuple(groups)), tuple(partners)


class CoherentSequenceRolesContractTest(unittest.TestCase):
    def test_opposite_role_uses_texture_outside_the_complete_transition(self):
        edge = _edge("edge:wide-transition")
        raw = _raw_for_edge(edge, directions=(-1,) * len(TRACE_LATTICE))
        for point in raw.values():
            point.query_id = point.native_background_texture.query.query_id
            point.physical_position_interval_px = FiniteInterval(180.5, 220.5)
        proposed = project_coherent_sequence_roles((edge,), raw, TRACE_LATTICE)
        self.assertEqual(proposed[0].qualified_anchor_roles, (BoundaryRole.START, BoundaryRole.END))

        pixels = np.full((1000, 1000, 3), 32768, dtype=np.uint16)
        pixels[:, :180] = (np.arange(180, dtype=np.uint16) * 100)[None, :, None]
        field = PhotoBoundaryMeasurementField(np.zeros((1000, 1000), dtype=np.uint8), "horizontal", source_rgb=pixels)
        pairs = measure_pairs(planned_pairs(raw, (edge,), proposed), field)
        self.assertEqual(len(pairs), len(TRACE_LATTICE))
        self.assertTrue(all(pair.intervals == ((165, 178), (224, 237)) for pair in pairs))
        self.assertTrue(all(pair.preference == 1 for pair in pairs))
        self.assertEqual(verify_opposite_proposals((edge,), proposed, raw, TRACE_LATTICE, pairs), (edge,))

        equal_texture = tuple(replace(pair, left=pair.right) for pair in pairs)
        self.assertEqual(verify_opposite_proposals((edge,), proposed, raw, TRACE_LATTICE, equal_texture), proposed)
        shifted = (replace(pairs[0], intervals=((166, 179), (224, 237))), *pairs[1:])
        with self.assertRaisesRegex(ValueError, "original source footprint"):
            verify_opposite_proposals((edge,), proposed, raw, TRACE_LATTICE, shifted)

    def test_shared_derivative_sample_uses_only_exterior_kernels(self):
        edge = _edge("edge:ridge")
        measurement, _ = _balanced_peak_measurement(edge, blocked_traces=TRACE_LATTICE[:2])
        raw = {point.transition_id: point for point in measurement.transitions}

        self.assertEqual(project_coherent_sequence_roles((edge,), raw, TRACE_LATTICE), (edge,))
        projected, = project_coherent_sequence_roles(
            (edge,), raw, TRACE_LATTICE, measurements=(measurement,),
        )
        self.assertEqual(projected, replace(edge, qualified_anchor_roles=(BoundaryRole.START, BoundaryRole.END)))

    def test_ambiguous_peaks_remain_unknown_in_the_full_lattice(self):
        edge = _edge("edge:ambiguous-ridge")
        cases = ({"blocked_traces": TRACE_LATTICE[:3]}, {"distinct_source": True}, {"gradient_delta": 1.0})
        for options in cases:
            with self.subTest(options=options):
                measurement, _ = _balanced_peak_measurement(edge, **options)
                raw = {point.transition_id: point for point in measurement.transitions}
                self.assertEqual(project_coherent_sequence_roles(
                    (edge,), raw, TRACE_LATTICE, measurements=(measurement,),
                ), (edge,))

    def test_paired_kernels_are_unavailable_when_both_responses_support_edges(self):
        edge = _edge("edge:already-owned")
        measurement, partners = _balanced_peak_measurement(edge)
        other = replace(_edge("edge:partner", roles=(BoundaryRole.START,)), transition_ids=partners)
        raw = {point.transition_id: point for point in measurement.transitions}

        self.assertEqual(project_coherent_sequence_roles(
            (edge, other), raw, TRACE_LATTICE, measurements=(measurement,),
        ), (edge, other))

    def test_complete_lattice_and_two_independent_region_majorities_add_role_only(self):
        edge = _edge("edge:complete", directions=(-1, -1, -1, -1, 1, 1))
        raw = _raw_for_edge(edge, directions=(-1, -1, -1, -1, 1, 1))
        projected = project_coherent_sequence_roles((edge,), raw, TRACE_LATTICE)[0]

        self.assertEqual(
            projected.qualified_anchor_roles,
            (BoundaryRole.START, BoundaryRole.END),
        )
        self.assertEqual(
            replace(projected, qualified_anchor_roles=edge.qualified_anchor_roles),
            edge,
        )

    def test_strict_global_majority_and_two_independent_regions_are_both_required(self):
        cases = (
            # Global tie: no role vote.
            ((-1, -1, 1, 1, -1, 1), "global-tie"),
            # START has a strict global majority, but only region 0 has a
            # strict local majority; regions 1 and 2 are ties.
            ((-1, -1, -1, 1, 1, -1), "one-region"),
        )
        for directions, suffix in cases:
            with self.subTest(case=suffix):
                edge = _edge(f"edge:{suffix}", directions=directions, roles=())
                raw = _raw_for_edge(edge, directions=directions)
                projected = project_coherent_sequence_roles((edge,), raw, TRACE_LATTICE)[0]
                self.assertEqual(projected, edge)

    def test_missing_parent_or_coherent_measurement_does_not_add_role(self):
        edge = _edge("edge:missing", directions=(-1, -1, -1, -1, 1, 1), roles=())
        missing_parent = edge.transition_ids[0]
        raw = _raw_for_edge(edge, directions=(-1, -1, -1, -1, 1, 1), omit=missing_parent)
        self.assertEqual(project_coherent_sequence_roles((edge,), raw, TRACE_LATTICE)[0], edge)

        unavailable_edge = _edge("edge:unavailable", directions=(-1, -1, -1, -1, 1, 1), roles=())
        unavailable_raw = _raw_for_edge(
            unavailable_edge,
            directions=(-1, -1, -1, -1, 1, 1),
        )
        unavailable_id = unavailable_edge.transition_ids[0]
        unavailable_raw[unavailable_id] = _point(
            str(unavailable_id),
            TRACE_LATTICE[0],
            -1,
            coherent_supported=False,
        )
        self.assertEqual(
            project_coherent_sequence_roles((unavailable_edge,), unavailable_raw, TRACE_LATTICE)[0],
            unavailable_edge,
        )

    def test_same_trace_parent_conflict_is_unknown_not_an_alias_vote(self):
        edge = _edge(
            "edge:trace-conflict",
            directions=(-1, 1, -1, -1, 1, 1, -1),
            roles=(),
        )
        raw = _raw_for_edge(
            edge,
            directions=(-1, 1, -1, -1, 1, 1, -1),
            duplicate_trace=True,
        )
        self.assertEqual(project_coherent_sequence_roles((edge,), raw, TRACE_LATTICE)[0], edge)

    def test_one_weak_original_parent_cannot_be_dropped_to_gain_a_role(self):
        edge = _edge('edge:weak-parent', roles=())
        for field, value in (('gradient_z', 0.0), ('tone_z', 0.0)):
            with self.subTest(field=field):
                raw = _raw_for_edge(edge)
                parent = raw[edge.transition_ids[0]]
                setattr(parent, field, value)
                if field == 'tone_z':
                    parent.texture_z = 0.0
                self.assertEqual(project_coherent_sequence_roles((edge,), raw, TRACE_LATTICE), (edge,))

    def test_insufficient_registered_votes_or_small_lattice_does_not_add_role(self):
        missing_trace_edge = _edge(
            "edge:missing-trace",
            traces=TRACE_LATTICE[:3],
            directions=(-1, -1, -1),
            roles=(),
        )
        missing_trace_raw = _raw_for_edge(
            missing_trace_edge,
            directions=(-1, -1, -1),
        )
        self.assertEqual(
            project_coherent_sequence_roles((missing_trace_edge,), missing_trace_raw, TRACE_LATTICE)[0],
            missing_trace_edge,
        )

        incomplete_lattice_edge = _edge(
            "edge:incomplete-lattice",
            traces=(100, 101),
            directions=(-1, -1),
            roles=(),
        )
        incomplete_raw = _raw_for_edge(
            incomplete_lattice_edge,
            directions=(-1, -1),
        )
        self.assertEqual(
            project_coherent_sequence_roles(
                (incomplete_lattice_edge,), incomplete_raw, (100, 101)
            )[0],
            incomplete_lattice_edge,
        )

    def test_spanning_native_line_keeps_missing_rows_in_the_complete_denominator(self):
        lattice = tuple(range(100, 220, 10))
        traces = tuple(lattice[index] for index in (2, 4, 5, 6, 7, 8, 9, 10, 11))
        directions = (-1, 1, 1, 1, 1, 1, 1, 1, -1)
        edge = _edge('edge:spanning-incomplete', traces=traces, roles=(BoundaryRole.START,),
                     directions=directions)
        raw = _raw_for_edge(edge, directions=directions)
        projected = project_coherent_sequence_roles((edge,), raw, lattice)[0]
        self.assertEqual(projected.qualified_anchor_roles, (BoundaryRole.START, BoundaryRole.END))
        self.assertEqual(replace(projected, qualified_anchor_roles=edge.qualified_anchor_roles), edge)

        # Six favorable observed rows out of nine would be a majority if the
        # three missing rows disappeared. Six out of twelve is a global tie.
        tied = (0, 1, 1, 1, 0, 1, 1, 1, 0)
        self.assertEqual(project_coherent_sequence_roles((edge,), _raw_for_edge(edge, directions=tied), lattice),
                         (edge,))

    def test_regional_majorities_also_include_unknown_registered_rows(self):
        lattice = tuple(range(100, 220, 10))
        traces = tuple(lattice[index] for index in (1, 2, 3, 5, 7, 8, 9, 10, 11))
        directions = (1, 1, 1, 1, 1, 1, 1, -1, -1)
        edge = _edge('edge:regional-incomplete', traces=traces, roles=(), directions=directions)
        self.assertEqual(project_coherent_sequence_roles((edge,), _raw_for_edge(edge, directions=directions),
                                                        lattice), (edge,))

    def test_high_vote_count_without_source_spanning_coverage_still_cannot_add_a_role(self):
        lattice = tuple(range(100, 220, 10))
        traces = lattice[3:]
        edge = _edge('edge:non-spanning-high-votes', traces=traces, roles=(), directions=(1,)*len(traces))
        self.assertEqual(project_coherent_sequence_roles((edge,), _raw_for_edge(edge, directions=(1,)*len(traces)),
                                                        lattice), (edge,))

    def test_no_physical_domain_or_non_direct_basis_does_not_add_role(self):
        no_domain = _edge(
            "edge:no-domain",
            directions=(-1, -1, -1, -1, 1, 1),
            roles=(),
            physical=False,
        )
        no_domain_raw = _raw_for_edge(no_domain, directions=(-1, -1, -1, -1, 1, 1))
        self.assertEqual(
            project_coherent_sequence_roles((no_domain,), no_domain_raw, TRACE_LATTICE)[0],
            no_domain,
        )

        non_direct = _edge(
            "edge:non-direct",
            directions=(-1, -1, -1, -1, 1, 1),
            roles=(),
            measurement_basis=BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )
        non_direct_raw = _raw_for_edge(non_direct, directions=(-1, -1, -1, -1, 1, 1))
        self.assertEqual(
            project_coherent_sequence_roles((non_direct,), non_direct_raw, TRACE_LATTICE)[0],
            non_direct,
        )

    def test_projection_does_not_create_photo_or_ordinal_authority(self):
        edge = _edge(
            "edge:authority-boundary",
            directions=(-1, -1, -1, -1, 1, 1),
            roles=(),
        )
        raw = _raw_for_edge(edge, directions=(-1, -1, -1, -1, 1, 1))
        projected = project_coherent_sequence_roles((edge,), raw, TRACE_LATTICE)[0]

        self.assertEqual(projected.qualified_anchor_roles, (BoundaryRole.START,))
        self.assertEqual(projected.observation_id, edge.observation_id)
        self.assertEqual(projected.transition_ids, edge.transition_ids)
        self.assertEqual(projected.trace_coordinates_px, edge.trace_coordinates_px)
        self.assertEqual(projected.canonical_position_px, edge.canonical_position_px)
        self.assertEqual(projected.polarity, edge.polarity)
        self.assertNotIn(BoundaryRole.TOP, projected.qualified_anchor_roles)
        self.assertNotIn(BoundaryRole.BOTTOM, projected.qualified_anchor_roles)
        self.assertEqual(
            replace(projected, qualified_anchor_roles=edge.qualified_anchor_roles),
            edge,
        )


if __name__ == "__main__":
    unittest.main()
