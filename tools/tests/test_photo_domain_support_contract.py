"""Typed photo-local Cross support never outruns native line/texture facts."""

from dataclasses import replace
import math
from types import SimpleNamespace
from unittest import TestCase

from tools.tests.template_test_support import phase_edge
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.line_observations import (
    PhotoBoundaryObservation,
    PhysicalLineRegion,
    RobustLineFitReceipt,
    SourceCoordinateLine,
)
from x5crop.detection.photo_geometry.robust_line_fit import LINE_REGION_ARITHMETIC_EPSILON_PX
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
from x5crop.detection.photo_geometry.native_background_texture import (
    native_texture_batch_metadata_bytes, native_texture_planning_visits,
)
from x5crop.detection.photo_geometry.native_texture_batch import plan_native_texture_batch


from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.sequence_connection_model import SequenceConnectionConstraint
from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence, CrossRoleBinding
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    DirectRoleAuthorityFact,
    DirectRoleBindingAuthority,
)
from x5crop.detection.photo_geometry.template_model import OverlapRelation
from x5crop.detection.photo_geometry.template_photo_support import (
    NativePhotoSupportDomain,
    PhotoDomainSupport,
    PhotoDomainSupportWork,
    PhotoSupportTexturePoint,
    full_line_projection,
    native_photo_support_domains,
    photo_domain_support_for_observation,
)
from x5crop.detection.photo_geometry.template_photo_support_reuse import PhotoDomainSupportPreparation
from x5crop.detection.photo_geometry.template_registration import (
    RegisteredCrossEvidence,
    apply_native_photo_domain_support,
    photo_domain_support_work_plan,
)


def _texture_coverage(coverage, transitions, **updates):
    """Price synthetic complete facts through the production metadata owners."""
    count = len(transitions)
    plan = plan_native_texture_batch(tuple(t.native_background_texture.query for t in transitions))
    pixels = plan.pixel_query_count
    scratch = plan.peak_temporary_bytes
    retained = updates.get('peak_source_retained_bytes', coverage.peak_source_retained_bytes)
    peak = max(updates.pop('peak_temporary_bytes', coverage.peak_temporary_bytes),
               retained + native_texture_batch_metadata_bytes(count, 1) + scratch)
    return replace(coverage, **updates,
        pixel_query_count=coverage.pixel_query_count-coverage.native_texture_pixel_query_count+pixels,
        native_texture_query_count=count, native_texture_completed_count=count,
        native_texture_pixel_query_count=pixels,
        native_texture_value_visit_bound=native_texture_planning_visits(count),
        peak_temporary_bytes=peak)


def _edge(name, coordinate, *, slope=0.0, half_width=1.0):
    base = phase_edge(name, coordinate)
    position = FiniteInterval(coordinate - half_width, coordinate + half_width)
    direction = FiniteInterval(-0.1, 0.1)
    joint = PhysicalLineRegion(
        10.0,
        ((coordinate - half_width, slope), (coordinate + half_width, slope)),
    )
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
        physical_line_region=joint,
    )


def _domain_fixture(
    *,
    count=2,
    direction=1,
    width_axis=BoundaryAxis.X,
    source_extent=WorkspaceExtent(240, 200),
    coordinates=None,
    slope=0.0,
    half_width=1.0,
    same_pair_group=False,
    missing_fact=None,
    missing_edge=None,
    topology_independent=True,
    adjacency_relations=(),
):
    if coordinates is None:
        if count == 1:
            coordinates = (20.0, 80.0) if direction > 0 else (80.0, 20.0)
        else:
            coordinates = (
                (20.0, 80.0, 100.0, 160.0)
                if direction > 0
                else (160.0, 100.0, 80.0, 20.0)
            )
    edges = tuple(
        _edge(f"photo:edge:{index}", coordinate,
              slope=slope if index == 0 else 0.0, half_width=half_width)
        for index, coordinate in enumerate(coordinates)
    )
    facts = []
    bindings = []
    for index, edge in enumerate(edges):
        frame = index // 2
        group = ObservationId(
            f"photo:group:{frame}" if same_pair_group else f"photo:group:{index}"
        )
        if topology_independent:
            bases = (DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,)
            regions = 3
            traces = ()
        else:
            bases = (DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR,)
            regions = 2
            traces = (0, 10, 20)
        facts.append(
            DirectRoleAuthorityFact(
                role_index=index,
                lane_ordinal=frame + 1,
                role=BoundaryRole.START if index % 2 == 0 else BoundaryRole.END,
                observation_id=edge.observation_id,
                evidence_group_id=group,
                independent_support_region_count=regions,
                bases=bases,
                blocking_material_conflict_ids=(),
                state=EvidenceState.SUPPORTED,
                trace_coordinates_px=traces,
            )
        )
        bindings.append(
            SimpleNamespace(
                observation_id=edge.observation_id,
                evidence_group_id=group,
            )
        )
    facts = tuple(fact for fact in facts if fact.role_index != missing_fact)
    direct = DirectRoleBindingAuthority(
        EvidenceState.SUPPORTED,
        facts,
        (),
        None,
    )
    fit = SimpleNamespace(
        template=SimpleNamespace(count=count, direction=direction),
        role_bindings=tuple(bindings),
        adjacency_relations=adjacency_relations,
    )
    sequence_edges = tuple(edge for index, edge in enumerate(edges) if index != missing_edge)
    domains = native_photo_support_domains(
        fit,
        direct,
        sequence_edges,
        source_extent=source_extent,
        width_axis=width_axis,
    )
    return fit, direct, edges, domains, source_extent


