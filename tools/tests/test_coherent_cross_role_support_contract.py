"""Contracts for Cross coherent side evidence and replay identity."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.coherent_boundary_roles import (
    PreparedCoherentTraceLattice,
)
from x5crop.detection.photo_geometry.coherent_cross_roles import (
    CoherentCrossRoleWork,
    CoherentCrossRolePoint,
    CoherentCrossRoleSupport,
    build_coherent_cross_role_support,
    project_coherent_cross_roles,
)
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.measurement_model import (
    NATIVE_COHERENT_TEXTURE_REVISION,
    NativeBackgroundTexture,
    NativeBackgroundTextureQuery,
    PhotoBoundaryCoverageReceipt,
    PhotoBoundaryMeasurementQuery,
    PhotoBoundaryMeasurementSet,
    PhotoBoundaryTransition,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.template_cross_model import CrossRoleBinding


TRACE_LATTICE = tuple(range(100, 321, 20))
SOURCE_EXTENT = WorkspaceExtent(width=1000, height=1000)
PHYSICAL_LINE = PhysicalLineRegion(
    200.0,
    ((190.0, 0.0), (210.0, 0.0)),
)


def _query(role: BoundaryRole) -> PhotoBoundaryMeasurementQuery:
    return PhotoBoundaryMeasurementQuery(
        query_id=f"cross:query:{role.value}",
        registration_index=0,
        lane_id="cross:lane",
        purpose=(
            QueryPurpose.TOP_CORRIDOR
            if role == BoundaryRole.TOP
            else QueryPurpose.BOTTOM_CORRIDOR
        ),
        boundary_axis=BoundaryAxis.Y,
        trace_positions_px=TRACE_LATTICE,
        search_intervals_px=(FiniteInterval(100.0, 900.0),) * len(TRACE_LATTICE),
        transition_ownership_intervals_px=(
            FiniteInterval(100.0, 900.0),
        )
        * len(TRACE_LATTICE),
        expected_support_px=900.0,
        boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
        trace_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
        measurement_halo_px=5,
        registration_provenance_ids=(f"cross:registration:{role.value}",),
    )


def _native_texture(
    query_id: str,
    trace: int,
    coherent_direction: int,
    *,
    coherent_supported: bool = True,
):
    texture_query = NativeBackgroundTextureQuery(
        query_id=query_id,
        boundary_axis=BoundaryAxis.Y,
        trace_coordinate_px=trace,
        boundary_coordinate_px=200,
        source_extent=SOURCE_EXTENT,
        window_px=12,
        gap_px=2,
        trace_radius_px=3 if coherent_supported else 2,
    )
    # Keep the raw native-16 preference opposite to the coherent preference;
    # both facts must remain available without replacing the original object.
    raw_direction = -coherent_direction
    raw_left, raw_right = (10.0, 20.0) if raw_direction < 0 else (20.0, 10.0)
    coherent_left, coherent_right = (
        (10.0, 20.0) if coherent_direction < 0 else (20.0, 10.0)
    )
    return NativeBackgroundTexture(
        query=texture_query,
        state=EvidenceState.SUPPORTED,
        left_texture_mean=raw_left,
        right_texture_mean=raw_right,
        coherent_state=(
            EvidenceState.SUPPORTED
            if coherent_supported
            else EvidenceState.UNAVAILABLE
        ),
        coherent_left_texture_mean=(coherent_left if coherent_supported else None),
        coherent_right_texture_mean=(coherent_right if coherent_supported else None),
        coherent_basis=NATIVE_COHERENT_TEXTURE_REVISION,
    )


def _transition(
    query_id: str,
    trace: int,
    index: int,
    coherent_direction: int,
    *,
    coherent_supported: bool = True,
):
    raw_direction = -coherent_direction
    raw_left, raw_right = (10.0, 20.0) if raw_direction < 0 else (20.0, 10.0)
    return PhotoBoundaryTransition(
        transition_id=ObservationId(f"cross:transition:{query_id}:{index}"),
        query_id=query_id,
        trace_ordinal=index,
        trace_coordinate_px=trace,
        canonical_coordinate_px=200.0,
        localization_interval_px=FiniteInterval(199.0, 201.0),
        physical_position_interval_px=FiniteInterval(199.0, 201.0),
        gradient_z=4.0,
        tone_z=4.0,
        texture_z=4.0,
        left_tone_mean=raw_left,
        right_tone_mean=raw_right,
        left_texture_mean=raw_left,
        right_texture_mean=raw_right,
        polarity=1,
        peak_width_px=1.0,
        prominence=4.0,
        local_noise=1.0,
        texture_sample_coordinate_px=200,
        native_background_texture=_native_texture(
            query_id,
            trace,
            coherent_direction,
            coherent_supported=coherent_supported,
        ),
    )


def _point(
    query_id: str,
    trace: int,
    index: int,
    coherent_direction: int,
    *,
    coherent_supported: bool = True,
):
    return CoherentCrossRolePoint.from_transition(
        _transition(
            query_id,
            trace,
            index,
            coherent_direction,
            coherent_supported=coherent_supported,
        )
    )


def _observation(
    role: BoundaryRole,
    points: tuple[CoherentCrossRolePoint, ...],
    *,
    traces=None,
    observation_id: ObservationId | None = None,
):
    return SimpleNamespace(
        observation_id=observation_id or ObservationId(f"cross:observation:{role.value}"),
        role=role,
        transition_ids=tuple(point.transition_id for point in points),
        trace_coordinates_px=(
            TRACE_LATTICE if traces is None else tuple(traces)
        ),
        physical_line_region=PHYSICAL_LINE,
    )


def _fixture(
    role: BoundaryRole,
    *,
    traces=TRACE_LATTICE,
    directions=None,
    coherent_supported=True,
):
    query = _query(role)
    direction = -1 if role == BoundaryRole.TOP else 1
    traces = tuple(traces)
    if directions is None:
        directions = (direction,) * len(traces)
    if isinstance(coherent_supported, bool):
        coherent_supported = (coherent_supported,) * len(traces)
    points = tuple(
        _point(
            query.query_id,
            trace,
            index,
            item_direction,
            coherent_supported=item_supported,
        )
        for index, (trace, item_direction, item_supported) in enumerate(
            zip(traces, directions, coherent_supported, strict=True)
        )
    )
    return (
        query,
        _observation(role, points, traces=traces),
        points,
        PreparedCoherentTraceLattice.from_traces(TRACE_LATTICE),
    )


def _support(observation, query, points, lattice):
    return CoherentCrossRoleSupport(
        observation.observation_id,
        observation.role,
        query,
        lattice,
        observation.transition_ids,
        observation.trace_coordinates_px,
        observation.physical_line_region,
        points,
    )


def _measurement(role: BoundaryRole) -> PhotoBoundaryMeasurementSet:
    query = _query(role)
    direction = -1 if role == BoundaryRole.TOP else 1
    transitions = tuple(
        _transition(query.query_id, trace, index, direction)
        for index, trace in enumerate(TRACE_LATTICE)
    )
    coverage = PhotoBoundaryCoverageReceipt(
        query_id=query.query_id,
        registered_trace_count=len(TRACE_LATTICE),
        completed_trace_count=len(TRACE_LATTICE),
        registered_coordinate_count=len(TRACE_LATTICE),
        completed_coordinate_count=len(TRACE_LATTICE),
        pixel_query_count=len(TRACE_LATTICE),
        streaming_block_count=1,
        peak_temporary_bytes=4096,
        complete=True,
        native_texture_query_count=len(TRACE_LATTICE),
        native_texture_completed_count=len(TRACE_LATTICE),
        native_texture_pixel_query_count=len(TRACE_LATTICE),
    )
    return PhotoBoundaryMeasurementSet(
        query=query,
        state=EvidenceState.SUPPORTED,
        transitions=transitions,
        cross_height_transitions=(),
        coverage=coverage,
    )


def _binding(role: BoundaryRole) -> CrossRoleBinding:
    coordinate = 180.0 if role == BoundaryRole.TOP else 220.0
    interval = FiniteInterval.exact(coordinate)
    return CrossRoleBinding(
        role=role,
        run_id=f"cross:run:{role.value}",
        observation_id=ObservationId(f"cross:observation:{role.value}"),
        coordinate_interval_px=interval,
        trace_coordinates_px=TRACE_LATTICE,
        support_fraction=1.0,
        continuous_support_fraction=1.0,
        fit_residual_px=0.0,
        fit_interval_px=interval,
        full_interval_px=interval,
        canonical_direction_degrees=0.0,
        fit_direction_interval_degrees=FiniteInterval(-0.2, 0.2),
        full_direction_interval_degrees=FiniteInterval(-0.2, 0.2),
        independent_support_region_count=3,
        source_spanning_continuous=True,
        role_authorized=False,
        physical_line_region=PHYSICAL_LINE,
    )


def _batch_fixture():
    measurements = (
        _measurement(BoundaryRole.TOP),
        _measurement(BoundaryRole.BOTTOM),
    )
    observations = tuple(
        _observation(
            role,
            tuple(
                CoherentCrossRolePoint.from_transition(item)
                for item in measurement.transitions
            ),
        )
        for role, measurement in zip(
            (BoundaryRole.TOP, BoundaryRole.BOTTOM),
            measurements,
            strict=True,
        )
    )
    bindings = tuple(_binding(role) for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM))
    return observations, bindings, measurements


def _assert_no_coherent_prefix(test_case, projected, original, work):
    test_case.assertEqual(projected, original)
    test_case.assertTrue(work.bound_exceeded)
    test_case.assertTrue(work.planning_complete)
    test_case.assertEqual(work.input_observation_ids, tuple(item.observation_id for item in original))
    test_case.assertEqual(work.observation_counts, (1, 1))
    test_case.assertEqual(work.parent_reference_counts, (len(TRACE_LATTICE),) * 2)
    test_case.assertEqual(work.planning_value_visit_bound, work.requested_planning_value_visit_bound)
    test_case.assertGreater(work.requested_projection_value_visit_bound, 0)
    test_case.assertEqual(work.projection_value_visit_bound, 0)
    test_case.assertEqual(work.retained_byte_bound, 2048 + 128 * len(original))
    test_case.assertEqual(work.peak_temporary_byte_bound,
                          work.retained_byte_bound + 4096 + 256 * len(original))
    test_case.assertEqual(work.qualified_observation_count, 0)
    test_case.assertTrue(all(item.coherent_role_support is None for item in projected))


class CoherentCrossRoleSupportContractTest(unittest.TestCase):
    def test_complete_top_and_bottom_support_are_symmetric_and_preserve_native_facts(self):
        for role, direction in ((BoundaryRole.TOP, -1), (BoundaryRole.BOTTOM, 1)):
            with self.subTest(role=role):
                query, observation, points, lattice = _fixture(role)
                support = build_coherent_cross_role_support(
                    observation, query, points, lattice
                )

                self.assertIsNotNone(support)
                self.assertEqual(support.role, role)
                native = points[0].native_background_texture
                self.assertEqual(native.background_preference_side, -direction)
                self.assertEqual(native.coherent_background_preference_side, direction)
                self.assertIs(support.points[0].native_background_texture, native)

    def test_missing_or_mismatched_original_parent_identity_is_rejected(self):
        query, observation, points, lattice = _fixture(BoundaryRole.TOP)
        self.assertIsNone(
            build_coherent_cross_role_support(
                observation, query, points[:-1], lattice
            )
        )

        with self.assertRaises(ValueError):
            build_coherent_cross_role_support(
                observation,
                query,
                (points[1], points[0], *points[2:]),
                lattice,
            )
        wrong_id = replace(points[0], transition_id=ObservationId("cross:wrong-id"))
        with self.assertRaises(ValueError):
            build_coherent_cross_role_support(
                observation,
                query,
                (wrong_id, *points[1:]),
                lattice,
            )

    def test_query_axis_purpose_and_lattice_mismatches_are_rejected(self):
        query, observation, points, lattice = _fixture(BoundaryRole.TOP)
        wrong_purpose = replace(query, purpose=QueryPurpose.BOTTOM_CORRIDOR)
        with self.assertRaises(ValueError):
            _support(observation, wrong_purpose, points, lattice)

        wrong_axis = replace(query, boundary_axis=BoundaryAxis.X)
        with self.assertRaises(ValueError):
            _support(observation, wrong_axis, points, lattice)

        shifted_lattice = PreparedCoherentTraceLattice.from_traces(
            tuple(trace + 1 for trace in TRACE_LATTICE)
        )
        with self.assertRaises(ValueError):
            _support(observation, query, points, shifted_lattice)

        with self.assertRaises(ValueError):
            PreparedCoherentTraceLattice(
                traces=TRACE_LATTICE,
                region_indices=(0,) * len(TRACE_LATTICE),
            )

    def test_weak_or_unavailable_parent_returns_no_support(self):
        query, observation, points, lattice = _fixture(BoundaryRole.TOP)
        weak = replace(points[0], gradient_z=2.0)
        self.assertIsNone(
            build_coherent_cross_role_support(
                observation, query, (weak, *points[1:]), lattice
            )
        )

        unavailable_query, unavailable_observation, unavailable_points, lattice = _fixture(
            BoundaryRole.TOP,
            coherent_supported=(False,) + (True,) * (len(TRACE_LATTICE) - 1),
        )
        self.assertIsNone(
            build_coherent_cross_role_support(
                unavailable_observation,
                unavailable_query,
                unavailable_points,
                lattice,
            )
        )

    def test_same_trace_conflict_and_complete_denominator_ties_are_rejected(self):
        alias_traces = (TRACE_LATTICE[0], TRACE_LATTICE[0], *TRACE_LATTICE[1:])
        alias_directions = (-1, 1) + (-1,) * (len(TRACE_LATTICE) - 1)
        query, _, alias_points, lattice = _fixture(
            BoundaryRole.TOP,
            traces=alias_traces,
            directions=alias_directions,
        )
        alias_observation = _observation(BoundaryRole.TOP, alias_points)
        self.assertIsNone(
            build_coherent_cross_role_support(
                alias_observation, query, alias_points, lattice
            )
        )

        tie_directions = (-1,) * 6 + (1,) * 6
        tie_query, tie_observation, tie_points, lattice = _fixture(
            BoundaryRole.TOP,
            directions=tie_directions,
        )
        self.assertIsNone(
            build_coherent_cross_role_support(
                tie_observation, tie_query, tie_points, lattice
            )
        )

        regional_tie_directions = (-1,) * 4 + (-1, -1, 1, 1) + (-1, -1, 1, 1)
        regional_query, regional_observation, regional_points, lattice = _fixture(
            BoundaryRole.TOP,
            directions=regional_tie_directions,
        )
        self.assertIsNone(
            build_coherent_cross_role_support(
                regional_observation,
                regional_query,
                regional_points,
                lattice,
            )
        )

    def test_non_source_spanning_high_votes_are_rejected(self):
        edge_traces = TRACE_LATTICE[3:]
        query, observation, points, lattice = _fixture(
            BoundaryRole.TOP,
            traces=edge_traces,
        )
        self.assertIsNone(
            build_coherent_cross_role_support(observation, query, points, lattice)
        )

        no_line_observation = SimpleNamespace(
            observation_id=observation.observation_id,
            role=observation.role,
            transition_ids=observation.transition_ids,
            trace_coordinates_px=observation.trace_coordinates_px,
            physical_line_region=None,
        )
        self.assertIsNone(
            build_coherent_cross_role_support(
                no_line_observation,
                query,
                points,
                lattice,
            )
        )

    def test_matches_binding_requires_original_id_role_traces_and_geometry(self):
        query, observation, points, lattice = _fixture(BoundaryRole.TOP)
        support = build_coherent_cross_role_support(observation, query, points, lattice)
        self.assertIsNotNone(support)

        def binding(**updates):
            values = {
                "observation_id": observation.observation_id,
                "role": observation.role,
                "trace_coordinates_px": observation.trace_coordinates_px,
                "physical_line_region": observation.physical_line_region,
            }
            values.update(updates)
            return SimpleNamespace(**values)

        self.assertTrue(support.matches_binding(binding()))
        self.assertFalse(
            support.matches_binding(binding(observation_id=ObservationId("cross:other")))
        )
        self.assertFalse(support.matches_binding(binding(role=BoundaryRole.BOTTOM)))
        self.assertFalse(
            support.matches_binding(binding(trace_coordinates_px=TRACE_LATTICE[:-1]))
        )
        self.assertFalse(
            support.matches_binding(
                binding(
                    physical_line_region=PhysicalLineRegion(
                        200.0,
                        ((191.0, 0.0), (211.0, 0.0)),
                    )
                )
            )
        )

    def test_non_cross_role_is_not_authorized(self):
        query, observation, points, lattice = _fixture(BoundaryRole.TOP)
        observation = _observation(BoundaryRole.START, points)
        self.assertIsNone(
            build_coherent_cross_role_support(observation, query, points, lattice)
        )

    def test_whole_two_query_projection_adds_typed_proofs_without_changing_raw_bindings(self):
        observations, bindings, measurements = _batch_fixture()
        projected, work = project_coherent_cross_roles(
            observations,
            bindings,
            measurements,
            maximum_value_visits=1_000_000,
            maximum_temporary_bytes=1_000_000,
        )

        self.assertIsInstance(work, CoherentCrossRoleWork)
        self.assertFalse(work.bound_exceeded)
        self.assertTrue(work.planning_complete)
        self.assertEqual(work.query_ids, tuple(item.query.query_id for item in measurements))
        self.assertEqual(work.input_observation_ids, tuple(item.observation_id for item in observations))
        self.assertEqual(work.raw_transition_counts, (len(TRACE_LATTICE),) * 2)
        self.assertEqual(work.trace_counts, (len(TRACE_LATTICE),) * 2)
        self.assertEqual(work.observation_counts, (1, 1))
        self.assertEqual(work.parent_reference_counts, (len(TRACE_LATTICE),) * 2)
        self.assertEqual(work.planning_value_visit_bound, work.requested_planning_value_visit_bound)
        self.assertEqual(work.projection_value_visit_bound, work.requested_projection_value_visit_bound)
        self.assertEqual(
            work.value_visit_bound,
            work.requested_planning_value_visit_bound
            + work.requested_projection_value_visit_bound,
        )
        self.assertEqual(work.qualified_observation_count, 2)
        self.assertGreater(work.requested_retained_byte_bound, 0)
        self.assertGreater(work.requested_scratch_byte_bound, 0)
        self.assertLessEqual(work.retained_byte_bound, work.requested_retained_byte_bound)
        self.assertLessEqual(work.peak_temporary_byte_bound, work.requested_retained_byte_bound + work.requested_scratch_byte_bound)

        for original, result in zip(bindings, projected, strict=True):
            self.assertFalse(original.role_authorized)
            self.assertEqual(original.independent_support_region_count, 3)
            self.assertTrue(original.source_spanning_continuous)
            self.assertEqual(original.physical_line_region, PHYSICAL_LINE)
            self.assertFalse(result.role_authorized)
            self.assertEqual(result.coordinate_interval_px, original.coordinate_interval_px)
            self.assertEqual(result.fit_interval_px, original.fit_interval_px)
            self.assertEqual(result.full_interval_px, original.full_interval_px)
            self.assertEqual(result.trace_coordinates_px, original.trace_coordinates_px)
            self.assertEqual(result.physical_line_region, original.physical_line_region)
            self.assertIsInstance(result.coherent_role_support, CoherentCrossRoleSupport)
            self.assertTrue(result.coherent_role_support.matches_binding(result))

    def test_planning_or_metadata_preflight_records_no_input_or_favorable_prefix(self):
        observations, bindings, measurements = _batch_fixture()
        for visits, memory in ((0, 1_000_000), (1_000_000, 0)):
            with self.subTest(visits=visits, memory=memory):
                projected, work = project_coherent_cross_roles(
                    observations, bindings, measurements,
                    maximum_value_visits=visits, maximum_temporary_bytes=memory,
                )
                self.assertEqual(projected, bindings)
                self.assertTrue(work.bound_exceeded)
                self.assertFalse(work.planning_complete)
                self.assertGreater(work.requested_planning_value_visit_bound, 0)
                self.assertEqual(work.planning_value_visit_bound, 0)
                self.assertEqual(work.requested_projection_value_visit_bound, 0)
                self.assertEqual(work.input_observation_ids, ())
                self.assertEqual(work.observation_counts, (0, 0))
                self.assertEqual(work.parent_reference_counts, (0, 0))
                self.assertEqual(work.qualified_observation_count, 0)
                self.assertEqual(work.retained_byte_bound, 0)
                self.assertEqual(work.peak_temporary_byte_bound, 0)
                self.assertEqual(work.value_visit_bound, 0)
                self.assertTrue(all(item.coherent_role_support is None for item in projected))

    def test_projection_and_memory_budget_failures_keep_paid_planning_and_full_requested_bounds(self):
        observations, bindings, measurements = _batch_fixture()
        _projected, complete_work = project_coherent_cross_roles(
            observations,
            bindings,
            measurements,
            maximum_value_visits=1_000_000,
            maximum_temporary_bytes=1_000_000,
        )

        projection_limited, projection_work = project_coherent_cross_roles(
            observations,
            bindings,
            measurements,
            maximum_value_visits=(
                complete_work.requested_planning_value_visit_bound
                + complete_work.requested_projection_value_visit_bound
                - 1
            ),
            maximum_temporary_bytes=1_000_000,
        )
        _assert_no_coherent_prefix(
            self,
            projection_limited,
            bindings,
            projection_work,
        )

        memory_limited, memory_work = project_coherent_cross_roles(
            observations,
            bindings,
            measurements,
            maximum_value_visits=1_000_000,
            maximum_temporary_bytes=(
                complete_work.requested_retained_byte_bound
                + complete_work.requested_scratch_byte_bound
                - 1
            ),
        )
        _assert_no_coherent_prefix(self, memory_limited, bindings, memory_work)


if __name__ == "__main__":
    unittest.main()
