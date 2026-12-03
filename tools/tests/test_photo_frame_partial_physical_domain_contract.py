"""Contracts for scoped partial native aperture physical protection.

The cases use the existing typed synthetic Frame ledger, but the assertions
are independent interval checks.  No TIFF, golden, reference, or production
detector is involved.
"""

from __future__ import annotations

from dataclasses import replace
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.tests.photo_geometry_support import make_side_measurement_set
from tools.tests.test_native_photo_frame_height_contract import (
    FRAME_COORDINATES,
    _calibration,
    _direct_fit,
    _frame_fixture,
    _partial_frame_fixture,
    _single_side_fit,
)
from tools.tests.template_test_support import placement_direction
from x5crop.domain import EvidenceState, FiniteInterval, PositiveInterval
from x5crop.detection.photo_geometry.boundary_fitting import fit_format_bound_boundary_observation
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.template_cross_model import CrossRoleBinding
from x5crop.detection.photo_geometry.sequence_connection_model import (
    SequenceConnectionConstraint,
)
from x5crop.detection.photo_geometry.template_direct_role_aperture_domain import (
    DirectRoleApertureDomainBasis,
    assess_direct_role_aperture_domain_authority,
)
from x5crop.detection.photo_geometry.template_photo_frame_height import (
    frame_binding_projection,
    frame_partial_native_edge_projection,
    frame_partial_role_aperture_authority,
    native_photo_frame_partial_projection_bounds,
)
from x5crop.detection.photo_geometry.template_photo_support import (
    native_sequence_projection,
)


def _measured_cross_binding(scope, role, coordinate):
    """Use the real raw-to-fit-to-binding owners, including the 4-degree cap."""
    traces = scope.registered_trace_coordinates_px
    measurement = make_side_measurement_set(
        tuple((coordinate,) for _ in traces), transition_half_width_px=3.0,
    )
    query = replace(
        measurement.query,
        boundary_axis=BoundaryAxis.Y,
        purpose=(QueryPurpose.TOP_CORRIDOR if role == BoundaryRole.TOP
                 else QueryPurpose.BOTTOM_CORRIDOR),
        trace_positions_px=traces,
    )
    transitions = tuple(
        replace(
            transition,
            trace_coordinate_px=trace,
            peak_width_px=6.0,
            left_texture_mean=1.0 if role == BoundaryRole.TOP else 5.0,
            right_texture_mean=5.0 if role == BoundaryRole.TOP else 1.0,
        )
        for transition, trace in zip(measurement.transitions, traces, strict=True)
    )
    measurement = replace(measurement, query=query, transitions=transitions)
    observation = fit_format_bound_boundary_observation(
        measurement,
        transition_ids=tuple(item.transition_id for item in transitions),
        role=role,
        source_axis_long=BoundaryAxis.X,
        boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
    )
    if observation is None:
        raise AssertionError('synthetic complete raw measurement must fit')
    run = SimpleNamespace(role_hint=role, run_id=f'measured-partial:{role.value}',
                          trace_coordinates_px=traces, support_fraction=1.0,
                          continuous_support_fraction=1.0)
    binding = CrossRoleBinding.from_measurement(
        run, observation, lane_reference_trace_px=10.0,
    )
    return replace(binding, measurement_scope_id=scope.scope_id)