def _measurement(
    traces,
    *,
    width_axis=BoundaryAxis.X,
    source_extent=WorkspaceExtent(240, 200),
    state_map=None,
    boundary=20,
    role=BoundaryRole.TOP,
):
    traces = tuple(traces)
    query_id = "photo:query"
    texture_axis = BoundaryAxis.Y if width_axis == BoundaryAxis.X else BoundaryAxis.X
    template_query = NativeBackgroundTextureQuery(
        query_id,
        texture_axis,
        traces[0],
        boundary,
        source_extent,
        1,
        1,
        1,
    )
    raw_physical_group = None
    if state_map and any(state == EvidenceState.UNAVAILABLE for state, *_ in state_map.values()):
        # Keep one conservative physical group for an unobservable peak and
        # the valid line range; the native texture query remains unavailable.
        raw_physical_group = FiniteInterval(-1.0, boundary + 1.0)
    transitions = []
    transition_position_intervals = []
    texture_pixels = 0
    default_left, default_right = (
        (100.0, 200.0) if role == BoundaryRole.TOP else (200.0, 100.0)
    )
    for ordinal, trace in enumerate(traces):
        state, left, right = (state_map or {}).get(
            trace,
            (EvidenceState.SUPPORTED, default_left, default_right),
        )
        center = boundary if state == EvidenceState.SUPPORTED else 0
        texture_query = replace(
            template_query,
            trace_coordinate_px=trace,
            boundary_coordinate_px=center,
        )
        texture = NativeBackgroundTexture(
            texture_query,
            state,
            None if state == EvidenceState.UNAVAILABLE else left,
            None if state == EvidenceState.UNAVAILABLE else right,
            coherent_state=EvidenceState.UNAVAILABLE,
            coherent_basis=NATIVE_COHERENT_TEXTURE_REVISION,
        )
        texture_pixels += texture_query.pixel_query_count
        localization_interval = FiniteInterval(center - 0.5, center + 0.5)
        physical_interval = raw_physical_group or FiniteInterval(center - 1.0, center + 1.0)
        transition_position_intervals.append(physical_interval)
        transition_id = ObservationId(f"photo:transition:{trace}")
        transitions.append(
            PhotoBoundaryTransition(
                transition_id,
                query_id,
                ordinal,
                trace,
                center,
                localization_interval,
                physical_interval,
                5.0,
                5.0,
                5.0,
                100.0,
                200.0,
                1.0,
                2.0,
                1,
                1.0,
                1.0,
                0.0,
                texture_sample_coordinate_px=center,
                native_background_texture=texture,
            )
        )
    query = PhotoBoundaryMeasurementQuery(
        query_id,
        0,
        "photo:lane",
        QueryPurpose.TOP_CORRIDOR if role == BoundaryRole.TOP else QueryPurpose.BOTTOM_CORRIDOR,
        texture_axis,
        traces,
        (FiniteInterval(0.0, 199.0),) * len(traces),
        (FiniteInterval(0.0, 199.0),) * len(traces),
        200.0,
        PositiveInterval.exact(1.0),
        PositiveInterval.exact(1.0),
        2,
        ("photo:query:registration",),
    )
    coverage = PhotoBoundaryCoverageReceipt(
        query_id,
        len(traces),
        len(traces),
        len(traces),
        len(traces),
        max(1, texture_pixels),
        1,
        max(10000, texture_pixels),
        True,
        native_texture_query_count=len(traces),
        native_texture_completed_count=len(traces),
        native_texture_pixel_query_count=texture_pixels,
    )
    measurement = PhotoBoundaryMeasurementSet(
        query,
        EvidenceState.SUPPORTED,
        tuple(transitions),
        (),
        _texture_coverage(coverage, transitions),
    )
    transition_ids = tuple(item.transition_id for item in transitions)
    observation = PhotoBoundaryObservation(
        ObservationId("photo:observation:top"),
        role,
        SourceCoordinateLine(
            0.0,
            1.0,
            boundary,
            FiniteInterval(float(traces[0]), float(traces[-1])),
            width_axis,
        ),
        FiniteInterval(boundary - 1.0, boundary + 1.0),
        0.0,
        FiniteInterval(-0.1, 0.1),
        len(traces),
        len(traces),
        3,
        1.0,
        transition_ids,
        RobustLineFitReceipt("scipy_least_squares_huber", True, 1, 1, 0.0, 0.0),
        1.0,
        0.0,
        FiniteInterval(-0.1, 0.1),
        True,
        traces,
        tuple(transition_position_intervals),
        _raw_physical_joint(traces, transition_position_intervals),
    )
    return observation, measurement


def _raw_physical_joint(traces, intervals):
    """Build the fixture's conservative physical line region from every raw interval."""
    minimum = min(interval.minimum for interval in intervals)
    maximum = max(interval.maximum for interval in intervals)
    return PhysicalLineRegion(
        float(traces[0]),
        ((minimum, 0.0), (maximum, 0.0)),
    )


