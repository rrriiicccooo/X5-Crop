"""Typed contracts for Frame-scoped placement projection and output.

These tests use synthetic typed native ledgers only.  They do not read TIFFs,
gold reports, pixels, or grant Cross/Gate/release authority.
"""

from __future__ import annotations

from dataclasses import replace
import unittest

from tools.tests.output_fixture_support import _lane
from tools.tests.template_test_support import (
    phase_edge,
    placement_compose,
    placement_cross,
    placement_sequence,
    placement_template,
)
from x5crop.domain import EvidenceState, FiniteInterval, PositiveInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementQuery
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.template_common_output import common_h_output_footprint
from x5crop.detection.photo_geometry.template_cross_model import TemplateCrossInput
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    DirectRoleAuthorityFact,
)
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse
from x5crop.detection.photo_geometry.template_output import output_footprint_from_template_placement
from x5crop.detection.photo_geometry.template_photo_frame_measurement import PhotoFrameMeasurementScope
from x5crop.detection.photo_geometry.template_photo_frame_support import (
    PhotoFrameDomain,
    PhotoFrameNativeInput,
)
from x5crop.detection.photo_geometry.template_placement import compose_format_placement


SOURCE_EXTENT = WorkspaceExtent(1800, 400)
TRACE_LATTICE = tuple(range(0, 1201, 10))


def _frame_scope(sequence, *, frame_ordinal: int = 3) -> PhotoFrameMeasurementScope:
    role_ids = tuple(binding.observation_id for binding in sequence.role_bindings)
    anchors = tuple(
        binding.observation_id
        if binding is not None and binding.use == SequenceBindingUse.PHASE_ANCHOR
        else None
        for binding in sequence.role_bindings
    )
    edges = []
    native_inputs = []
    for index, identity in enumerate(role_ids):
        coordinate = sequence.model_role_positions_px[index]
        interval = FiniteInterval(coordinate - 1.0, coordinate + 1.0)
        edge = phase_edge(str(identity), coordinate)
        edge = replace(
            edge,
            observation_id=identity,
            run_id=f"native-run:{identity}",
            discovery_interval_px=interval,
            reference_trace_px=200.0,
            canonical_position_px=coordinate,
            fit_position_interval_px=interval,
            full_position_interval_px=interval,
            canonical_direction_degrees=0.0,
            fit_direction_interval_degrees=FiniteInterval(-0.1, 0.1),
            full_direction_interval_degrees=FiniteInterval(-0.1, 0.1),
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
            physical_line_region=PhysicalLineRegion(
                200.0,
                ((coordinate - 1.0, 0.0), (coordinate + 1.0, 0.0)),
            ),
        )
        fact = DirectRoleAuthorityFact(
            role_index=index,
            lane_ordinal=index // 2 + 1,
            role=BoundaryRole.START if index % 2 == 0 else BoundaryRole.END,
            observation_id=identity,
            evidence_group_id=identity,
            independent_support_region_count=3,
            bases=(DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,),
            blocking_material_conflict_ids=(),
            state=EvidenceState.SUPPORTED,
        )
        edges.append(edge)
        native_inputs.append(PhotoFrameNativeInput(index, identity, edge, fact))

    domain = PhotoFrameDomain(
        source_extent=SOURCE_EXTENT,
        width_axis=BoundaryAxis.X,
        direction=sequence.template.direction,
        role_observation_ids=role_ids,
        phase_anchor_observation_ids=anchors,
        integer_slot_offset=sequence.phase_lattice_fit.integer_slot_offset,
        frame_ordinal=frame_ordinal,
        start=native_inputs[2 * (frame_ordinal - 1)],
        end=native_inputs[2 * (frame_ordinal - 1) + 1],
        source_width_authority=None,
    )
    top_query = PhotoBoundaryMeasurementQuery(
        query_id="query:scope:top",
        registration_index=0,
        lane_id="lane:test",
        purpose=QueryPurpose.TOP_CORRIDOR,
        boundary_axis=BoundaryAxis.Y,
        trace_positions_px=TRACE_LATTICE,
        search_intervals_px=tuple(FiniteInterval(0.0, 1800.0) for _ in TRACE_LATTICE),
        transition_ownership_intervals_px=tuple(FiniteInterval(0.0, 1800.0) for _ in TRACE_LATTICE),
        expected_support_px=1.0,
        boundary_axis_scale_px_per_mm=PositiveInterval.exact(1.0),
        trace_axis_scale_px_per_mm=PositiveInterval.exact(1.0),
        measurement_halo_px=1,
        registration_provenance_ids=("scope:top",),
    )
    bottom_query = replace(top_query, query_id="query:scope:bottom", purpose=QueryPurpose.BOTTOM_CORRIDOR)
    return PhotoFrameMeasurementScope(
        scope_id=f"scope:frame-{frame_ordinal}",
        domain=domain,
        original_top_query=top_query,
        original_bottom_query=bottom_query,
        registered_trace_coordinates_px=tuple(
            trace for trace in TRACE_LATTICE
            if domain.common_interior_px is not None
            and trace - 1 >= domain.common_interior_px.minimum
            and trace + 1 <= domain.common_interior_px.maximum
        ),
    )


