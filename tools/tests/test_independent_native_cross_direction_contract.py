"""Synthetic-only contracts for independent native Cross direction proofs.

No detector, fitter, LP, pixels, TIFF or reference geometry is executed here.
The proof does not assert candidate eligibility, safe auto output or release.
"""

from __future__ import annotations

from dataclasses import fields, replace
import math
import unittest
from unittest.mock import patch

from tools.tests.template_test_support import cross_binding, phase_sequence_measurement
from tools.tests.test_photo_frame_domain_contract import _fixture
from x5crop.domain import FiniteInterval, ObservationId, WorkspaceExtent
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.native_trace_continuity import NativeTraceContinuityConstraint
from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence
from x5crop.detection.photo_geometry.template_native_cross_direction_model import (
    IndependentNativeCrossDirectionProof,
)
from x5crop.detection.photo_geometry.template_native_cross_directions import (
    build_independent_native_cross_direction_proof as build,
    independent_native_cross_direction_bounds as bounds,
    rebuild_independent_native_cross_direction_proof as rebuild,
    verify_independent_native_cross_direction_proof as verify,
)
from x5crop.detection.photo_geometry.template_photo_frame_measurement import PhotoFrameMeasurementScope
from x5crop.detection.photo_geometry.template_photo_frame_support import native_photo_frame_domains


def _scope(*, width_axis=BoundaryAxis.X, direction=1,
           source_extent=WorkspaceExtent(300, 280), coordinates=None, traces=(25, 40, 50, 55, 70)):
    if coordinates is None:
        original = (20.0, 80.0, 100.0, 160.0, 180.0, 240.0)
        source_length = source_extent.width if width_axis == BoundaryAxis.X else source_extent.height
        coordinates = (original if direction > 0 else
                       tuple(source_length - 1.0 - coordinate for coordinate in original))
    fit, direct, edges = _fixture(count=3, direction=direction, coordinates=coordinates)
    domain = native_photo_frame_domains(fit, direct, edges,
        source_extent=source_extent, width_axis=width_axis)[0]
    boundary_axis = BoundaryAxis.Y if width_axis == BoundaryAxis.X else BoundaryAxis.X
    query = phase_sequence_measurement("native-direction", FiniteInterval(0.0, 200.0),
                                       trace_positions_px=traces).query
    top = replace(query, query_id="native-direction:top", purpose=QueryPurpose.TOP_CORRIDOR,
                  boundary_axis=boundary_axis)
    bottom = replace(query, query_id="native-direction:bottom", purpose=QueryPurpose.BOTTOM_CORRIDOR,
                     boundary_axis=boundary_axis)
    return PhotoFrameMeasurementScope("native-direction:scope", domain, top, bottom, traces)


def _binding(scope, role, coordinate, *, angle, full=None):
    direction = full or FiniteInterval(angle - 0.2, angle + 0.2)
    reference = scope.domain.common_interior_px.center
    traces = scope.registered_trace_coordinates_px
    base = cross_binding(role, f"native-direction:{role.value}", coordinate, traces=traces,
        angle=angle, angle_interval=FiniteInterval(angle - 0.1, angle + 0.1),
        full_angle_interval=direction)
    slopes = tuple(math.tan(math.radians(value)) for value in (direction.minimum, direction.maximum))
    return replace(base, measurement_scope_id=scope.scope_id,
        coordinate_interval_px=FiniteInterval(coordinate - 0.5, coordinate + 0.5),
        fit_interval_px=FiniteInterval(coordinate - 0.5, coordinate + 0.5),
        full_interval_px=FiniteInterval(coordinate - 1.0, coordinate + 1.0),
        physical_line_region=PhysicalLineRegion(reference,
            ((coordinate - 1.0, slopes[0]), (coordinate + 1.0, slopes[0]),
             (coordinate + 1.0, slopes[1]), (coordinate - 1.0, slopes[1]))),
        trace_position_intervals_px=tuple(FiniteInterval(
            coordinate + math.tan(math.radians(angle)) * (trace - reference) - 1.5,
            coordinate + math.tan(math.radians(angle)) * (trace - reference) + 1.5,
        ) for trace in traces))


def _pair(scope):
    return (_binding(scope, BoundaryRole.TOP, 40.0, angle=-1.0),
            _binding(scope, BoundaryRole.BOTTOM, 140.0, angle=0.8))


