"""A measured frame may discharge only its own reserve in an already safe strip."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

from tools.tests.test_direct_composition import photo
from x5crop.domain import FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.direct_composition import (
    WindowGuard, compose_source, _contain_contour_centers,
)
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.measured_transport import measured_transport_windows
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, PositionSource
from x5crop.detection.photo_geometry.template_model import (
    SequenceBindingUse, SequenceRoleBinding, SequenceRoleLineEvidence,
)


def anchor(x):
    key = ObservationId(f"anchor-{x}")
    line = SequenceRoleLineEvidence(key, 75., Span.exact(x), Span.exact(0.), PhysicalLineRegion(75., ((x, 0.),)))
    return SequenceRoleBinding(SequenceBindingUse.PHASE_ANCHOR, key, key, x, Span.exact(x), Span(x-1, x+1), line)


def frame_for(row, bindings):
    def edge(role, b):
        return NS(role=role, position_source=PositionSource.OBSERVED_TRANSITION,
                  position_observation_ids=(b.observation_id,), canonical_position_px=b.canonical_position_px,
                  full_position_interval_px=b.full_position_interval_px, line_evidence=b.line_evidence)
    fit = NS(role_bindings=bindings, template=NS(frame_width_px=Span(97., 103.)))
    frame = NS(lane_ordinal=1, start=edge(BoundaryRole.START, bindings[0]), end=edge(BoundaryRole.END, bindings[1]))
    placement = NS(placement_id=row.envelope.placement_id, frames=(frame,), sequence_fit=fit)
    output = NS(members=(row,), compartment_window=None, geometry_id=row.geometry_id, width_axis=row.width_axis,
                sequence_direction=row.sequence_direction, source_extent=row.source_extent,
                mandatory_source_footprint=row.mandatory_source_footprint, boundary_use=row.boundary_use)
    return NS(output_footprints=(output,), placements=(placement,), frame_member_indices=(),
              sequence_fit=fit, budget_supported=True)


class MeasuredTransportTest(unittest.TestCase):
    def setUp(self):
        self.row = photo(1, 20., 100., 50.)
        self.plan = compose_source((self.row,), cycle=109.)
        self.pair = (anchor(20.), anchor(120.))

    def test_cycle_and_all_member_checks_remain_replayable_in_either_direction(self):
        for direction in (1, -1):
            row = replace(self.row, sequence_direction=direction)
            original = compose_source((row,), cycle=109.)
            result = measured_transport_windows(frame_for(row, self.pair[::direction]), original)
            self.assertTrue(result.supported)
            self.assertEqual(original.width_px, 109.)
            self.assertLess(result.width_px, original.width_px)
            self.assertEqual(result.height_px, original.height_px)
            w, = result.windows
            self.assertEqual(w.mandatory_source_footprint, row.mandatory_source_footprint)
            self.assertEqual(w.joint_spans_px, w.expected_dimensions(109., row.fixed_size.raster_target(400)))
            self.assertEqual(w.measured_transport.protected_span(w), Span(19., 121.))
            self.assertFalse(replace(result, inferred_cycle_px=108.).supported)
            self.assertFalse(replace(result, windows=(replace(w, measured_transport=None),)).supported)
            changed = replace(w, measured_transport=replace(w.measured_transport, member_ids=()))
            with self.assertRaisesRegex(ValueError, "registered endpoints"):
                changed.expected_dimensions(109., row.fixed_size.raster_target(400))

    def test_weak_correlated_or_unregistered_evidence_keeps_the_reserve(self):
        a, b = self.pair
        for other in (replace(b, use=SequenceBindingUse.LOCAL_REFINEMENT),
                      replace(b, evidence_group_id=a.evidence_group_id),
                      replace(b, correlated_binding_group_ids=(b.observation_id, a.observation_id)),
                      replace(b, line_evidence=None),
                      replace(b, line_evidence=replace(b.line_evidence, physical_line_region=None)),
                      replace(b, line_evidence=replace(b.line_evidence, physical_position_offset_px=Span(0., 1.))),
                      replace(b, full_position_interval_px=Span(119., 130.)), anchor(110.)):
            common = frame_for(self.row, (a, other))
            self.assertIs(measured_transport_windows(common, self.plan), self.plan)

    def test_no_change_to_failed_or_mismatched_proposals_and_additional_guards(self):
        common = frame_for(self.row, self.pair)
        common.budget_supported = False
        self.assertIs(measured_transport_windows(common, self.plan), self.plan)
        common.budget_supported = True
        guarded = compose_source((self.row,), 109., guards=(WindowGuard(length=Span(20., 120.)),))
        self.assertIs(measured_transport_windows(common, guarded), guarded)
        common.placements[0].frames[0].lane_ordinal = 2
        self.assertIs(measured_transport_windows(common, self.plan), self.plan)
        common.placements[0].frames[0].lane_ordinal = 1
        common.placements[0].frames[0].end.position_observation_ids = ()
        self.assertIs(measured_transport_windows(common, self.plan), self.plan)

    def test_one_sided_contour_never_pads_the_other_side(self):
        for axis in (BoundaryAxis.X, BoundaryAxis.Y):
            polygon = self.row.mandatory_source_footprint
            if axis == BoundaryAxis.Y:
                polygon = tuple((y, x) for x, y in reversed(polygon))
            for direction in (1, -1):
                row = NS(enclosing_veto_indices=(), source_extent=self.row.source_extent, width_axis=axis,
                         mandatory_source_footprint=polygon)
                for dark in (False, True):
                    original = Span(20., 140.) if dark else Span(0., 120.)
                    part = NS(original_normal_interval_px=original)
                    read = NS(divider_ordinal=1, increasing_side_dark=dark, protected_limit_px=120. if dark else 20.)
                    coverage = NS(contour_reads=(read,), direction=direction, photos=(part, part))
                    centers = [70., 70.]
                    _contain_contour_centers(centers, (row, row), (106., 106.), coverage)
                    expected = [73., 70.] if dark else [70., 67.]
                    self.assertEqual(centers, expected[::direction])
