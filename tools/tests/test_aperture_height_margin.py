"""Independent stations, complete raw guards and delivery-only height reduction."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

from tools.tests.affine_tiff_support import sampling_footprint
from tools.tests.test_direct_composition import rectangle
from x5crop.domain import Box, FiniteInterval as Span, WorkspaceExtent
from x5crop.detection.photo_geometry.aperture_height_margin import (
    _confirmed_windows, _face_pair, _slot,
)
from x5crop.detection.photo_geometry.direct_composition import compose_source, WindowGuard
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossEvidence, CrossHeightProjectionBasis, CrossLineProjectionBasis, CrossPairSupportMode,
)


def example(index):
    x = 100 + (index-1)*1200
    image = rectangle(x, 100., 1000., 500.)
    row = sampling_footprint(Box(0, 0, 3800, 800), WorkspaceExtent(3800, 800),
        requested=rectangle(x-30., 85., 1060., 530.), mandatory=image)
    row = replace(row, geometry_id=f"output:{index}", envelope=replace(row.envelope,
        lane_ordinal=index, canonical_source_footprint=image, feasible_source_footprint=image))

    def edge(role, h):
        region = PhysicalLineRegion(x+500., ((h, 0.),))
        positions = (Span(h-1, h+1),)*10
        traces = tuple(range(x+50, x+1000, 100))
        return NS(role=role, observation_id=role.value, evidence=CrossEvidence.DIRECT, role_authorized=True,
            physical_line_region=region, effective_physical_line_region=region,
            conditional_family_ids=(), coarse_native_constraint=None, native_continuity_constraint=None,
            full_direction_interval_degrees=Span.exact(0.), full_interval_px=positions[0],
            trace_coordinates_px=traces, trace_position_intervals_px=positions,
            effective_trace_coordinates_px=traces, effective_trace_position_intervals_px=positions)

    fit = NS(direct_pair=True, boundary_use=OutputBoundaryUse.APERTURE_PAIR,
        direct_bindings=(edge(BoundaryRole.TOP, 100.), edge(BoundaryRole.BOTTOM, 600.)),
        height_projection_basis=CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL,
        line_projection_basis=CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION,
        lane_reference_trace_px=x+500., pair_support_mode=CrossPairSupportMode.SHARED_TRACES)
    scale = NS(maximum=20.)
    geometry = NS(height_state=NS(extent_projection_px=lambda: Span(490., 510.)),
        scale_authority=NS(width_axis_px_per_mm=scale, height_axis_px_per_mm=scale))
    frame = NS(lane_ordinal=index, start=NS(line_evidence=None, full_position_interval_px=Span.exact(x)),
               end=NS(line_evidence=None, full_position_interval_px=Span.exact(x+1000)))
    placement = NS(cross_fit=fit, native_support_protections=(), native_support_connections=(),
                   placement_id=row.envelope.placement_id, source_scan_geometry=geometry,
                   photo_frame_measurement_scope=None, frames=(None,)*(index-1)+(frame,))
    return row, placement


class ApertureHeightTest(unittest.TestCase):
    def setUp(self):
        self.rows, self.placements = zip(*(example(k) for k in (1, 2, 3)))
        self.plan = compose_source(self.rows)
        self.pairs = [_slot(r, w, (p,), 500.) for r, w, p in
                      zip(self.rows, self.plan.windows, self.placements, strict=True)]

    def test_registered_apertures_keep_the_same_centre_and_all_protection(self):
        out = _confirmed_windows(self.rows, self.plan, self.pairs)
        self.assertTrue(out.supported)
        for w, old in zip(out.windows, self.plan.windows, strict=True):
            self.assertIsNotNone(w.aperture_height)
            self.assertGreater(w.aperture_height.trim(), 0)
            self.assertNotEqual(w.aperture_height.peer_ordinal, w.lane_ordinal)
            self.assertEqual(w.mandatory_source_footprint, old.mandatory_source_footprint)
            self.assertEqual(w.joint_spans_px, w.expected_dimensions(0., w.fixed_size.raster_target(3800)))
            self.assertGreaterEqual(w.joint_spans_px[1], 510.)
            self.assertEqual(w.joint_spans_px[0], old.joint_spans_px[0])
            self.assertFalse(replace(w, aperture_height=replace(w.aperture_height,
                                                               peer_ordinal=w.lane_ordinal)).supported)
            self.assertFalse(replace(w, requested_source_footprint=old.requested_source_footprint).supported)
            with self.assertRaises(ValueError):
                w.expected_dimensions(10., w.fixed_size.raster_target(3800))

    def test_repeated_stations_or_incompatible_third_photo_do_not_confirm_height(self):
        a, b, c = self.pairs
        for pairs in ((a, None, None), (a, a, a), (a, b, replace(c, height=Span(505., 506.)))):
            self.assertIs(_confirmed_windows(self.rows, self.plan, pairs), self.plan)

    def test_single_unpaired_peak_still_protects_the_whole_outward_interval(self):
        p = self.placements[0]
        top, bottom = p.cross_fit.direct_bindings
        top.trace_coordinates_px = (125,)+top.trace_coordinates_px
        top.trace_position_intervals_px = (Span(60., 101.),)+top.trace_position_intervals_px
        a = _slot(self.rows[0], self.plan.windows[0], (p,), 500.)
        self.assertLess(a.protected.minimum, 60.)
        out = _confirmed_windows(self.rows, self.plan, [a, *self.pairs[1:]])
        self.assertIs(out.windows[0], self.plan.windows[0])
        self.assertIsNot(out.windows[1], self.plan.windows[1])

    def test_pair_requires_both_raw_faces_across_three_regions_and_a_physical_line(self):
        p = self.placements[0]
        a, b = p.cross_fit.direct_bindings
        def pair():
            return _face_pair(p, Span(80., 1120.), Span(100., 1100.), 500.)
        self.assertIsNotNone(pair())
        b.role_authorized = False
        self.assertIsNone(pair())
        b.role_authorized = True
        a.physical_line_region = None
        self.assertIsNone(pair())
        a.physical_line_region = a.effective_physical_line_region
        b.trace_coordinates_px = tuple(t+1 for t in b.trace_coordinates_px)
        self.assertIsNone(pair())
        b.trace_coordinates_px = a.trace_coordinates_px
        # Both faces exist, but the local measured interval contradicts H.
        b.trace_position_intervals_px = (Span(650., 651.),)+b.trace_position_intervals_px[1:]
        self.assertIsNone(pair())

    def test_missing_member_or_extra_guard_is_never_spent(self):
        r, w, p = self.rows[0], self.plan.windows[0], self.placements[0]
        self.assertIsNone(_slot(r, w, (), 500.))
        self.assertIsNone(_slot(r, w, (p, p), 500.))
        self.assertIsNone(_slot(r, replace(w, guard=WindowGuard(cross=Span(95., 605.))), (p,), 500.))
        self.assertIsNone(_slot(r, w, (NS(placement_id="unrelated"),), 500.))
