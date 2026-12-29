"""One physical calibration, with independent protection for each delivered photo."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

from tools.tests.affine_tiff_support import sampling_footprint
from x5crop.domain import Box, FiniteInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.direct_composition import (
    WindowGuard, _companion_reserve, _strip_balance, compose_source, inferred_cycle, reserve_inferred_sides,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.output_model import fixed_output_rectangle
from x5crop.detection.photo_geometry.source_geometry import SourceFixedOutputSize
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse


def rectangle(x, y, w, h):
    return ((x, y), (x+w, y), (x+w, y+h), (x, y+h))


def photo(index, x, w, h):
    output = sampling_footprint(Box(0, 0, 400, 200), WorkspaceExtent(400, 200),
        requested=rectangle(x, 50., 106., 53.), mandatory=rectangle(x, 50., w, h))
    return replace(output, geometry_id=f"slot:{index}",
                   envelope=replace(output.envelope, lane_ordinal=index))


class DirectCompositionTest(unittest.TestCase):
    def test_inferred_edge_retains_independent_width_from_its_own_parent_only(self):
        from x5crop.detection.photo_geometry.template_placement import PositionSource
        ns = SimpleNamespace
        measured = ns(position_source=PositionSource.OBSERVED_TRANSITION,
            line_evidence=ns(observation_id='edge', reference_trace_px=45.,
                             physical_position_offset_px=FiniteInterval.exact(0.)),
            full_position_interval_px=FiniteInterval(117., 118.))
        inferred = ns(position_source=PositionSource.INFERRED_SEQUENCE,
            line_evidence=ns(observation_id='edge', reference_trace_px=45.))
        frame = ns(start=inferred, end=measured)
        self.assertEqual(_companion_reserve(frame, 1, 100.), (True, 17.))
        self.assertEqual(_companion_reserve(frame, -1, 100.), (False, 218.))
        template = ns(direction=1, frame_width_px=FiniteInterval(95., 99.))
        owner = ns(frame_member_indices=(), placements=(ns(frames=(frame,), sequence_fit=ns(template=template)),))
        row = sampling_footprint(Box(0, 0, 400, 200), WorkspaceExtent(400, 200),
            requested=rectangle(17., 50., 106., 53.), mandatory=rectangle(20., 50., 100., 50.))
        original = compose_source((row,))
        updated = reserve_inferred_sides(owner, original).windows[0]
        self.assertEqual(updated.required_source_footprint, original.windows[0].required_source_footprint)
        self.assertEqual(updated.guard.length.minimum,
                         max(18., min(p[0] for p in original.windows[0].required_source_footprint)))
        inferred.line_evidence.observation_id = 'unrelated'
        self.assertIsNone(_companion_reserve(frame, 1, 100.))
        self.assertEqual(reserve_inferred_sides(owner, original), original)

    def test_strip_correction_preserves_the_centre_and_never_refills_the_other_axis(self):
        original = photo(1, 20., 100., 55.)
        # The physical constraints recede by one pixel at the top and
        # three at the bottom. The smaller reduction binds both sides.
        updated = sampling_footprint(Box(0, 0, 400, 200), original.source_extent,
            requested=rectangle(20., 50., 106., 53.), mandatory=rectangle(20., 51., 100., 51.))
        prior = FiniteInterval(50., 105.)
        before = compose_source((original,)).windows[0]
        after = compose_source((updated,), prior_normals=(prior,)).windows[0]
        self.assertEqual(after.joint_spans_px, (before.joint_spans_px[0], 53.))
        self.assertEqual({y for _, y in after.required_source_footprint}, {51., 104.})
        self.assertEqual(after.expected_dimensions(0., after.fixed_size.raster_target(400)), after.joint_spans_px)
        self.assertTrue(after.supported)
        with self.assertRaisesRegex(ValueError, "escaped"):
            compose_source((updated,), prior_normals=(FiniteInterval(52., 107.),))

    def test_strip_excess_requires_unanimous_centres_and_stops_at_each_limit(self):
        for axis in (0, 1):
            def corners(a, b):
                return tuple(p[::2*axis-1] for p in rectangle(20., a, 60., b-a))
            def observed(a, b, d=0.):
                return SimpleNamespace(envelope=SimpleNamespace(canonical_source_footprint=corners(a, b),
                    feasible_source_footprint=corners(a-1, b+1+d)))
            def balance(members, a=22., b=130., target=105.):
                return _strip_balance(members, axis, FiniteInterval(20., 140.), corners(a, b), 116., target)
            left = observed(24., 126.)
            right = observed(36., 129.)
            self.assertEqual(balance((left,)), -8)
            self.assertEqual(balance((left, observed(28., 129.))), -3)
            self.assertEqual(balance((left,), target=114.5), -1)
            self.assertEqual(balance((left, right)), 0)
            self.assertEqual(balance((left, observed(26., 130., 6.))), 0)
            self.assertEqual(balance((right,), 31., 138.), 5)
            self.assertEqual(balance((right,)), 0)

    def test_exact_span_reuses_both_endpoints_without_moving_a_slack_axis(self):
        size = SourceFixedOutputSize("strip", 100., 50.)
        extent = WorkspaceExtent(400, 200)
        mandatory = rectangle(.1, .3, 100., 50.)
        for axis, order in ((BoundaryAxis.X, 1), (BoundaryAxis.Y, -1)):
            def place(width, height):
                return fixed_output_rectangle(size, axis, mandatory, extent,
                    preferred_center=(180., 90.), joint_size=(width, height)[::order])
            self.assertEqual(place(100., 50.), mandatory)
            larger = place(100., 55.)
            self.assertEqual({x for x, _ in larger}, {.1, 100.1})
            self.assertAlmostEqual(max(y for _, y in larger), 55.3)
            self.assertGreater(min(x for x, _ in place(99., 50.)), .1)

    def test_maxima_from_different_photos_do_not_combine_into_a_larger_crop(self):
        a = photo(1, 20., 108., 50.)
        b = photo(2, 175., 100., 54.)
        plan = compose_source((a, b))
        self.assertTrue(plan.supported)
        self.assertEqual((plan.width_px, plan.height_px), (108., 54.))
        target = a.fixed_size.raster_target(400)
        self.assertEqual([w.joint_spans_px for w in plan.windows], [(108., target[1]), (target[0], 54.)])
        for window, original in zip(plan.windows, (a, b), strict=True):
            self.assertEqual(window.joint_spans_px, window.expected_dimensions(0., target))
            self.assertEqual(window.joint_spans_px, compose_source((original,)).windows[0].joint_spans_px)
            self.assertEqual(window.mandatory_source_footprint, original.mandatory_source_footprint)
            self.assertEqual(window.member_budgets, (window.coverage,))
            x, y = zip(*window.required_source_footprint)
            self.assertAlmostEqual(max(x)-min(x), window.joint_spans_px[0])
            self.assertAlmostEqual(max(y)-min(y), window.joint_spans_px[1])
        with self.assertRaisesRegex(ValueError, "physical calibrations"):
            compose_source((a, replace(b, fixed_size=replace(b.fixed_size, source_geometry_id="other"))))

    def test_final_raster_target_covers_rotation_and_outward_rounding_in_both_orientations(self):
        from x5crop.geometry.affine import AffineCoordinateTransform, MAXIMUM_CLEANUP_ANGLE_DEGREES
        from x5crop.geometry.convex import mapped_half_open_box

        size = SourceFixedOutputSize("strip", 2823.25, 1910.7)
        target = size.raster_target(16000)
        self.assertAlmostEqual(target[0]/target[1], size.frame_width_px/size.frame_height_px)
        self.assertGreater(size.raster_target(40000)[0], target[0])
        for order in (1, -1):
            for angle in (-MAXIMUM_CLEANUP_ANGLE_DEGREES, 0., MAXIMUM_CLEANUP_ANGLE_DEGREES):
                rotation = AffineCoordinateTransform.expanded_rotation(*(16000, 4500)[::order], angle)
                for phase in (.001, .499, .501, .999):
                    polygon = rectangle(100.+phase, 200.-phase, *target[::order])
                    box = mapped_half_open_box(polygon, rotation.map_point)
                    w, h = (box.right-box.left, box.bottom-box.top)[::order]
                    self.assertLessEqual(w, size.output_width_px)
                    self.assertLessEqual(h, size.output_height_px)

    def test_a_wider_photo_does_not_discharge_another_transport_obligation(self):
        plan = compose_source((photo(1, 20., 109., 50.), photo(2, 175., 100., 54.)), cycle=107.)
        self.assertTrue(plan.supported)
        self.assertEqual([w.joint_spans_px[0] for w in plan.windows], [109., 107.])
        self.assertFalse(replace(plan, inferred_cycle_px=108.).supported)

    def test_target_is_direct_and_one_excess_axis_cannot_be_offset_by_another(self):
        plan = compose_source((photo(1, 20., 100., 50.),))
        self.assertEqual((plan.width_px, plan.height_px), plan.windows[0].fixed_size.raster_target(400))
        self.assertFalse(compose_source((photo(1, 20., 111., 40.),)).supported)
        self.assertFalse(compose_source((photo(1, 20., 100., 50.),), cycle=111.).supported)

    def test_spare_space_can_move_between_axes_but_never_spends_mandatory(self):
        plan = compose_source((photo(1, 20., 100., 55.),))
        self.assertAlmostEqual(plan.width_px * plan.height_px, 106.*53.)
        self.assertEqual(plan.height_px, 55.)
        self.assertLess(plan.width_px, 106.)
        self.assertTrue(plan.supported)
        tight = compose_source((photo(1, 20., 105., 54.),))
        self.assertEqual((tight.width_px, tight.height_px), (105., 54.))
        self.assertTrue(tight.supported)

    def test_transport_axis_rotates_and_last_photo_keeps_its_real_end(self):
        size = SourceFixedOutputSize("vertical", 100., 50.)
        mandatory = rectangle(20., 99.5, 50., 100.)
        window = fixed_output_rectangle(size, BoundaryAxis.Y, mandatory, WorkspaceExtent(400, 200),
                                        preferred_center=(45., 180.))
        x, y = zip(*window)
        self.assertEqual((max(x)-min(x), min(y), max(y)), (53., 93.5, 199.5))

    def test_interior_review_uses_local_unassigned_span_or_a_single_transport_step(self):
        from x5crop.detection.photo_geometry.fixed_window_center_review import _interior_reference

        row = photo(1, 20., 100., 50.)
        pitch = FiniteInterval(101., 108.)
        left, right = FiniteInterval(10., 17.), FiniteInterval(122., 125.)
        self.assertEqual(_interior_reference(row, pitch, left, None), FiniteInterval(16., 124.))
        for a, b in ((left, right), (right, left)):
            self.assertEqual(_interior_reference(row, pitch, a, b), FiniteInterval(17.5, 122.5))
        self.assertIsNone(_interior_reference(row, pitch, left, left))
        end = photo(2, 299., 100., 50.)
        self.assertEqual(_interior_reference(end, pitch, None, None), FiniteInterval(291.5, 399.5))

    def test_tight_face_never_rounds_inwards(self):
        low, high = 1965.8072188330948, 4614.5
        size = SourceFixedOutputSize("vertical", 2439., 100.)
        window = fixed_output_rectangle(size, BoundaryAxis.Y,
            rectangle(20., low, 100., high-low), WorkspaceExtent(400, 5000))
        self.assertLessEqual(min(y for _, y in window), low)
        self.assertGreaterEqual(max(y for _, y in window), high)

    def test_independent_interval_moves_the_window_without_overwriting_original_corners(self):
        row = photo(1, 20., 100., 50.)
        guard = WindowGuard(FiniteInterval(15., 123.), FiniteInterval(48., 101.))
        plan = compose_source((row,), guards=(guard,))
        self.assertTrue(plan.supported)
        window, = plan.windows
        self.assertEqual(window.mandatory_source_footprint, row.mandatory_source_footprint)
        self.assertEqual(min(x for x, _ in window.required_source_footprint), 15.)
        self.assertEqual(max(x for x, _ in window.required_source_footprint), 123.)
        self.assertFalse(compose_source((row,), guards=(guard.include(FiniteInterval(-2., 20.)),)).supported)

    def test_balanced_review_does_not_drift_back_to_the_canonical_center(self):
        row = photo(1, 20., 100., 50.)
        window = rectangle(17., 50., 106., 53.)
        balanced = replace(row, balanced_review_width=True, requested_source_footprint=window,
                           required_source_footprint=window)
        solved, = compose_source((balanced,)).windows
        xs = [x for x, _ in solved.required_source_footprint]
        self.assertAlmostEqual((min(xs)+max(xs))/2., 70.)
        self.assertLess(max(xs)-min(xs), 106.)

    def test_optical_clearance_applies_to_the_wider_delivered_window(self):
        from x5crop.detection.photo_geometry.native_compartment_output import _optical_windows_clear
        protection = SimpleNamespace(width_axis=BoundaryAxis.X, direction=1,
            long_intervals=(FiniteInterval(100., 200.), FiniteInterval(204., 304.)))
        def pair(width):
            return tuple(SimpleNamespace(required_source_footprint=rectangle(
                center - width / 2, 0., width, 55.)) for center in (150., 254.))
        self.assertTrue(_optical_windows_clear(pair(106.), protection))
        self.assertFalse(_optical_windows_clear(pair(110.), protection))

    def test_lane_boundary_has_no_authority_to_clip_a_joint_window(self):
        a = photo(1, 20., 100., 50.)
        a = replace(a, sampling_authority_box=Box(20, 0, 151, 200))
        b = photo(2, 175., 109., 53.)
        self.assertTrue(compose_source((a, b)).supported)
        # Only a real obligation of the first photo can cross the lane now.
        plan = compose_source((a, b), guards=(WindowGuard(FiniteInterval(18., 122.)), WindowGuard()))
        self.assertFalse(plan.supported)
        self.assertTrue(any(not f.source_boundary for f in plan.windows[0].saturation_facts))

    def test_only_fully_unbound_inner_slots_require_a_transport_reserve(self):
        anchor = SimpleNamespace(use=SequenceBindingUse.PHASE_ANCHOR,
                                 full_position_interval_px=FiniteInterval(14., 16.))
        fit = SimpleNamespace(template=SimpleNamespace(frame_width_px=FiniteInterval(97., 100.),
            nominal_gap_px=FiniteInterval(5., 15.)),
            phase_lattice_fit=SimpleNamespace(absolute_phase_interval_px=FiniteInterval(20., 31.)),
            role_bindings=(None, anchor, None, None, anchor, None))
        self.assertEqual(inferred_cycle(fit), 107.)
        fit.role_bindings = (None, None, anchor, None, anchor, None)
        self.assertEqual(inferred_cycle(fit), 0.)
