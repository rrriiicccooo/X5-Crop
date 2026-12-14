"""Paired short-edge observations can only add protection to an unselected proposal."""

from types import SimpleNamespace as Record
import unittest

from tools.tests.output_fixture_support import _lane, _placement
from x5crop.domain import EvidenceState, FiniteInterval
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.native_inferred_rim import (
    inferred_rim_purpose, measure_inferred_rim, protect_review_outputs, review_inferred_rim, rim_cost,
)
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_cross_model import CrossHeightInferenceBasis, CrossHeightProjectionBasis
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.template_output import output_footprint_from_template_placement
from x5crop.geometry.convex import convex_hull


class InferredRimTest(unittest.TestCase):
    def _fixture(self, sign=1):
        traces = (20, 40, 60)
        extent = (100, 120)
        role = BoundaryRole.BOTTOM if sign > 0 else BoundaryRole.TOP
        cross = Record(boundary_use=OutputBoundaryUse.APERTURE_PAIR, single_side_inferred=True,
            height_inference_basis=CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO,
            height_projection_basis=CrossHeightProjectionBasis.RETAINED_REVIEW_CANONICAL_HEIGHT,
            inferred_bindings=(Record(role=role),))
        fit = Record(template=Record(direction=1), role_bindings=(None, None),
                     phase_lattice_fit=Record(integer_slot_offset=0))
        placement = Record(cross_fit=cross, sequence_fit=fit, lane_id='lane', height_axis=BoundaryAxis.Y,
                           width_axis=BoundaryAxis.X, placement_id='parent', output_slot_count=1)
        query = Record(purpose=QueryPurpose.BOTTOM_CORRIDOR if sign > 0 else QueryPurpose.TOP_CORRIDOR,
            lane_id='lane', boundary_axis=BoundaryAxis.Y, trace_positions_px=traces, query_id='registered')
        domain = Record(width_axis=BoundaryAxis.X, direction=1, role_observation_ids=(None, None),
            phase_anchor_observation_ids=(None, None), integer_slot_offset=0, frame_ordinal=1, source_extent=extent)
        scope = Record(domain=domain, original_bottom_query=query, original_top_query=query,
                       registered_trace_coordinates_px=traces)
        output = Record(source_extent=extent, native_compartment_protection=None, mandatory_source_footprint=(),
                        envelope=Record(placement_id='parent', lane_ordinal=1))
        groups, transitions = [], []
        for index, trace in enumerate(traces):
            for offset, polarity, left, right in ((30, -sign, 80, 20), (40, sign, 20, 170)):
                x = 50 + sign * offset
                key = (trace, x)
                source = Record(source_id='source', source_extent=extent, boundary_axis=BoundaryAxis.Y,
                                trace_coordinate_px=trace, gradient_z_minimum=3)
                groups.append(Record(primitive_id=key, source=source, complete=True,
                    selection_basis='gradient', split_gradient_reversals=True,
                    reliable_gradient_partitions=((polarity, (x - 1, x, x + 1)),), candidate_peak_coordinates_px=(x,)))
                reference = Record(group_id=key, source_coordinate_px=x, candidate_ordinal=0, polarity=polarity)
                texture = Record(coherent_state=EvidenceState.SUPPORTED, coherent_background_preference_side=sign,
                    coherent_left_texture_mean=25 if sign > 0 else 2, coherent_right_texture_mean=2 if sign > 0 else 25)
                transitions.append(Record(trace_coordinate_px=trace, trace_ordinal=index,
                    physical_position_interval_px=FiniteInterval(x - 1, x + 1), query_id=query.query_id,
                    transition_id=key, peak_source=reference, polarity=polarity, gradient_z=4,
                    native_background_texture=texture, left_tone_mean=left if sign > 0 else right,
                    right_tone_mean=right if sign > 0 else left))
        measurement = Record(query=query, transitions=transitions, peak_source_groups=groups,
                             coverage=Record(complete=True), state=EvidenceState.SUPPORTED)
        return placement, (scope,), (output,), measurement, 'source'

    def test_trace_order_is_physical_and_both_orientations_keep_the_full_inner_cell(self):
        for sign in (1, -1):
            args = self._fixture(sign)
            args[3].transitions.reverse()
            proof, points = measure_inferred_rim(*args)
            self.assertEqual(len(proof.frame_pairs[0]), 3)
            self.assertEqual({y for _, y in points[0]}, {50 + sign * 30 + dx for dx in (-1.5, 1.5)})
            self.assertEqual({x for x, _ in points[0]}, {19.5, 20.5, 39.5, 40.5, 59.5, 60.5})

    def test_one_missing_peak_wrong_frame_or_ambiguous_tone_rejects_the_whole_frame(self):
        for mutate in (
            lambda m: m.transitions.pop(2),
            lambda m: setattr(m.transitions[2], 'trace_ordinal', 2),
            lambda m: setattr(m.transitions[2], 'polarity', 1),
            lambda m: setattr(m.transitions[2], 'left_tone_mean', 21),
            lambda m: setattr(m.transitions[3], 'right_tone_mean', 81),
            lambda m: setattr(m.transitions[3].native_background_texture, 'coherent_background_preference_side', -1),
            lambda m: setattr(m.peak_source_groups[3].source, 'source_id', 'other'),
            lambda m: setattr(m.peak_source_groups[2], 'complete', False),
            lambda m: setattr(m.peak_source_groups[2], 'reliable_gradient_partitions', ((-1, (79, 80)),)),
            lambda m: setattr(m.peak_source_groups[2], 'candidate_peak_coordinates_px', (80, 85)),
            lambda m: setattr(m.transitions[2], 'physical_position_interval_px', FiniteInterval(79, 90)),
            lambda m: setattr(m.coverage, 'complete', False),
        ):
            args = self._fixture()
            mutate(args[3])
            self.assertIsNone(measure_inferred_rim(*args))
        args = self._fixture()
        args[1][0].domain.integer_slot_offset = 1
        self.assertIsNone(measure_inferred_rim(*args))

    def test_full_physical_parent_is_never_replaced_or_resized(self):
        placement = _placement()
        self.assertIsNone(inferred_rim_purpose(placement))
        original = output_footprint_from_template_placement(placement, project_format_placement(placement),
            lane=_lane(), lane_ordinal=1, layout='horizontal')
        x = sum(p[0] for p in original.requested_source_footprint) / 4
        y = max(p[1] for p in original.requested_source_footprint) + 1
        outputs, budgets = protect_review_outputs(placement, (original,), (((x, y),),))
        self.assertEqual(outputs[0].mandatory_source_footprint,
                         convex_hull((*original.mandatory_source_footprint, (x, y))))
        self.assertEqual(outputs[0].fixed_size, original.fixed_size)
        self.assertEqual(outputs[0].envelope, original.envelope)
        self.assertEqual(budgets[0].geometry_id, original.geometry_id)
        _, impossible = protect_review_outputs(placement, (original,), (((x, 0), (x, 399)),))
        self.assertNotEqual(impossible[0].state, EvidenceState.SUPPORTED)

    def test_unfunded_review_does_not_touch_a_proposal(self):
        placement, scopes, outputs, measurement, source = self._fixture()
        batch = Record(complete=True, frame_scopes=scopes, live_retained_byte_bound=1)
        common = Record(outer_placement=placement, photo_frame_cross=batch)
        attempt = Record(common_output=common, plan=Record(admitted=False, support_connection_retained_byte_bound=0,
                                                         exterior_cross_retained_byte_bound=0))
        units, temporary, _ = rim_cost(measurement, outputs)
        proposal = Record(output_footprints=outputs, placement_id=placement.placement_id)
        for reserve, space in ((units - 1, temporary + 1), (units, temporary)):
            work = Record(work_units=0, maximum_work_units=reserve, maximum_temporary_bytes=space, retained_byte_bound=0)
            qualification = Record(work=work, evidence=None, scanner_stock_attempt=None)
            self.assertEqual(review_inferred_rim(qualification, proposal, common, attempt, (measurement,), source),
                             (qualification, proposal))