def _fixture():
    template = placement_template(6)
    sequence = placement_sequence(template)
    base = placement_compose(template, sequence, placement_cross(template))
    scope = _frame_scope(sequence)
    scoped_bindings = tuple(
        replace(
            binding,
            measurement_scope_id=scope.scope_id,
            trace_coordinates_px=scope.registered_trace_coordinates_px,
            trace_position_intervals_px=tuple(
                binding.full_interval_px
                for _ in scope.registered_trace_coordinates_px
            ),
            independent_support_region_count=3,
            source_spanning_continuous=True,
        )
        for binding in base.cross_fit.direct_bindings
    )
    scoped_cross = replace(
        base.cross_fit,
        direct_bindings=scoped_bindings,
        shared_trace_support_count=len(scope.registered_trace_coordinates_px),
    )
    scoped = replace(
        base,
        placement_id="placement:scoped-frame-3",
        cross_fit=scoped_cross,
        photo_frame_measurement_scope=scope,
    )
    return template, sequence, base, scoped, scope


class PhotoFrameOutputScopeContractTest(unittest.TestCase):
    def test_global_placement_remains_full_count_and_full_projection(self):
        template, sequence, base, _, _ = _fixture()
        self.assertEqual(template.count, 6)
        self.assertEqual(sequence.template.count, 6)
        self.assertEqual(base.output_slot_count, 6)
        projection = project_format_placement(base)
        self.assertEqual(projection.projected_frame_ordinals, ())
        self.assertEqual(len(projection.frame_states), 6)
        self.assertEqual(projection.states_for_frame(3), projection.frame_states[2])
        with self.assertRaises(ValueError):
            projection.states_for_frame(7)

    def test_scoped_cross_projects_only_target_ordinal_but_keeps_full_sequence(self):
        template, sequence, _, scoped, scope = _fixture()
        self.assertEqual(scoped.output_slot_count, 6)
        self.assertEqual(len(scoped.frames), 6)
        self.assertEqual(scoped.sequence_fit, sequence)
        self.assertEqual(scoped.photo_frame_measurement_scope, scope)
        projection = project_format_placement(scoped)
        self.assertEqual(projection.projected_frame_ordinals, (3,))
        self.assertEqual(len(projection.frame_states), 1)
        self.assertEqual(projection.states_for_frame(3), projection.frame_states[0])
        for ordinal in (1, 2, 4, 5, 6):
            with self.subTest(ordinal=ordinal), self.assertRaises(ValueError):
                projection.states_for_frame(ordinal)

    def test_scope_mismatch_or_removed_scope_is_rejected(self):
        template, sequence, base, scoped, scope = _fixture()
        other_scope = _frame_scope(sequence, frame_ordinal=4)
        with self.assertRaisesRegex(ValueError, "scope"):
            replace(scoped, photo_frame_measurement_scope=other_scope)
        with self.assertRaisesRegex(ValueError, "scope"):
            replace(scoped, photo_frame_measurement_scope=None)
        with self.assertRaisesRegex(ValueError, "scope"):
            replace(base, photo_frame_measurement_scope=scope)
        with self.assertRaisesRegex(ValueError, "scopes"):
            replace(
                scoped.cross_fit,
                direct_bindings=(
                    replace(
                        scoped.cross_fit.direct_bindings[0],
                        measurement_scope_id="scope:other",
                    ),
                    scoped.cross_fit.direct_bindings[1],
                ),
            )
        other_cross = replace(
            scoped.cross_fit,
            direct_bindings=tuple(
                replace(binding, measurement_scope_id=other_scope.scope_id)
                for binding in scoped.cross_fit.direct_bindings
            ),
        )
        with self.assertRaisesRegex(ValueError, "scope"):
            replace(base, cross_fit=other_cross, photo_frame_measurement_scope=scope)

    def test_compose_keyword_and_cross_input_scope_are_typed(self):
        template, sequence, base, scoped, scope = _fixture()
        scoped_cross = scoped.cross_fit
        composed = compose_format_placement(
            lane_id=base.lane_id,
            frame_spec=base.frame_spec,
            source_scan_geometry=base.source_scan_geometry,
            sequence_fit=sequence,
            global_lattice_authority=base.global_lattice_authority,
            cross_fit=scoped_cross,
            width_axis=base.width_axis,
            height_axis=base.height_axis,
            width_authority_px=base.width_authority_px,
            height_authority_px=base.height_authority_px,
            template=template,
            placement_id="placement:compose-scoped",
            photo_frame_measurement_scope=scope,
        )
        self.assertEqual(composed.photo_frame_measurement_scope, scope)
        self.assertEqual(composed.output_slot_count, 6)
        cross_input = TemplateCrossInput(
            template=template,
            fixed_height_px=scoped_cross.fixed_height_px,
            canonical_fixed_height_px=scoped_cross.fixed_height_px.center,
            lane_reference_trace_px=scope.domain.common_interior_px.center,
            top_bindings=(scoped_cross.direct_bindings[0],),
            bottom_bindings=(scoped_cross.direct_bindings[1],),
            registered_trace_coordinates_px=scope.registered_trace_coordinates_px,
            boundary_axis=BoundaryAxis.Y,
            photo_frame_measurement_scope=scope,
        )
        self.assertEqual(cross_input.photo_frame_measurement_scope, scope)
        with self.assertRaises(ValueError):
            replace(cross_input, photo_frame_measurement_scope=None)
        with self.assertRaises(ValueError):
            replace(
                cross_input,
                top_bindings=(replace(scoped_cross.direct_bindings[0], measurement_scope_id=None),),
            )

    def test_output_rejects_non_target_ordinal_and_preserves_full_physical_protection(self):
        _, _, base, scoped, scope = _fixture()
        lane = _lane(long_axis_px=1800, short_axis_px=400)
        global_projection = project_format_placement(base)
        scoped_projection = project_format_placement(scoped)
        global_output = output_footprint_from_template_placement(
            base, global_projection, lane=lane, lane_ordinal=3, layout="horizontal"
        )
        scoped_output = output_footprint_from_template_placement(
            scoped, scoped_projection, lane=lane, lane_ordinal=3, layout="horizontal"
        )
        self.assertEqual(scoped_output.fixed_size, global_output.fixed_size)
        self.assertEqual(scoped_output.mandatory_source_footprint, global_output.mandatory_source_footprint)
        self.assertEqual(scoped_output.requested_source_footprint, global_output.requested_source_footprint)
        self.assertEqual(scoped_output.required_source_footprint, global_output.required_source_footprint)
        self.assertEqual(scoped_output.boundary_protections, global_output.boundary_protections)
        with self.assertRaisesRegex(ValueError, "unobserved Frame"):
            output_footprint_from_template_placement(
                scoped, scoped_projection, lane=lane, lane_ordinal=2, layout="horizontal"
            )
        with self.assertRaisesRegex(ValueError, "scope"):
            output_footprint_from_template_placement(
                scoped, global_projection, lane=lane, lane_ordinal=3, layout="horizontal"
            )
        with self.assertRaisesRegex(ValueError, "scope"):
            output_footprint_from_template_placement(
                base, scoped_projection, lane=lane, lane_ordinal=3, layout="horizontal"
            )
        mismatched_lane = _lane(long_axis_px=1801, short_axis_px=400)
        with self.assertRaisesRegex(ValueError, "source extent"):
            output_footprint_from_template_placement(
                scoped, scoped_projection, lane=mismatched_lane, lane_ordinal=3, layout="horizontal"
            )
        self.assertEqual(scope.domain.source_extent, WorkspaceExtent(1800, 400))

    def test_common_h_can_reuse_same_target_ordinal_scoped_members(self):
        _, _, _, scoped, scope = _fixture()
        second = replace(scoped, placement_id="placement:scoped-frame-3:second")
        lane = _lane(long_axis_px=1800, short_axis_px=400)
        first_projection = project_format_placement(scoped)
        second_projection = project_format_placement(second)
        first_output = output_footprint_from_template_placement(
            scoped, first_projection, lane=lane, lane_ordinal=3, layout="horizontal"
        )
        second_output = output_footprint_from_template_placement(
            second, second_projection, lane=lane, lane_ordinal=3, layout="horizontal"
        )
        common = common_h_output_footprint(
            (scoped, second), (first_output, second_output)
        )
        self.assertEqual(common.members[0].lane_ordinal, scope.domain.frame_ordinal)
        self.assertEqual(common.members[1].lane_ordinal, scope.domain.frame_ordinal)
        self.assertEqual(common.fixed_size, first_output.fixed_size)


if __name__ == "__main__":
    unittest.main()