class PhotoFramePartialPhysicalDomainContractTest(unittest.TestCase):
    def test_partial_projection_forecast_does_not_run_geometry_and_keeps_all_members(self):
        _, _, _, scopes, _ = _partial_frame_fixture()
        _, members, _ = _calibration(scopes)
        _, alternatives, _ = _calibration(scopes, include_alternatives=True)
        with patch(
            'x5crop.detection.photo_geometry.template_photo_frame_height.frame_binding_projection',
            side_effect=AssertionError('a forecast cannot execute physical projection'),
        ), patch(
            'x5crop.detection.photo_geometry.template_photo_frame_height.frame_partial_native_edge_projection',
            side_effect=AssertionError('a forecast cannot execute native projection'),
        ):
            first = native_photo_frame_partial_projection_bounds(scopes, members)
            complete = native_photo_frame_partial_projection_bounds(scopes, alternatives)
        self.assertGreater(first[0], 0)
        self.assertGreater(first[1], 0)
        self.assertGreater(complete[0], first[0])
        self.assertGreater(complete[1], first[1])
        _, _, _, ordinary_scopes = _frame_fixture()
        _, ordinary_members, _ = _calibration(ordinary_scopes)
        self.assertEqual(
            native_photo_frame_partial_projection_bounds(ordinary_scopes, ordinary_members),
            (0, 0),
        )

    def test_joint_widening_can_reject_a_narrow_old_box(self):
        """A real native joint at the last trace must not be discarded."""

        sequence, direct, edges, scopes, fact = _partial_frame_fixture(
            trace_coordinates=(55, 72),
            trace_lattice=(25, 40, 55, 70, 72, 105, 120, 135, 150, 185, 200, 215, 230),
            edge_slope=0.08,
        )
        _, _, calibration = _calibration(scopes)
        anchor = _single_side_fit(scopes[0])
        anchor_binding = replace(
            anchor.direct_bindings[0],
            fit_direction_interval_degrees=FiniteInterval(-4.0, 4.0),
            full_direction_interval_degrees=FiniteInterval(-4.0, 4.0),
            observed_direction_interval_degrees=FiniteInterval(-4.0, 4.0),
        )
        anchor = replace(anchor, direct_bindings=(anchor_binding,))

        trace_span = FiniteInterval(
            min(fact.trace_coordinates_px) - 0.5,
            max(fact.trace_coordinates_px) + 0.5,
        )
        native = scopes[0].domain.end
        native_x = frame_partial_native_edge_projection(
            sequence.role_bindings[1], native, trace_span
        )
        old_x = frame_binding_projection(
            anchor_binding,
            anchor.lane_reference_trace_px,
            sequence.role_bindings[1].full_position_interval_px,
        )
        height = calibration.height_px
        old_domain = FiniteInterval(
            old_x.maximum,
            old_x.minimum + height.minimum,
        )
        physical_x = frame_binding_projection(
            anchor_binding,
            anchor.lane_reference_trace_px,
            native_x,
        )
        physical_domain = FiniteInterval(
            physical_x.maximum,
            physical_x.minimum + height.minimum,
        )

        # The old selected-domain box alone would accept both observed ends.
        self.assertTrue(
            old_domain.contains(trace_span.minimum)
            and old_domain.contains(trace_span.maximum)
        )
        self.assertGreater(native_x.maximum, old_x.maximum + 1.0)
        self.assertGreater(physical_domain.minimum, old_domain.minimum)

        authority = frame_partial_role_aperture_authority(
            sequence, direct, scopes[0], anchor, calibration
        )
        fact_result = authority.facts[0]
        self.assertEqual(authority.state, EvidenceState.CONTRADICTED)
        self.assertEqual(
            fact_result.failure_kind.value,
            "support_outside_aperture_domain",
        )
        self.assertEqual(fact_result.guaranteed_aperture_interval_px, physical_domain)

    def test_native_projection_keeps_original_joint_when_connection_is_narrower(self):
        """A connection enclosure may narrow, never erase, the original joint."""

        sequence, _, edges, scopes, fact = _partial_frame_fixture(
            trace_coordinates=(40, 41, 42),
            edge_slope=0.08,
        )
        edge = edges[1]
        raw = tuple(
            FiniteInterval(
                79.5 + 0.08 * (trace - 10.0) - 0.04,
                80.5 + 0.08 * (trace - 10.0) - 0.04,
            )
            for trace in edge.trace_coordinates_px
        )
        constraint = SequenceConnectionConstraint(
            edge.observation_id,
            "partial-physical-domain:connection",
            edge.transition_ids,
            edge.physical_line_region,
            edge.trace_coordinates_px,
            raw,
            FiniteInterval(79.5, 80.5),
        )
        connected_edge = replace(
            edge,
            position_protection_interval_px=FiniteInterval(79.5, 80.5),
            sequence_connection_constraint=constraint,
        )
        connected_native = replace(
            scopes[0].domain.end,
            observation=connected_edge,
        )
        trace_span = FiniteInterval(
            min(fact.trace_coordinates_px) - 0.5,
            max(fact.trace_coordinates_px) + 0.5,
        )
        position = FiniteInterval(
            min(sequence.role_bindings[1].full_position_interval_px.minimum,
                connected_edge.effective_full_position_interval_px.minimum),
            max(sequence.role_bindings[1].full_position_interval_px.maximum,
                connected_edge.effective_full_position_interval_px.maximum),
        )
        original = native_sequence_projection(
            position,
            edge.full_direction_interval_degrees,
            edge.reference_trace_px,
            edge.physical_line_region,
            trace_span,
        )
        connection_only = native_sequence_projection(
            position,
            edge.full_direction_interval_degrees,
            edge.reference_trace_px,
            constraint.physical_line_region,
            trace_span,
        )
        projected = frame_partial_native_edge_projection(
            sequence.role_bindings[1], connected_native, trace_span
        )

        self.assertLessEqual(projected.minimum, original.minimum)
        self.assertGreaterEqual(projected.maximum, original.maximum)
        self.assertLessEqual(projected.minimum, connection_only.minimum)
        self.assertGreaterEqual(projected.maximum, connection_only.maximum)
        self.assertLess(connection_only.maximum, original.maximum)

    def test_binding_wider_than_native_is_retained_by_the_hull(self):
        sequence, _, _, scopes, fact = _partial_frame_fixture()
        wider_binding = replace(
            sequence.role_bindings[1],
            full_position_interval_px=FiniteInterval(78.0, 84.0),
        )
        trace_span = FiniteInterval(
            min(fact.trace_coordinates_px) - 0.5,
            max(fact.trace_coordinates_px) + 0.5,
        )
        projected = frame_partial_native_edge_projection(
            wider_binding,
            scopes[0].domain.end,
            trace_span,
        )
        self.assertLessEqual(projected.minimum, 78.0)
        self.assertGreaterEqual(projected.maximum, 84.0)

    def test_projection_uses_every_fact_trace_and_half_pixel_span(self):
        sequence, _, _, scopes, fact = _partial_frame_fixture(
            trace_coordinates=(40, 55, 70),
        )
        trace_span = FiniteInterval(39.5, 70.5)
        projected = frame_partial_native_edge_projection(
            sequence.role_bindings[1], scopes[0].domain.end, trace_span
        )
        endpoint_projection = native_sequence_projection(
            scopes[0].domain.end.observation.effective_full_position_interval_px,
            scopes[0].domain.end.observation.full_direction_interval_degrees,
            scopes[0].domain.end.observation.reference_trace_px,
            scopes[0].domain.end.observation.physical_line_region,
            trace_span,
        )
        self.assertEqual(
            (trace_span.minimum, trace_span.maximum),
            (min(fact.trace_coordinates_px) - 0.5,
             max(fact.trace_coordinates_px) + 0.5),
        )
        self.assertLessEqual(projected.minimum, endpoint_projection.minimum)
        self.assertGreaterEqual(projected.maximum, endpoint_projection.maximum)
        with self.assertRaisesRegex(ValueError, "complete fact trace span"):
            frame_partial_native_edge_projection(
                sequence.role_bindings[1], scopes[0].domain.end,
                FiniteInterval(39.5, 55.5),
            )

    def test_foreign_photo_native_edge_is_rejected(self):
        sequence, _, _, scopes, fact = _partial_frame_fixture()
        trace_span = FiniteInterval(
            min(fact.trace_coordinates_px) - 0.5,
            max(fact.trace_coordinates_px) + 0.5,
        )
        with self.assertRaisesRegex(ValueError, "borrowed another role"):
            frame_partial_native_edge_projection(
                sequence.role_bindings[1],
                scopes[1].domain.start,
                trace_span,
            )

    def test_old_unavailable_and_direct_pair_rejections_remain(self):
        sequence, direct, _, scopes, _ = _partial_frame_fixture()
        single_side = _single_side_fit(scopes[0])
        unavailable = frame_partial_role_aperture_authority(
            sequence, direct, scopes[0], single_side, None
        )
        self.assertEqual(unavailable.state, EvidenceState.UNAVAILABLE)
        self.assertEqual(
            unavailable.facts[0].basis,
            None,
        )

        direct_pair = _direct_fit(
            scopes[0],
            FRAME_COORDINATES[0],
            FRAME_COORDINATES[1],
            selected_direction=placement_direction(),
            name="partial-physical-domain:direct-pair",
        )
        direct_authority = frame_partial_role_aperture_authority(
            sequence, direct, scopes[0], direct_pair, None
        )
        self.assertEqual(direct_authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            direct_authority.facts[0].basis,
            DirectRoleApertureDomainBasis.DIRECT_APERTURE_PAIR,
        )

    def test_native_joint_and_raw_rejection_is_preserved_by_scoped_owner(self):
        """The complete native range can reject before scoped refinement."""

        sequence, direct, _, scopes, _ = _partial_frame_fixture(
            trace_coordinates=(22, 55),
        )
        cross = _direct_fit(
            scopes[0],
            FRAME_COORDINATES[0],
            FRAME_COORDINATES[1],
            selected_direction=placement_direction(),
            name="partial-physical-domain:joint-raw-direct",
        )
        top = _measured_cross_binding(scopes[0], BoundaryRole.TOP, FRAME_COORDINATES[0])
        bottom = _measured_cross_binding(scopes[0], BoundaryRole.BOTTOM, FRAME_COORDINATES[1])
        cross = replace(
            cross,
            top_fit_interval_px=top.fit_interval_px,
            bottom_fit_interval_px=bottom.fit_interval_px,
            top_full_interval_px=top.full_interval_px,
            bottom_full_interval_px=bottom.full_interval_px,
            direct_bindings=(top, bottom),
        )
        cap = math.tan(math.radians(4.0))
        for binding in (top, bottom):
            self.assertEqual(binding.independent_support_region_count, 3)
            self.assertTrue(binding.effective_source_spanning_continuous)
            self.assertIsNotNone(binding.physical_line_region)
            self.assertGreaterEqual(binding.full_direction_interval_degrees.minimum, -4.0)
            self.assertLessEqual(binding.full_direction_interval_degrees.maximum, 4.0)
            region = binding.physical_line_region
            for position, slope in region.vertices:
                self.assertLessEqual(abs(slope), cap + 1e-12)
                for trace, interval in zip(binding.trace_coordinates_px,
                                           binding.trace_position_intervals_px, strict=True):
                    self.assertTrue(interval.contains(
                        position + slope * (trace - region.reference_trace_px), epsilon=1e-8))
        global_authority = assess_direct_role_aperture_domain_authority(
            sequence, cross, direct
        )
        self.assertEqual(global_authority.state, EvidenceState.CONTRADICTED)

        scoped = frame_partial_role_aperture_authority(
            sequence, direct, scopes[0], cross, None
        )
        self.assertEqual(scoped.state, EvidenceState.CONTRADICTED)
        self.assertEqual(
            scoped.facts[0].basis,
            global_authority.facts[0].basis,
        )
        self.assertEqual(
            scoped.facts[0].role_position_interval_px,
            global_authority.facts[0].role_position_interval_px,
        )
        self.assertEqual(
            scoped.facts[0].cross_observation_ids,
            global_authority.facts[0].cross_observation_ids,
        )

    def test_old_contradicted_direct_pair_is_returned_unchanged(self):
        sequence, direct, _, scopes, _ = _partial_frame_fixture(
            trace_coordinates=(40, 55, 80),
            trace_lattice=(25, 40, 55, 70, 80, 105, 120, 135, 150, 185, 200, 215, 230),
        )
        cross = _direct_fit(
            scopes[0],
            FRAME_COORDINATES[0],
            FRAME_COORDINATES[1],
            selected_direction=placement_direction(),
            name="partial-physical-domain:old-reject",
        )
        global_authority = assess_direct_role_aperture_domain_authority(
            sequence, cross, direct
        )
        self.assertEqual(global_authority.state, EvidenceState.CONTRADICTED)
        scoped = frame_partial_role_aperture_authority(
            sequence, direct, scopes[0], cross, None
        )
        self.assertEqual(scoped, global_authority)

    def test_direct_pair_without_same_scope_role_proof_becomes_unavailable(self):
        sequence, direct, _, scopes, _ = _partial_frame_fixture()
        base = _direct_fit(
            scopes[0],
            FRAME_COORDINATES[0],
            FRAME_COORDINATES[1],
            selected_direction=placement_direction(),
            name="partial-physical-domain:scope-required",
        )
        cross = replace(
            base,
            direct_bindings=tuple(
                replace(binding, measurement_scope_id=None)
                for binding in base.direct_bindings
            ),
        )
        global_authority = assess_direct_role_aperture_domain_authority(
            sequence, cross, direct
        )
        self.assertEqual(global_authority.state, EvidenceState.SUPPORTED)
        scoped = frame_partial_role_aperture_authority(
            sequence, direct, scopes[0], cross, None
        )
        self.assertEqual(scoped.state, EvidenceState.UNAVAILABLE)
        self.assertIsNone(scoped.facts[0].basis)

    def test_one_pixel_trace_overflow_stays_contradicted(self):
        sequence, direct, _, scopes, _ = _partial_frame_fixture(
            trace_coordinates=(40, 55, 80),
            trace_lattice=(25, 40, 55, 70, 80, 105, 120, 135, 150, 185, 200, 215, 230),
        )
        _, _, calibration = _calibration(scopes)
        authority = frame_partial_role_aperture_authority(
            sequence, direct, scopes[0], _single_side_fit(scopes[0]), calibration
        )
        self.assertEqual(authority.state, EvidenceState.CONTRADICTED)
        self.assertEqual(
            authority.facts[0].failure_kind.value,
            "support_outside_aperture_domain",
        )


if __name__ == "__main__":
    unittest.main()