def _support_candidate(observation, measurement, domains):
    points = tuple(
        PhotoSupportTexturePoint(
            item.transition_id,
            item.native_background_texture,
            item,
        )
        for item in measurement.transitions
    )
    return PhotoDomainSupport(
        observation.observation_id,
        observation.role,
        measurement.query.query_id,
        measurement.query.trace_positions_px,
        1,
        observation.transition_ids,
        points,
        domains,
        observation,
        measurement.query,
        measurement.coverage,
    )


def _registered_photo_base(observation, *, role_authorized=False):
    binding = CrossRoleBinding(
        role=observation.role,
        run_id="photo:registered-run",
        observation_id=observation.observation_id,
        coordinate_interval_px=observation.offset_interval_px,
        trace_coordinates_px=observation.trace_coordinates_px,
        support_fraction=1.0,
        continuous_support_fraction=observation.continuous_support_fraction,
        fit_residual_px=observation.fit_residual_px,
        fit_interval_px=observation.offset_interval_px,
        full_interval_px=observation.offset_interval_px,
        canonical_direction_degrees=0.0,
        fit_direction_interval_degrees=observation.fit_angle_interval_degrees,
        full_direction_interval_degrees=observation.angle_interval_degrees,
        evidence=CrossEvidence.DIRECT,
        independent_support_region_count=observation.independent_support_region_count,
        source_spanning_continuous=observation.source_spanning_continuous,
        role_authorized=role_authorized,
        trace_position_intervals_px=observation.trace_position_intervals_px,
        physical_line_region=observation.physical_line_region,
    )
    return RegisteredCrossEvidence(
        top_bindings=(binding,) if observation.role == BoundaryRole.TOP else (),
        bottom_bindings=(binding,) if observation.role == BoundaryRole.BOTTOM else (),
        observations=(observation,),
        fit_attempt_count=1,
    )


def _apply_photo_support(
    base,
    fit,
    direct,
    sequence_edges,
    top_measurement,
    bottom_measurement,
    source_extent,
    *,
    maximum_assessments=64,
    maximum_temporary_bytes=1_000_000,
    maximum_work_units=None,
):
    return apply_native_photo_domain_support(
        base,
        fit=fit,
        direct=direct,
        sequence_edges=sequence_edges,
        top_measurement=top_measurement,
        bottom_measurement=bottom_measurement,
        source_extent=source_extent,
        width_axis=BoundaryAxis.X,
        maximum_assessments=maximum_assessments,
        maximum_temporary_bytes=maximum_temporary_bytes,
        maximum_work_units=maximum_work_units,
    )


def _photo_application_fixture(*, missing_fact=None):
    fit, direct, edges, _domains, extent = _domain_fixture(missing_fact=missing_fact)
    traces = (30, 40, 50, 60, 70, 110, 120, 130, 140, 150)
    observation, top_measurement = _measurement(traces, source_extent=extent)
    _bottom_observation, bottom_measurement = _measurement(
        traces,
        source_extent=extent,
        role=BoundaryRole.BOTTOM,
    )
    return (
        _registered_photo_base(observation),
        fit,
        direct,
        edges,
        top_measurement,
        bottom_measurement,
        extent,
    )