class IndependentNativeCrossDirectionContractTest(unittest.TestCase):
    def test_disjoint_measured_directions_retain_separate_complete_parent_geometry(self):
        scope = _scope()
        top, bottom = _pair(scope)
        self.assertLess(top.full_direction_interval_degrees.maximum,
                        bottom.full_direction_interval_degrees.minimum)
        proof = build(top, bottom, scope)
        self.assertIsInstance(proof, IndependentNativeCrossDirectionProof)
        self.assertEqual(rebuild(top, bottom, proof), proof)
        verify(proof, top, bottom, scope=scope,
               lane_reference_trace_px=scope.domain.common_interior_px.center)
        names = {field.name for field in fields(proof)}
        self.assertFalse(names.intersection({"shared_direction", "selected_direction", "fixed_height_px",
                                            "role_authorized", "approved_auto", "direct_bindings"}))

    def test_missing_or_unqualified_native_facts_never_upgrade(self):
        scope = _scope()
        top, bottom = _pair(scope)
        variants = {
            "missing scope ID": replace(top, measurement_scope_id=None),
            "other scope ID": replace(top, measurement_scope_id="native-direction:other"),
            "wrong role": replace(top, role=BoundaryRole.BOTTOM),
            "unknown angle": replace(top, canonical_direction_degrees=None,
                fit_direction_interval_degrees=None, full_direction_interval_degrees=None,
                observed_direction_interval_degrees=None),
            "no canonical angle": replace(top, canonical_direction_degrees=None),
            "no joint": replace(top, physical_line_region=None),
            "no raw intervals": replace(top, trace_position_intervals_px=()),
            "two regions": replace(top, independent_support_region_count=2),
            "not continuous": replace(top, source_spanning_continuous=False),
            "unknown role": replace(top, role_authorized=False),
            "conditional family": replace(top, conditional_family_ids=("native-direction:family",)),
            "coarse support": replace(top, role_authorized=False, enclosing_pair_id="native-direction:support"),
            "inferred": replace(top, evidence=CrossEvidence.CALIBRATED_FORMAT_HEIGHT_INFERRED),
            "local refinement": replace(top, evidence=CrossEvidence.TEMPLATE_LOCAL_REFINEMENT),
        }
        for reason, changed in variants.items():
            with self.subTest(reason=reason):
                self.assertIsNone(build(changed, bottom, scope))
        self.assertIsNone(build(top, bottom, None))
        self.assertIsNone(build(top, None, scope))
        self.assertIsNone(build(None, bottom, scope))
        self.assertIsNone(build(top, replace(bottom, observation_id=top.observation_id), scope))
        self.assertIsNone(build(top, bottom, replace(scope, scope_id="native-direction:other")))
        with self.assertRaises(TypeError):
            build(top, bottom, object())

    def test_span_is_outer_frame_not_sampling_interior_or_trace_range(self):
        scope = _scope()
        top, bottom = _pair(scope)
        proof = build(top, bottom, scope)
        left, right = scope.domain.projected_boundaries_px
        self.assertEqual(proof.sequence_span_px, FiniteInterval(left.minimum, right.maximum))
        self.assertLess(proof.sequence_span_px.minimum, scope.domain.common_interior_px.minimum)
        self.assertGreater(proof.sequence_span_px.maximum, scope.domain.common_interior_px.maximum)
        self.assertLess(proof.sequence_span_px.minimum, min(top.trace_coordinates_px))
        self.assertGreater(proof.sequence_span_px.maximum, max(top.trace_coordinates_px))
        # At the measured traces the near pair remains ordered. The complete
        # Frame endpoint reverses it, so a trace-range witness would be false.
        rising = _binding(scope, BoundaryRole.TOP, 40.0, angle=3.0,
                          full=FiniteInterval(2.8, 3.2))
        falling = _binding(scope, BoundaryRole.BOTTOM, 42.5, angle=-3.0,
                           full=FiniteInterval(-3.2, -2.8))
        reference = proof.lane_reference_trace_px
        self.assertGreater(42.5 - 40.0, 0.0)
        self.assertLess(40.0 + math.tan(math.radians(3.0)) * (max(top.trace_coordinates_px)-reference),
                        42.5 + math.tan(math.radians(-3.0)) * (max(top.trace_coordinates_px)-reference))
        self.assertGreater(40.0 + math.tan(math.radians(3.0)) * (proof.sequence_span_px.maximum-reference),
                           42.5 + math.tan(math.radians(-3.0)) * (proof.sequence_span_px.maximum-reference))
        self.assertIsNone(build(rising, falling, scope))

    def test_actual_source_clips_outer_frame_but_not_internal_lane(self):
        for width_axis, source in ((BoundaryAxis.X, WorkspaceExtent(300, 280)),
                                   (BoundaryAxis.Y, WorkspaceExtent(280, 300))):
            for coordinates, traces, endpoint in (
                ((-20.0, 80.0, 100.0, 160.0, 180.0, 240.0), (5, 20, 40, 60), -0.5),
                ((20.0, 340.0, 350.0, 400.0, 420.0, 480.0), (40, 100, 180, 260), 299.5),
            ):
                with self.subTest(width_axis=width_axis, endpoint=endpoint):
                    scope = _scope(width_axis=width_axis, source_extent=source,
                                   coordinates=coordinates, traces=traces)
                    proof = build(*_pair(scope), scope)
                    self.assertIsNotNone(proof)
                    self.assertIn(endpoint, (proof.sequence_span_px.minimum, proof.sequence_span_px.maximum))

    def test_independent_enumeration_is_covered_for_boxes_joint_interiors_and_raw(self):
        scope = _scope()
        top, bottom = _pair(scope)
        # Raw departure is independent of the straight family and must not be
        # replaced by its fitted or physical projection.
        top_raw = list(top.trace_position_intervals_px)
        top_raw[2] = FiniteInterval(39.0, 55.0)
        top = replace(top, trace_position_intervals_px=tuple(top_raw),
                      full_interval_px=FiniteInterval(30.0, 50.0),
                      full_direction_interval_degrees=FiniteInterval(-3.0, -0.3),
                      observed_direction_interval_degrees=FiniteInterval(-3.0, -0.3))
        proof = build(top, bottom, scope)
        for binding, band in ((top, proof.top_position_hull_px), (bottom, proof.bottom_position_hull_px)):
            for step in range(31):
                trace = proof.sequence_span_px.minimum + proof.sequence_span_px.width * step / 30.0
                for position_fraction in (0.0, 0.25, 0.5, 0.75, 1.0):
                    position = binding.full_interval_px.minimum + binding.full_interval_px.width * position_fraction
                    for angle_fraction in (0.0, 0.25, 0.5, 0.75, 1.0):
                        direction = binding.full_direction_interval_degrees
                        angle = direction.minimum + direction.width * angle_fraction
                        value = position + math.tan(math.radians(angle)) * (trace-proof.lane_reference_trace_px)
                        self.assertTrue(band.contains(value))
                for region in (binding.physical_line_region, binding.effective_physical_line_region):
                    for first, second in zip(region.vertices, (*region.vertices[1:], region.vertices[0])):
                        for fraction in (0.0, 0.3, 0.7, 1.0):
                            position = first[0] * fraction + second[0] * (1.0-fraction)
                            slope = first[1] * fraction + second[1] * (1.0-fraction)
                            self.assertTrue(band.contains(position+slope*(trace-region.reference_trace_px),
                                                          epsilon=1.0e-12))
            for interval in binding.trace_position_intervals_px:
                self.assertTrue(band.contains(interval.minimum))
                self.assertTrue(band.contains(interval.maximum))
        self.assertEqual(proof.top_position_hull_px.maximum, 55.0)

    def test_continuity_cannot_discard_original_joint_or_raw_and_adds_no_lazy_solver(self):
        scope = _scope()
        top, bottom = _pair(scope)
        reference = scope.domain.common_interior_px.center
        joint = PhysicalLineRegion(reference, ((39.0, -0.01), (41.0, -0.01),
                                               (41.0, 0.01), (39.0, 0.01)))
        original_traces = (25, 55, 70)
        original_raw = tuple(FiniteInterval(38.5, 41.5) for _ in original_traces)
        effective_traces = scope.registered_trace_coordinates_px
        effective_raw = tuple(FiniteInterval(39.9, 40.1) if trace == 50 else FiniteInterval(38.5, 41.5)
                              for trace in effective_traces)
        constraint = NativeTraceContinuityConstraint(
            "native-direction:continuity", top.observation_id, top.role, scope.original_top_query.query_id,
            effective_traces, joint, effective_traces, effective_raw,
            (ObservationId("native-direction:original-transition"),))
        top = replace(top, physical_line_region=joint, source_spanning_continuous=False,
            trace_coordinates_px=original_traces, trace_position_intervals_px=original_raw,
            native_continuity_constraint=constraint)
        self.assertLess(constraint.physical_line_region.project(reference).width, joint.project(reference).width)
        with patch("x5crop.detection.photo_geometry.native_trace_continuity._region",
                   side_effect=AssertionError("proof must not construct a new joint")):
            reservation = bounds(top, bottom)
            proof = build(top, bottom, scope)
            verify(proof, top, bottom, scope=scope)
        self.assertIsNotNone(proof)
        for trace in (proof.sequence_span_px.minimum, proof.sequence_span_px.maximum):
            original = joint.project(trace)
            self.assertTrue(proof.top_position_hull_px.contains(original.minimum))
            self.assertTrue(proof.top_position_hull_px.contains(original.maximum))
        self.assertGreaterEqual(reservation.value_visit_bound, 128 * len(effective_traces))
        self.assertEqual(reservation.retained_byte_bound, bounds(*_pair(scope)).retained_byte_bound)

    def test_same_id_nonextreme_direction_raw_or_joint_changes_invalidate_parent_digest(self):
        scope = _scope()
        top, bottom = _pair(scope)
        proof = build(top, bottom, scope)
        raw = list(top.trace_position_intervals_px)
        raw[2] = FiniteInterval(39.0, 41.0)
        joint = top.physical_line_region
        changes = (
            replace(top, observation_id=ObservationId("native-direction:changed-parent")),
            replace(top, canonical_direction_degrees=-0.95),
            replace(top, fit_direction_interval_degrees=FiniteInterval(-1.05, -0.95)),
            replace(top, trace_position_intervals_px=tuple(raw)),
            replace(top, physical_line_region=replace(joint, vertices=(*joint.vertices, (40.0, -0.017)))),
        )
        for changed in changes:
            with self.subTest(changed=changed):
                rebuilt = build(changed, bottom, scope)
                self.assertIsNotNone(rebuilt)
                # These changes leave extreme bands intact. IDs and complete
                # streamed provenance must still reject the old proof.
                self.assertEqual(rebuilt.top_position_hull_px, proof.top_position_hull_px)
                with self.assertRaises(ValueError):
                    verify(proof, changed, bottom)
        with self.assertRaises(ValueError):
            verify(proof, top, bottom, lane_reference_trace_px=proof.lane_reference_trace_px+1.0)
        altered_scope = replace(scope, domain=replace(scope.domain, source_extent=WorkspaceExtent(301, 280)))
        with self.assertRaises(ValueError):
            verify(proof, top, bottom, scope=altered_scope)

    def test_mirrored_sequence_and_swapped_source_axes_preserve_ordered_bands(self):
        scope = _scope()
        top, bottom = _pair(scope)
        original = build(top, bottom, scope)
        swapped = _scope(width_axis=BoundaryAxis.Y, source_extent=WorkspaceExtent(280, 300))
        swapped_proof = build(*_pair(swapped), swapped)
        self.assertEqual(swapped_proof.sequence_span_px, original.sequence_span_px)
        self.assertEqual(swapped_proof.top_position_hull_px, original.top_position_hull_px)
        self.assertEqual(swapped_proof.bottom_position_hull_px, original.bottom_position_hull_px)
        length = scope.domain.source_extent.width
        mirrored_traces = tuple(sorted(length-1-trace for trace in scope.registered_trace_coordinates_px))
        mirrored_scope = _scope(direction=-1, traces=mirrored_traces)

        def mirrored(binding):
            region = binding.physical_line_region
            def direction(interval):
                return FiniteInterval(-interval.maximum, -interval.minimum)
            return replace(binding, trace_coordinates_px=mirrored_traces,
                trace_position_intervals_px=tuple(reversed(binding.trace_position_intervals_px)),
                canonical_direction_degrees=-binding.canonical_direction_degrees,
                fit_direction_interval_degrees=direction(binding.fit_direction_interval_degrees),
                full_direction_interval_degrees=direction(binding.full_direction_interval_degrees),
                observed_direction_interval_degrees=direction(binding.observed_direction_interval_degrees),
                physical_line_region=PhysicalLineRegion(length-1-region.reference_trace_px,
                    tuple((position, -slope) for position, slope in region.vertices)))
        mirrored_proof = build(mirrored(top), mirrored(bottom), mirrored_scope)
        self.assertIsNotNone(mirrored_proof)
        self.assertAlmostEqual(mirrored_proof.sequence_span_px.minimum, length-1-original.sequence_span_px.maximum)
        self.assertAlmostEqual(mirrored_proof.sequence_span_px.maximum, length-1-original.sequence_span_px.minimum)
        for name in ("top_position_hull_px", "bottom_position_hull_px"):
            self.assertAlmostEqual(getattr(mirrored_proof, name).minimum, getattr(original, name).minimum)
            self.assertAlmostEqual(getattr(mirrored_proof, name).maximum, getattr(original, name).maximum)

    def test_typed_marker_rejects_invalid_span_identity_and_unknown_parent_direction(self):
        scope = _scope()
        top, bottom = _pair(scope)
        proof = build(top, bottom, scope)
        invalid = (
            {"frame_ordinal": True}, {"frame_ordinal": 0}, {"width_axis": "x"},
            {"sequence_span_px": FiniteInterval.exact(30.0)},
            {"sequence_span_px": FiniteInterval(-0.6, 50.0)},
            {"sequence_span_px": FiniteInterval(30.0, 300.0)},
            {"top_observation_id": str(top.observation_id)},
            {"top_observation_id": bottom.observation_id},
            {"top_position_hull_px": proof.bottom_position_hull_px},
            {"top_geometry_fingerprint": "unknown"},
        )
        for values in invalid:
            with self.subTest(values=values), self.assertRaises((ValueError, TypeError)):
                replace(proof, **values)
        unknown = replace(top, canonical_direction_degrees=None)
        with self.assertRaises(ValueError):
            verify(proof, unknown, bottom)
        with self.assertRaises(TypeError):
            verify({"measured": True}, top, bottom)

    def test_raw_outside_full_visible_frame_is_rejected_instead_of_dropped(self):
        scope = _scope()
        top, bottom = _pair(scope)
        traces = (0, *top.trace_coordinates_px)
        changed = replace(top, trace_coordinates_px=traces,
            trace_position_intervals_px=(FiniteInterval(20.0, 60.0), *top.trace_position_intervals_px))
        self.assertIsNone(build(changed, bottom, scope))

    def test_each_native_joint_keeps_its_own_reference(self):
        scope = _scope()
        top, bottom = _pair(scope)
        original = build(top, bottom, scope)
        region = top.physical_line_region
        reference = region.reference_trace_px - 7.0
        shifted = PhysicalLineRegion(reference, tuple(
            (position + slope * (reference-region.reference_trace_px), slope)
            for position, slope in region.vertices))
        proof = build(replace(top, physical_line_region=shifted), bottom, scope)
        self.assertAlmostEqual(proof.top_position_hull_px.minimum, original.top_position_hull_px.minimum)
        self.assertAlmostEqual(proof.top_position_hull_px.maximum, original.top_position_hull_px.maximum)

    def test_statistical_uncertainty_is_not_clipped_to_native_slope_limit(self):
        scope = _scope()
        _, bottom = _pair(scope)
        top = _binding(scope, BoundaryRole.TOP, 40.0, angle=-3.9,
                       full=FiniteInterval(-4.5, -3.5))
        region = top.physical_line_region
        top = replace(top, physical_line_region=PhysicalLineRegion(region.reference_trace_px,
            tuple((position, max(slope, math.tan(math.radians(-4.0))))
                  for position, slope in region.vertices)))
        proof = build(top, bottom, scope)
        self.assertIsNotNone(proof)
        for trace in (proof.sequence_span_px.minimum, proof.sequence_span_px.maximum):
            value = top.full_interval_px.minimum + math.tan(math.radians(-4.5)) * (
                trace-proof.lane_reference_trace_px)
            self.assertTrue(proof.top_position_hull_px.contains(value))
        singular = replace(top, full_direction_interval_degrees=FiniteInterval(-90.0, -3.5),
                           observed_direction_interval_degrees=FiniteInterval(-90.0, -3.5))
        self.assertIsNone(build(singular, bottom, scope))

    def test_unmeasurable_canonical_or_native_joint_is_not_a_measured_marker(self):
        scope = _scope()
        top, bottom = _pair(scope)
        unmeasured = _binding(scope, BoundaryRole.TOP, 40.0, angle=4.1,
                              full=FiniteInterval(3.9, 4.3))
        self.assertIsNone(build(replace(unmeasured, physical_line_region=top.physical_line_region), bottom, scope))
        region = top.physical_line_region
        unmeasured_joint = PhysicalLineRegion(region.reference_trace_px,
            (*region.vertices, (40.0, math.tan(math.radians(4.1)))))
        self.assertIsNone(build(replace(top, physical_line_region=unmeasured_joint), bottom, scope))


if __name__ == "__main__":
    unittest.main()
