"""Visible pixels retain line-family protection at true TIFF cell limits."""

from dataclasses import replace
import math
import random
import unittest

from tools.tests.output_fixture_support import _lane
from tools.tests.template_test_support import (
    placement_compose, placement_cross, placement_direction,
    placement_sequence, placement_template,
)
from x5crop.domain import Box, EvidenceState, FiniteInterval, WorkspaceExtent
from x5crop.formats import FramePhysicalSpec
from x5crop.detection.photo_geometry.template_model import SequenceRoleLineEvidence
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.template_output import (
    _footprint, _frame_boundary_residuals, _visible_projection_span,
    output_footprint_from_template_placement, template_direct_use_budget_assessment,
)
from x5crop.detection.photo_geometry.output_model import visible_mandatory_footprint


def _fixture(*, short_axis=100, joint=False):
    template = placement_template(1)
    sequence = placement_sequence(template)
    roles = list(sequence.role_bindings)
    edge = roles[1]
    roles[1] = replace(edge, line_evidence=SequenceRoleLineEvidence(
        observation_id=edge.observation_id, reference_trace_px=0.0,
        fit_position_interval_px=FiniteInterval.exact(200.0),
        fit_direction_interval_degrees=FiniteInterval(-2.1, -1.9),
        physical_line_region=(PhysicalLineRegion(0.0, tuple(
            (200.0,-math.tan(math.radians(angle))) for angle in (-2.1,-1.9))) if joint else None)))
    sequence = replace(sequence, role_bindings=tuple(roles))
    placement = placement_compose(template, sequence,
        placement_cross(template, direction=placement_direction()),
        frame_spec=FramePhysicalSpec(10.0, 24.0, 2.0))
    lane = _lane(short_axis_px=short_axis)
    return placement, project_format_placement(placement), lane


def _bounds(polygon):
    return (min(x for x,y in polygon), min(y for x,y in polygon),
            max(x for x,y in polygon), max(y for x,y in polygon))