class PhotoDomainSupportContractTest(TestCase):
    def test_reused_negative_frame_preserves_every_original_family(self):
        _base, fit, direct, edges, _top, bottom, extent = _photo_application_fixture()
        traces = (30, 40, 50, 60, 70, 110, 120, 130, 140, 150)
        states = {trace: (EvidenceState.SUPPORTED, 100., 200.) if trace < 100
                  else (EvidenceState.SUPPORTED, 200., 100.) for trace in traces}
        observation, top = _measurement(traces, source_extent=extent, state_map=states)
        base = _registered_photo_base(observation)
        prepare = PhotoDomainSupportPreparation(edges=edges, top=top, bottom=bottom)
        arguments = dict(fit=fit, direct=direct, sequence_edges=edges,
            top_measurement=top, bottom_measurement=bottom, source_extent=extent,
            width_axis=BoundaryAxis.X, maximum_assessments=64, maximum_temporary_bytes=1_000_000)
        first = apply_native_photo_domain_support(base, **arguments,
            preparation=prepare, member_key=('before', 1))
        first_work = first.photo_domain_support_work
        self.assertIsNone(first_work.negative_reuse)
        self.assertEqual(first_work.qualified_observation_count, 0)
        observed = apply_native_photo_domain_support(base, **arguments,
            preparation=prepare, member_key=('after', 1))
        reused = observed.photo_domain_support_work
        self.assertEqual(reused.negative_reuse.parent_scope_id, 'before')
        self.assertEqual(reused.negative_reuse.frame_ordinal, 2)
        self.assertLess(reused.completed_work_unit_bound, first_work.completed_work_unit_bound)
        self.assertEqual(observed.top_bindings, first.top_bindings)
        self.assertIs(observed.observations, base.observations)

        arguments['top_measurement'] = replace(top)
        independent = apply_native_photo_domain_support(base, **arguments,
            preparation=prepare, member_key=('fresh-raw', 1))
        self.assertIsNone(independent.photo_domain_support_work.negative_reuse)
        self.assertEqual(independent.top_bindings, first.top_bindings)

    def test_apply_zero_work_preflight_reuses_original_registration(self):
        base, fit, direct, edges, top, bottom, extent = _photo_application_fixture()
        result = _apply_photo_support(
            base,
            fit,
            direct,
            edges,
            top,
            bottom,
            extent,
            maximum_work_units=0,
        )
        self.assertIs(result, base)
        self.assertIsNone(result.photo_domain_support_work)
        self.assertIs(result.observations, base.observations)
        self.assertIs(result.top_bindings, base.top_bindings)

    def test_apply_complete_batch_bounds_keep_all_work_without_any_proof(self):
        base, fit, direct, edges, top, bottom, extent = _photo_application_fixture()
        planning = (
            4 * len(edges)
            + 2 * len(base.observations)
            + len(top.query.trace_positions_px)
            + len(bottom.query.trace_positions_px)
        )
        planned = photo_domain_support_work_plan(
            base,
            fit=fit,
            sequence_edges=edges,
            top_measurement=top,
            bottom_measurement=bottom,
            maximum_assessments=64,
            maximum_temporary_bytes=1_000_000,
        )
        self.assertIsNotNone(planned)
        assert planned is not None
        self.assertGreater(planned.work_unit_bound, planning)
        limits = (
            ("pair", {"maximum_assessments": 0}),
            ("memory", {"maximum_temporary_bytes": 0}),
            ("work", {"maximum_work_units": planning}),
        )
        for name, kwargs in limits:
            with self.subTest(name=name):
                result = _apply_photo_support(
                    base,
                    fit,
                    direct,
                    edges,
                    top,
                    bottom,
                    extent,
                    **kwargs,
                )
                self.assertIsNot(result, base)
                self.assertIs(result.observations, base.observations)
                self.assertIsNotNone(result.photo_domain_support_work)
                work = result.photo_domain_support_work
                assert work is not None
                self.assertTrue(work.bound_exceeded)
                self.assertFalse(work.native_domains_available)
                self.assertEqual(work.qualified_observation_count, 0)
                self.assertTrue(
                    all(binding.photo_domain_support is None
                        for binding in (*result.top_bindings, *result.bottom_bindings))
                )

    def test_missing_native_fact_in_one_frame_cannot_promote_the_other_frame(self):
        base, fit, direct, edges, top, bottom, extent = _photo_application_fixture(
            missing_fact=2,
        )
        result = _apply_photo_support(
            base,
            fit,
            direct,
            edges,
            top,
            bottom,
            extent,
        )
        self.assertIsNotNone(result.photo_domain_support_work)
        work = result.photo_domain_support_work
        assert work is not None
        self.assertFalse(work.native_domains_available)
        self.assertEqual(work.qualified_observation_count, 0)
        self.assertIsNone(result.top_bindings[0].photo_domain_support)

    def test_full_two_photo_application_attaches_proof_without_rewriting_role_or_raw_regions(self):
        base, fit, direct, edges, top, bottom, extent = _photo_application_fixture()
        result = _apply_photo_support(
            base,
            fit,
            direct,
            edges,
            top,
            bottom,
            extent,
        )
        binding = result.top_bindings[0]
        proof = binding.photo_domain_support
        self.assertIsNotNone(proof)
        assert proof is not None
        self.assertTrue(proof.supported)
        self.assertEqual(len(proof.domains), 2)
        self.assertIs(result.observations, base.observations)
        self.assertIs(proof.original_observation, base.observations[0])
        self.assertFalse(binding.role_authorized)
        self.assertEqual(binding.independent_support_region_count, 3)
        self.assertEqual(
            proof.original_observation.independent_support_region_count,
            binding.independent_support_region_count,
        )
        self.assertEqual(
            tuple(point.texture.query.trace_coordinate_px for point in proof.points),
            binding.trace_coordinates_px,
        )
        self.assertIsNotNone(result.photo_domain_support_work)
        self.assertEqual(result.photo_domain_support_work.qualified_observation_count, 1)

    def test_geometry_work_bound_is_complete_before_support_is_admitted(self):
        work = PhotoDomainSupportWork(
            observation_count=2,
            frame_count=2,
            native_edge_count=4,
            native_vertex_bound=8,
            transition_count=10,
            transition_reference_count=10,
            registered_trace_count=11,
            maximum_assessments=4,
            maximum_temporary_bytes=100000,
            native_domains_available=True,
            qualified_observation_count=2,
        )
        self.assertEqual(work.planned_assessment_count, 4)
        self.assertFalse(work.bound_exceeded)
        self.assertGreater(work.value_visit_bound, 0)
        self.assertGreater(work.work_unit_bound, 0)
        self.assertEqual(work.completed_work_unit_bound, work.work_unit_bound)
        self.assertGreater(work.peak_temporary_byte_bound, work.retained_byte_bound)
        with self.assertRaises(ValueError):
            PhotoDomainSupportWork(
                2, 2, 4, 8, 10, 10, 11, 3, 100000,
                native_domains_available=True,
                qualified_observation_count=2,
            )
        with self.assertRaises(ValueError):
            PhotoDomainSupportWork(
                2, 2, 4, 8, 10, 10, 11, 4,
                work.peak_temporary_byte_bound - 1,
                native_domains_available=True,
                qualified_observation_count=2,
            )

    def test_full_box_projection_transposes_and_reverses_without_canonical_shortcuts(self):
        position = FiniteInterval(20.0, 22.0)
        angles = FiniteInterval(-0.2, 0.3)
        trace_domain = FiniteInterval(0.0, 199.0)
        actual = full_line_projection(position, angles, 10.0, trace_domain)
        corners = tuple(
            coordinate - math.tan(math.radians(angle)) * (trace - 10.0)
            for coordinate in (20.0, 22.0)
            for angle in (-0.2, 0.3)
            for trace in (0.0, 199.0)
        )
        self.assertEqual(actual, FiniteInterval(min(corners), max(corners)))
        for axis in (BoundaryAxis.X, BoundaryAxis.Y):
            for direction in (1, -1):
                with self.subTest(axis=axis, direction=direction):
                    fit, _direct, _edges, domains, _extent = _domain_fixture(
                        direction=direction,
                        width_axis=axis,
                    )
                    self.assertEqual(len(domains), 2)
                    self.assertTrue(all(domain.common_interior_px is not None for domain in domains))
                    self.assertEqual(fit.template.direction, direction)
                    left, right = domains[0].projected_boundaries_px
                    self.assertEqual(
                        domains[0].common_interior_px,
                        FiniteInterval(
                            left.maximum + LINE_REGION_ARITHMETIC_EPSILON_PX,
                            right.minimum - LINE_REGION_ARITHMETIC_EPSILON_PX,
                        ),
                    )
        x_domains = _domain_fixture(width_axis=BoundaryAxis.X)[3]
        y_domains = _domain_fixture(width_axis=BoundaryAxis.Y)[3]
        self.assertNotEqual(
            x_domains[0].projected_boundaries_px,
            y_domains[0].projected_boundaries_px,
        )

    def test_canonical_near_but_full_position_domain_crossing_is_rejected(self):
        _fit, _direct, _edges, domains, _extent = _domain_fixture(
            count=1,
            coordinates=(40.0, 45.0),
            half_width=5.0,
        )
        self.assertEqual(len(domains), 1)
        self.assertIsNone(domains[0].common_interior_px)

    def test_joint_slope_outside_full_angle_cannot_be_dropped_for_a_larger_inner(self):
        _fit, _direct, _edges, clean, _extent = _domain_fixture(count=1)
        _fit, _direct, _edges, joint, _extent = _domain_fixture(count=1, slope=0.5)
        self.assertIsNotNone(clean[0].common_interior_px)
        left = full_line_projection(
            joint[0].start.full_position_interval_px,
            joint[0].start.full_direction_interval_degrees,
            joint[0].start.reference_trace_px,
            FiniteInterval(0.0, 199.0),
        )
        right = full_line_projection(
            joint[0].end.full_position_interval_px,
            joint[0].end.full_direction_interval_degrees,
            joint[0].end.reference_trace_px,
            FiniteInterval(0.0, 199.0),
        )
        self.assertLess(left.maximum, right.minimum)
        self.assertIsNone(joint[0].common_interior_px)

    def test_factory_requires_complete_topology_independent_pairs_and_joint_scope(self):
        _fit, _direct, edges, valid, extent = _domain_fixture()
        self.assertEqual(len(valid), 2)
        for name, kwargs in (
            ("missing fact", {"missing_fact": 0}),
            ("missing edge", {"missing_edge": 0}),
            ("partial authority", {"topology_independent": False}),
            ("same pair group", {"same_pair_group": True}),
        ):
            with self.subTest(name=name):
                _fit, direct, sequence_edges, _domains, _ = _domain_fixture(**kwargs)
                if name == "missing edge":
                    sequence_edges = tuple(sequence_edges[1:])
                self.assertEqual(
                    native_photo_support_domains(
                        _fit,
                        direct,
                        sequence_edges,
                        source_extent=extent,
                        width_axis=BoundaryAxis.X,
                    ),
                    (),
                )

        no_joint = list(edges)
        no_joint[0] = replace(no_joint[0], physical_line_region=None)
        fit, direct, _sequence_edges, _domains, _ = _domain_fixture()
        self.assertEqual(
            native_photo_support_domains(
                fit,
                direct,
                tuple(no_joint),
                source_extent=extent,
                width_axis=BoundaryAxis.X,
            ),
            (),
        )
        overlap = OverlapRelation(
            1,
            ObservationId("photo:overlap"),
            edges[1].observation_id,
            edges[2].observation_id,
            FiniteInterval(-2.0, -1.0),
            -1.0,
            FiniteInterval.exact(0.0),
            0.0,
            (edges[1].observation_id, edges[2].observation_id),
        )
        fit, direct, sequence_edges, _domains, _ = _domain_fixture()
        fit = SimpleNamespace(
            template=fit.template,
            role_bindings=fit.role_bindings,
            adjacency_relations=(overlap,),
        )
        self.assertEqual(
            native_photo_support_domains(
                fit,
                direct,
                sequence_edges,
                source_extent=extent,
                width_axis=BoundaryAxis.X,
            ),
            (),
        )

        connected_edge = replace(
            edges[0],
            position_protection_interval_px=edges[0].full_position_interval_px,
        )
        constraint = SequenceConnectionConstraint(
            connected_edge.observation_id,
            "photo:sequence",
            connected_edge.transition_ids,
            connected_edge.physical_line_region,
            (10, 11),
            (FiniteInterval(19.0, 21.0), FiniteInterval(19.0, 21.0)),
            FiniteInterval(19.0, 21.0),
        )
        connected_edge = replace(connected_edge, sequence_connection_constraint=constraint)
        sequence_edges = (connected_edge, *edges[1:])
        clean_fit, clean_direct, _clean_edges, _clean_domains, _ = _domain_fixture()
        domains = native_photo_support_domains(
            clean_fit,
            clean_direct,
            sequence_edges,
            source_extent=extent,
            width_axis=BoundaryAxis.X,
        )
        self.assertEqual(domains[0].start.physical_line_region, constraint.physical_line_region)

    def test_two_frames_cannot_splice_two_insufficient_local_regions(self):
        fit, _direct, _edges, domains, extent = _domain_fixture()
        observation, measurement = _measurement(
            (30, 40, 110, 120),
            source_extent=extent,
        )
        candidate = _support_candidate(observation, measurement, domains)
        self.assertEqual(tuple(item[1:4] for item in candidate.frame_support), ((2, 2, 2), (2, 2, 2)))
        self.assertFalse(candidate.supported)
        self.assertIsNone(photo_domain_support_for_observation(observation, measurement, domains))
        self.assertEqual(candidate.matches_sequence(fit), True)

    def test_positive_support_keeps_all_frames_axes_directions_and_outside_raw(self):
        traces = (30, 40, 50, 60, 70, 110, 120, 130, 140, 150, 190)
        for axis in (BoundaryAxis.X, BoundaryAxis.Y):
            for direction in (1, -1):
                with self.subTest(axis=axis, direction=direction):
                    fit, _direct, _edges, domains, extent = _domain_fixture(
                        width_axis=axis,
                        direction=direction,
                    )
                    observation, measurement = _measurement(
                        traces,
                        width_axis=axis,
                        source_extent=extent,
                    )
                    proof = photo_domain_support_for_observation(observation, measurement, domains)
                    self.assertIsNotNone(proof)
                    assert proof is not None
                    self.assertTrue(proof.supported)
                    self.assertTrue(
                        all(
                            boundary.original_native_edge is not None
                            for domain in proof.domains
                            for boundary in (domain.start, domain.end)
                        )
                    )
                    self.assertEqual(
                        proof.frame_support,
                        ((1, 3, 5, 5, True), (2, 3, 5, 5, True)),
                    )
                    self.assertTrue(proof.matches_sequence(fit))
                    self.assertIn(ObservationId("photo:transition:190"), proof.original_transition_ids)
                    self.assertEqual(
                        tuple(point.transition_id for point in proof.points),
                        observation.transition_ids,
                    )
                    self.assertIs(proof.original_observation, observation)
                    self.assertEqual(
                        tuple(point.original_transition for point in proof.points),
                        measurement.transitions,
                    )

    def test_duplicate_frame_regions_cannot_be_counted_as_two_independent_frames(self):
        _fit, _direct, _edges, domains, extent = _domain_fixture(
            coordinates=(20.0, 80.0, 20.0, 80.0),
        )
        observation, measurement = _measurement(
            (30, 40, 50, 60, 70),
            source_extent=extent,
        )
        candidate = _support_candidate(observation, measurement, domains)
        self.assertEqual(candidate.frame_support,
                         ((1, 3, 5, 5, True), (2, 3, 5, 5, True)))
        self.assertFalse(candidate.supported)
        self.assertIsNone(photo_domain_support_for_observation(observation, measurement, domains))

    def test_supported_proof_rejects_missing_or_tampered_original_native_edge_snapshot(self):
        _fit, _direct, edges, domains, extent = _domain_fixture()
        observation, measurement = _measurement(
            (30, 40, 50, 60, 70, 110, 120, 130, 140, 150),
            source_extent=extent,
        )
        proof = photo_domain_support_for_observation(observation, measurement, domains)
        self.assertIsNotNone(proof)
        assert proof is not None

        missing_edge_domain = replace(
            domains[0],
            start=replace(domains[0].start, original_native_edge=None),
        )
        with self.assertRaises(ValueError):
            replace(proof, domains=(missing_edge_domain, domains[1]))

        with self.assertRaises(ValueError):
            replace(
                domains[0].start,
                full_position_interval_px=FiniteInterval(18.0, 22.0),
            )
        with self.assertRaises(ValueError):
            replace(
                domains[0].start,
                full_direction_interval_degrees=FiniteInterval(-0.2, 0.2),
            )

        changed_full_edge = replace(
            edges[0],
            full_position_interval_px=FiniteInterval(18.0, 22.0),
        )
        with self.assertRaises(ValueError):
            replace(domains[0].start, original_native_edge=changed_full_edge)

        with self.assertRaises(ValueError):
            replace(
                domains[0].start,
                original_native_edge=replace(
                    edges[1],
                    observation_id=ObservationId("photo:foreign-native-edge"),
                ),
            )
        with self.assertRaises(ValueError):
            replace(
                domains[0].start,
                fact=replace(
                    domains[0].start.fact,
                    observation_id=ObservationId("photo:foreign-fact"),
                ),
            )

    def test_missing_duplicate_raw_and_foreign_texture_kernel_are_rejected(self):
        _fit, _direct, _edges, domains, extent = _domain_fixture(count=1)
        observation, measurement = _measurement((30, 40, 50, 60, 70), source_extent=extent)
        proof = photo_domain_support_for_observation(observation, measurement, domains)
        self.assertIsNotNone(proof)
        assert proof is not None
        missing = replace(
            observation,
            transition_ids=observation.transition_ids + (ObservationId("photo:missing"),),
        )
        self.assertIsNone(photo_domain_support_for_observation(missing, measurement, domains))
        duplicate_points = proof.points[:-1] + (proof.points[-2],)
        duplicate_ids = proof.original_transition_ids[:-1] + (proof.original_transition_ids[-2],)
        with self.assertRaises(ValueError):
            replace(proof, original_transition_ids=duplicate_ids, points=duplicate_points)

        query = proof.points[0].texture.query
        bad_queries = (
            ("query", replace(query, query_id="photo:foreign")),
            ("source", replace(query, source_extent=WorkspaceExtent(241, 200))),
            ("axis", replace(query, boundary_axis=BoundaryAxis.X)),
            ("kernel", replace(query, trace_radius_px=2)),
        )
        for name, bad_query in bad_queries:
            with self.subTest(name=name), self.assertRaises(ValueError):
                bad_texture = replace(
                    proof.points[0].texture,
                    query=bad_query,
                )
                replace(
                    proof,
                    points=(replace(proof.points[0], texture=bad_texture),) + proof.points[1:],
                )

    def test_supported_proof_requires_complete_original_cross_raw_and_sampling_source(self):
        _fit, _direct, _edges, domains, extent = _domain_fixture(count=1)
        observation, measurement = _measurement((30, 40, 50, 60, 70), source_extent=extent)
        proof = photo_domain_support_for_observation(observation, measurement, domains)
        self.assertIsNotNone(proof)
        assert proof is not None

        with self.assertRaises(ValueError):
            replace(proof, original_observation=None)
        with self.assertRaises(ValueError):
            replace(
                proof,
                points=(replace(proof.points[0], original_transition=None),) + proof.points[1:],
            )

        foreign_family = replace(
            observation,
            observation_id=ObservationId("photo:foreign-family"),
        )
        with self.assertRaises(ValueError):
            replace(proof, original_observation=foreign_family)

        dropped_raw = replace(
            observation,
            transition_ids=observation.transition_ids[:-1],
        )
        with self.assertRaises(ValueError):
            replace(proof, original_observation=dropped_raw)

        shifted_raw = replace(
            observation,
            trace_coordinates_px=tuple(trace + 1 for trace in observation.trace_coordinates_px),
        )
        with self.assertRaises(ValueError):
            replace(proof, original_observation=shifted_raw)

        changed_sample_query = replace(
            proof.points[0].texture.query,
            boundary_coordinate_px=proof.points[0].texture.query.boundary_coordinate_px + 1,
        )
        changed_sample = replace(proof.points[0].texture, query=changed_sample_query)
        with self.assertRaises(ValueError):
            replace(
                proof,
                points=(replace(proof.points[0], texture=changed_sample),) + proof.points[1:],
            )

        original_transition = proof.points[0].original_transition
        assert original_transition is not None
        changed_interval = replace(
            original_transition,
            physical_position_interval_px=FiniteInterval(18.0, 22.0),
        )
        changed_point = replace(proof.points[0], original_transition=changed_interval)
        with self.assertRaises(ValueError):
            replace(proof, points=(changed_point,) + proof.points[1:])

    def test_original_query_coverage_span_and_joint_are_replayed_exactly(self):
        _fit, _direct, _edges, domains, extent = _domain_fixture(count=1)
        traces = (30, 40, 50, 60, 70)
        observation, measurement = _measurement(traces, source_extent=extent)
        proof = photo_domain_support_for_observation(observation, measurement, domains)
        self.assertIsNotNone(proof)
        assert proof is not None
        self.assertIs(proof.original_query, measurement.query)
        self.assertIs(proof.original_coverage, measurement.coverage)
        self.assertEqual(measurement.query.purpose, QueryPurpose.TOP_CORRIDOR)
        self.assertEqual(measurement.query.boundary_axis_scale_px_per_mm, PositiveInterval.exact(1.0))
        self.assertEqual(
            observation.line.support_projection_px,
            FiniteInterval(float(traces[0]), float(traces[-1])),
        )
        self.assertTrue(all(point.texture.query.window_px == 1 for point in proof.points))

        bottom_observation, bottom_measurement = _measurement(
            traces,
            source_extent=extent,
            role=BoundaryRole.BOTTOM,
        )
        bottom_proof = photo_domain_support_for_observation(
            bottom_observation,
            bottom_measurement,
            domains,
        )
        self.assertIsNotNone(bottom_proof)
        assert bottom_proof is not None
        self.assertEqual(bottom_proof.original_query.purpose, QueryPurpose.BOTTOM_CORRIDOR)

        with self.assertRaises(ValueError):
            replace(
                proof,
                original_query=replace(
                    measurement.query,
                    purpose=QueryPurpose.SEQUENCE_ANCHOR_WINDOW,
                ),
            )

        with self.assertRaises(ValueError):
            replace(
                proof,
                original_query=replace(
                    measurement.query,
                    boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
                ),
            )

        incomplete_coverage = replace(
            measurement.coverage,
            completed_trace_count=measurement.coverage.completed_trace_count - 1,
            completed_coordinate_count=measurement.coverage.completed_coordinate_count - 1,
            complete=False,
        )
        with self.assertRaises(ValueError):
            replace(proof, original_coverage=incomplete_coverage)

        with self.assertRaises(ValueError):
            replace(
                proof,
                original_observation=replace(observation, physical_line_region=None),
            )
        with self.assertRaises(ValueError):
            replace(
                proof,
                original_observation=replace(
                    observation,
                    line=replace(
                        observation.line,
                        support_projection_px=FiniteInterval(0.0, 100.0),
                    ),
                ),
            )
        with self.assertRaises(ValueError):
            replace(
                proof,
                original_observation=replace(
                    observation,
                    physical_line_region=PhysicalLineRegion(
                        float(traces[0]), ((18.0, 0.0), (22.0, 0.0)),
                    ),
                ),
            )

    def test_texture_quantum_majority_unknown_and_trace_continuity_boundaries(self):
        _fit, _direct, _edges, domains, extent = _domain_fixture(
            count=1,
            coordinates=(20.0, 90.0),
        )
        traces = (30, 40, 50, 60, 70, 80)

        exact_quantum_obs, exact_quantum_measurement = _measurement(
            traces,
            source_extent=extent,
            state_map={trace: (EvidenceState.SUPPORTED, 100.0, 101.0) for trace in traces},
        )
        self.assertIsNone(
            photo_domain_support_for_observation(
                exact_quantum_obs, exact_quantum_measurement, domains,
            )
        )
        supported_obs, supported_measurement = _measurement(
            traces,
            source_extent=extent,
            state_map={trace: (EvidenceState.SUPPORTED, 100.0, 101.1) for trace in traces},
        )
        self.assertIsNotNone(
            photo_domain_support_for_observation(supported_obs, supported_measurement, domains)
        )

        half_map = {
            trace: (EvidenceState.SUPPORTED, 100.0, 200.0)
            if trace < 60
            else (EvidenceState.SUPPORTED, 200.0, 100.0)
            for trace in traces
        }
        half_obs, half_measurement = _measurement(traces, source_extent=extent, state_map=half_map)
        half = _support_candidate(half_obs, half_measurement, domains)
        self.assertEqual(half.frame_support, ((1, 3, 6, 3, True),))
        self.assertFalse(half.supported)

        unknown_map = {
            30: (EvidenceState.SUPPORTED, 100.0, 200.0),
            40: (EvidenceState.UNAVAILABLE, None, None),
            50: (EvidenceState.SUPPORTED, 100.0, 200.0),
            60: (EvidenceState.UNAVAILABLE, None, None),
            70: (EvidenceState.SUPPORTED, 100.0, 200.0),
            80: (EvidenceState.UNAVAILABLE, None, None),
        }
        unknown_obs, unknown_measurement = _measurement(
            traces,
            source_extent=extent,
            state_map=unknown_map,
        )
        unknown = _support_candidate(unknown_obs, unknown_measurement, domains)
        self.assertEqual(unknown.frame_support, ((1, 3, 6, 3, True),))
        self.assertFalse(unknown.supported)

        internal_gap_map = {
            trace: (EvidenceState.UNAVAILABLE, None, None)
            if trace in (50, 60)
            else (EvidenceState.SUPPORTED, 100.0, 200.0)
            for trace in traces
        }
        internal_obs, internal_measurement = _measurement(
            traces,
            source_extent=extent,
            state_map=internal_gap_map,
        )
        internal = _support_candidate(internal_obs, internal_measurement, domains)
        self.assertFalse(internal.frame_support[0][-1])
        self.assertFalse(internal.supported)

        endpoint_gap_map = {
            trace: (EvidenceState.UNAVAILABLE, None, None)
            if trace in (30, 40, 50)
            else (EvidenceState.SUPPORTED, 100.0, 200.0)
            for trace in traces
        }
        endpoint_obs, endpoint_measurement = _measurement(
            traces,
            source_extent=extent,
            state_map=endpoint_gap_map,
        )
        endpoint = _support_candidate(endpoint_obs, endpoint_measurement, domains)
        self.assertFalse(endpoint.frame_support[0][-1])
        self.assertFalse(endpoint.supported)

    def test_scope_and_role_identity_must_match_the_same_interpretation(self):
        fit, _direct, _edges, domains, extent = _domain_fixture()
        observation, measurement = _measurement(
            (30, 40, 50, 60, 70, 110, 120, 130, 140, 150),
            source_extent=extent,
        )
        proof = photo_domain_support_for_observation(observation, measurement, domains)
        self.assertIsNotNone(proof)
        assert proof is not None
        self.assertTrue(proof.matches_sequence(fit))
        changed_bindings = (
            SimpleNamespace(
                observation_id=ObservationId("photo:foreign-role"),
                evidence_group_id=fit.role_bindings[0].evidence_group_id,
            ),
            *fit.role_bindings[1:],
        )
        self.assertFalse(
            proof.matches_sequence(
                SimpleNamespace(
                    template=fit.template,
                    role_bindings=changed_bindings,
                )
            )
        )
        self.assertFalse(
            proof.matches_sequence(
                SimpleNamespace(
                    template=SimpleNamespace(count=2, direction=-1),
                    role_bindings=fit.role_bindings,
                )
            )
        )
        _reverse_fit, _reverse_direct, _reverse_edges, reverse_domains, _ = _domain_fixture(direction=-1)
        with self.assertRaises(ValueError):
            replace(proof, domains=(domains[0], reverse_domains[1]))
        _other_fit, _other_direct, _other_edges, other_domains, _ = _domain_fixture(
            source_extent=WorkspaceExtent(241, 200),
        )
        with self.assertRaises(ValueError):
            replace(proof, domains=(domains[0], other_domains[1]))


if __name__ == "__main__":
    import unittest

    unittest.main()
