"""Exercise the two source measurements without constructing an output permit."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import numpy as np
from scipy.ndimage import label

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.native_carrier_extent import CarrierSidePlan
from x5crop.detection.photo_geometry.native_dark_carrier import (
    DarkCarrierPlan, DarkCarrierRead, _common_direct_role, observe_dark_carrier, validate_dark_carrier,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import NativePhotoMaterialTextureWindow
from x5crop.detection.photo_geometry.native_scoped_photo_texture import (
    ScopedPhotoTextureSeed, _connected_window_seeds, _local_bands, _occupied_components,
)
from x5crop.detection.photo_geometry import native_scoped_texture_stage as stage
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse


class DarkCarrierTest(unittest.TestCase):
    def setUp(self):
        top = CarrierSidePlan("top", FiniteInterval(20., 54.), 65, 12, 2)
        bottom = replace(top, query_id="bottom")
        traces = (24, 72, 128)
        self.plan = DarkCarrierPlan(160, (0, 160), FiniteInterval(9., 150.), 8, traces, BoundaryRole.BOTTOM,
                                    tuple((trace, FiniteInterval(118.5, 121.5)) for trace in traces), top, bottom)
        self.pixels = np.full((160, 160, 3), 1000, dtype=np.uint16)
        self.pixels[40:120] = 5000

    def test_measured_direct_peaks_join_opposite_rail_in_both_orientations(self):
        for role, interval in ((BoundaryRole.BOTTOM, FiniteInterval(118.5, 121.5)),
                               (BoundaryRole.TOP, FiniteInterval(37.5, 40.5))):
            plan = replace(self.plan, direct_role=role, measured_peaks=tuple((x, interval) for x in self.plan.traces))
            read = observe_dark_carrier(self.pixels, plan)
            self.assertEqual(read.protected_normal_interval_px, FiniteInterval(37.5, 121.5))
            validate_dark_carrier(read, plan)
            self.assertLess(DarkCarrierRead(1, 1, plan, read).retained_byte_bound, plan.temporary_byte_bound)
            with self.assertRaises(ValueError):
                validate_dark_carrier(replace(read, protected_normal_interval_px=FiniteInterval(38., 121.)), plan)
            with self.assertRaises(ValueError):
                validate_dark_carrier(replace(read, top=replace(read.top, median_twice_rgb_hex="00")), plan)
            with self.assertRaises(ValueError):
                DarkCarrierRead(1, 2, plan, read)

    def test_unrelated_dark_margins_or_disconnected_film_cannot_confirm_the_photo(self):
        for rows, columns in ((slice(70, 78), slice(None)), (slice(None), slice(85, 95)),
                              (slice(0, 40), slice(None))):
            pixels = self.pixels.copy()
            pixels[rows, columns] = 5000 if rows.start == 0 else 1000
            self.assertIsNone(observe_dark_carrier(pixels, self.plan).protected_normal_interval_px)
        shifted = replace(self.plan, measured_peaks=(*self.plan.measured_peaks, (72, FiniteInterval(85., 89.))))
        self.assertIsNone(observe_dark_carrier(self.pixels, shifted).protected_normal_interval_px)
        inverted = 65535 - self.pixels
        self.assertIsNone(observe_dark_carrier(inverted, self.plan).protected_normal_interval_px)

    def test_detached_kernel_size_marks_are_protected_at_the_outermost_column(self):
        self.pixels[22:24, 150] = 6000
        observed = observe_dark_carrier(self.pixels, self.plan)
        self.assertEqual(observed.protected_normal_interval_px.minimum, 19.5)
        validate_dark_carrier(observed, self.plan)

    def test_all_members_must_share_the_direct_role_and_have_full_spatial_support(self):
        binding = NS(role=BoundaryRole.BOTTOM, measurement_scope_id="s", has_aperture_role_authority=True,
                     source_spanning_continuous=True, independent_support_region_count=3,
                     trace_position_intervals_px=(FiniteInterval(3., 4.),))
        fit = NS(boundary_use=OutputBoundaryUse.APERTURE_PAIR, direct_pair=False, single_side_inferred=True,
                 direct_bindings=(binding,))
        other = NS(**vars(binding))
        assessment = NS(registration=NS(scope=NS(scope_id="s")),
                        member_fits=(fit, NS(**{**vars(fit), "direct_bindings": (other,)})))
        self.assertEqual(_common_direct_role(assessment), BoundaryRole.BOTTOM)
        other.role = BoundaryRole.TOP
        self.assertIsNone(_common_direct_role(assessment))
        other.role = binding.role
        other.independent_support_region_count = 2
        self.assertIsNone(_common_direct_role(assessment))


class BilateralTextureTest(unittest.TestCase):
    def setUp(self):
        self.window = NativePhotoMaterialTextureWindow(ObservationId("raw:1"), 5, 10, 6, 21, 5)
        self.point = NS(physical_position_interval_px=FiniteInterval(10.5, 15.5), trace_coordinate_px=7)
        self.box = Box(0, 0, 15, 30)
        self.mask = np.ones((30, 15), dtype=bool)
        self.seeds = tuple(ScopedPhotoTextureSeed(ObservationId(f"cell:{i}"), box, box)
                           for i, box in enumerate((Box(4, 0, 9, 5), Box(6, 23, 11, 28))))

    def witness(self):
        labels, _ = label(self.mask)
        plan = NS(oriented_source_box=self.box, seeds=self.seeds)
        components = _occupied_components(labels, plan)
        return _connected_window_seeds(self.window, self.point, 1, 0, self.box, self.mask, labels,
                                       components, bilateral=True)

    def test_requires_two_complete_distinct_cells_and_the_whole_original_peak(self):
        self.assertEqual(self.witness(), self.seeds)
        self.mask[13, 7] = False
        self.assertIsNone(self.witness())
        self.mask[13, 7] = True
        self.mask[26, 8] = False
        self.assertIsNone(self.witness())
        self.mask[26, 8] = True
        self.seeds = (self.seeds[0], replace(self.seeds[1], occupancy_id=self.seeds[0].occupancy_id))
        self.assertIsNone(self.witness())

    def test_no_connectivity_is_borrowed_from_unread_gaps(self):
        self.mask[22, :] = False
        self.assertIsNone(self.witness())
        second = replace(self.window, trace_start=30, trace_stop=35)
        self.assertEqual(_local_bands((second, self.window, self.window), Box(0, 0, 40, 30), 2),
                         ((1, 14), (26, 39)))

    def test_original_peaks_used_by_a_fitted_member_cannot_refute_an_unanchored_group(self):
        edge = NS(observation_id="edge", transition_ids=("shared",))
        registration = NS(registered=NS(observations=(edge,)))
        fit = NS(direct_bindings=(NS(role=BoundaryRole.BOTTOM, observation_id="edge"),))
        competition = NS(fit_groups=(), conditional_fit_groups=(NS(fit=fit),), enclosing_support_fits=())
        with patch.object(stage, "_unanchored", return_value=()), patch.object(
                stage, "_group_raw_ids", return_value=(("family", ("member",), ("shared", "other")),)):
            self.assertEqual(stage._unfitted_group_targets(NS(registration=registration, competition=competition),
                                                         BoundaryRole.BOTTOM), ("other",))
