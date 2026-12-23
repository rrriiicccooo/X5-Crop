"""The delivered size is solved once from the complete physical set."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

from tools.tests.affine_tiff_support import sampling_footprint
from x5crop.domain import Box, FiniteInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.direct_composition import WindowGuard, compose_source, inferred_cycle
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
    def test_independent_axes_share_the_largest_required_span(self):
        a = photo(1, 20., 108., 50.)
        b = photo(2, 175., 100., 54.)
        plan = compose_source((a, b))
        self.assertTrue(plan.supported)
        self.assertEqual((plan.width_px, plan.height_px), (108., 54.))
        for window, original in zip(plan.windows, (a, b), strict=True):
            self.assertEqual(window.joint_spans_px, (108., 54.))
            self.assertEqual(window.mandatory_source_footprint, original.mandatory_source_footprint)
            self.assertEqual(window.member_budgets, (window.coverage,))
            x, y = zip(*window.required_source_footprint)
            self.assertEqual((max(x)-min(x), max(y)-min(y)), (108., 54.))

    def test_target_is_direct_and_one_excess_axis_cannot_be_offset_by_another(self):
        plan = compose_source((photo(1, 20., 100., 50.),))
        self.assertEqual((plan.width_px, plan.height_px), (106., 53.))
        self.assertFalse(compose_source((photo(1, 20., 111., 40.),)).supported)
        self.assertFalse(compose_source((photo(1, 20., 100., 50.),), cycle=111.).supported)

    def test_spare_space_can_move_between_axes_but_never_spends_mandatory(self):
        plan = compose_source((photo(1, 20., 100., 54.),))
        self.assertAlmostEqual(plan.width_px * plan.height_px, 106.*53.)
        self.assertEqual(plan.height_px, 54.)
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
        self.assertEqual(solved.required_source_footprint, window)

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
        plan = compose_source((a, b))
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