class SourceVisibleSequenceProtectionContractTest(unittest.TestCase):
    def test_interval_padding_contains_every_visible_original_support_state(self):
        rng = random.Random(833)
        for _ in range(300):
            length = rng.randrange(1, 500)
            a,b = sorted((rng.uniform(-500,800),rng.uniform(-500,800)))
            left,right = rng.uniform(0,100),rng.uniform(0,100)
            span = FiniteInterval(a,b)
            projected = _visible_projection_span(span,length)
            # Independent set arithmetic on the padded *original* interval.
            low,high = max(-0.5,a-left),min(length-0.5,b+right)
            if low<=high:
                self.assertLessEqual(projected.minimum-left,low+1e-12)
                self.assertGreaterEqual(projected.maximum+right,high-1e-12)

    def test_disjoint_unpadded_support_can_bridge_into_source(self):
        original = FiniteInterval(120.0,140.0)
        projected = _visible_projection_span(original,100)
        self.assertEqual(projected,original)
        self.assertLess(projected.minimum-30.0,99.5)

    def test_pixel_cell_half_extent_is_preserved(self):
        projected = _visible_projection_span(FiniteInterval(-20.0,120.0),100)
        self.assertEqual(projected,FiniteInterval(-0.5,99.5))
        # The first pixel's left cell edge is a real source-domain witness.
        self.assertLessEqual(projected.minimum,-0.5)
        self.assertGreaterEqual(projected.maximum,99.5)

    def test_outside_rows_do_not_inflate_visible_orthogonal_width(self):
        placement,projection,lane = _fixture()
        frame = placement.frames[0]
        states = projection.states_for_frame(1)
        full = _frame_boundary_residuals(placement,frame,states)
        old_polygon = _footprint(placement,frame,projection,apply_residual=True,protected_states=full)
        original_evidence = frame.end.line_evidence
        output = output_footprint_from_template_placement(placement,projection,
            lane=lane,lane_ordinal=1,layout='horizontal')
        self.assertEqual(output.mandatory_source_footprint,_footprint(placement,frame,projection,
            apply_residual=True,source_extent=output.source_extent))
        old_bounds = _bounds(visible_mandatory_footprint(old_polygon,output.source_extent))
        self.assertGreater(old_bounds[2]-old_bounds[0],output.fixed_size.output_width_px)
        self.assertEqual(template_direct_use_budget_assessment(placement,output).state,EvidenceState.SUPPORTED)
        # Direct independent line evaluation across all visible rows and
        # interior slope states; no production residual formula is reused.
        left,top,right,bottom = _bounds(visible_mandatory_footprint(
            output.mandatory_source_footprint,output.source_extent))
        for iy in range(101):
            y=10.0+(99.5-10.0)*iy/100
            for ia in range(21):
                angle=-2.1+0.2*ia/20
                x=200.0-math.tan(math.radians(angle))*y
                self.assertLessEqual(left,x-0.5)
                self.assertGreaterEqual(right,x+0.5)
                self.assertLessEqual(top,y)
                self.assertGreaterEqual(bottom,y)
        self.assertEqual(frame.end.line_evidence,original_evidence)
        self.assertEqual(output.source_extent,WorkspaceExtent(500,100))

    def test_fully_observable_support_keeps_original_protection(self):
        placement,projection,lane = _fixture(short_axis=400)
        frame = placement.frames[0]
        states = projection.states_for_frame(1)
        self.assertEqual(_frame_boundary_residuals(placement,frame,states),
            _frame_boundary_residuals(placement,frame,states,source_extent=WorkspaceExtent(500,400)))

    def test_virtual_end_does_not_extend_cross_projection_beyond_source(self):
        placement,projection,_ = _fixture(short_axis=400)
        extent = WorkspaceExtent(150,400)
        mandatory = _footprint(placement,placement.frames[0],projection,
            apply_residual=True,source_extent=extent)
        left,top,right,bottom = _bounds(visible_mandatory_footprint(
            mandatory,extent))
        # The uncertain END is beyond x=200, but visible Cross witnesses stop
        # at x=149.5. Reintroducing that virtual END in the final projection
        # would expand TOP past the independent x=205 witness below.
        self.assertGreater(top,10.0-math.tan(math.radians(0.2))*55.0-1.0)
        for ix in range(101):
            x=100.0+49.5*ix/100
            for ia in range(21):
                angle=-0.2+0.4*ia/20
                shift=math.tan(math.radians(angle))*(x-150.0)
                self.assertLessEqual(top,10.0+shift-0.5)
                self.assertGreaterEqual(bottom,250.0+shift+0.5)
                self.assertLessEqual(left,x)
                self.assertGreaterEqual(right,x)
        self.assertGreater(placement.frames[0].end.full_position_interval_px.minimum,149.5)

    def test_joint_line_family_and_its_interior_states_remain_protected(self):
        placement,projection,lane = _fixture(joint=True)
        region = placement.frames[0].end.line_evidence.physical_line_region
        output = output_footprint_from_template_placement(placement,projection,
            lane=lane,lane_ordinal=1,layout='horizontal')
        left,top,right,bottom = _bounds(visible_mandatory_footprint(
            output.mandatory_source_footprint,output.source_extent))
        for weight in (0.0,0.25,0.5,0.75,1.0):
            position = weight*region.vertices[0][0]+(1-weight)*region.vertices[1][0]
            slope = weight*region.vertices[0][1]+(1-weight)*region.vertices[1][1]
            for y in (10.0,25.0,50.0,75.0,99.5):
                x=position+slope*y
                self.assertLessEqual(left,x-0.5)
                self.assertGreaterEqual(right,x+0.5)
                self.assertLessEqual(top,y)
                self.assertGreaterEqual(bottom,y)
        self.assertIs(placement.frames[0].end.line_evidence.physical_line_region,region)

    def test_internal_lane_edge_does_not_shrink_source_visible_requirement(self):
        placement,projection,lane = _fixture()
        inset = replace(lane,domain=replace(lane.domain,work_box=Box(0,50,500,100)))
        full_output = output_footprint_from_template_placement(placement,projection,
            lane=lane,lane_ordinal=1,layout='horizontal')
        inset_output = output_footprint_from_template_placement(placement,projection,
            lane=inset,lane_ordinal=1,layout='horizontal')
        self.assertEqual(full_output.mandatory_source_footprint,inset_output.mandatory_source_footprint)
        self.assertLess(_bounds(inset_output.mandatory_source_footprint)[1],50)
        self.assertTrue(any(not fact.source_boundary for fact in inset_output.saturation_facts))


if __name__=='__main__':
    unittest.main()
