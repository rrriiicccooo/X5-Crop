"""Original scanner perimeter and the material part of a whole-axis proof."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from tools.tests.test_direct_composition import rectangle
from x5crop.domain import Box, FiniteInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.direct_composition import DirectPhotoWindow, SourceComposition, WindowGuard
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_raster_exterior import (
    RasterExteriorRead, compose_raster_material, raster_exterior_plan, read_raster_exterior,
)
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse, fixed_output_coverage
from x5crop.detection.photo_geometry.source_geometry import SourceFixedOutputSize


def strip(vertical=False, direction=1):
    size = SourceFixedOutputSize("strip", 100., 180.)
    axis = BoundaryAxis.Y if vertical else BoundaryAxis.X
    extent = WorkspaceExtent(200, 400) if vertical else WorkspaceExtent(400, 200)
    authority = Box(0, 0, extent.width, extent.height)
    windows, rows = [], []
    for index, x in enumerate((40., 260.)[::direction], 1):
        polygon = rectangle(-.5, x, 200., 100.) if vertical else rectangle(x, -.5, 100., 200.)
        row = SimpleNamespace(geometry_id=f"slot:{index}", source_extent=extent, width_axis=axis,
            sequence_direction=direction, boundary_use=OutputBoundaryUse.APERTURE_PAIR,
            raster_axis_long_start_px=FiniteInterval.exact(x), mandatory_source_footprint=polygon,
            sampling_authority_box=authority, requested_source_footprint=polygon)
        budget = fixed_output_coverage(row)
        windows.append(DirectPhotoWindow(row.geometry_id, "lane:0", index, axis, direction,
            size, (100., 200.), extent, authority, polygon, WindowGuard(), polygon, polygon, (), budget, (budget,)))
        rows.append(row)
    original = SourceComposition.from_windows(100., tuple(windows))
    plan = raster_exterior_plan(original, rows, 20.)
    return original, rows, RasterExteriorRead(plan, plan.visits, 0, plan.temporary_bytes)


def scanner():
    image = np.full((200, 400, 3), (65500, 65511, 65535), dtype=np.uint16)
    image[12:, 10:-10] = 500
    return image


def two_rails(vertical=False, high=False, direction=1):
    original, rows, _ = strip(vertical, direction)
    size = SourceFixedOutputSize("strip", 90., 160.)
    windows = []
    for row, w in zip(rows, original.windows, strict=True):
        x = w.required_source_footprint[0][int(vertical)]

        def area(y, h):
            if high:
                y = 199.-y-h
            return rectangle(y, x, h, 100.) if vertical else rectangle(x, y, 100., h)

        row.mandatory_source_footprint = area(11.5, 169.)
        row.requested_source_footprint = area(2.5, 180.)
        row.raster_axis_long_start_px = None
        row.envelope = SimpleNamespace(boundary_use=row.boundary_use)
        row.enclosing_veto_indices = ()
        row.members = (SimpleNamespace(**vars(row)),)
        budget = fixed_output_coverage(row)
        windows.append(replace(w, fixed_size=size, joint_spans_px=(100., 180.),
            requested_source_footprint=row.requested_source_footprint, required_source_footprint=row.requested_source_footprint,
            mandatory_source_footprint=row.mandatory_source_footprint, coverage=budget, member_budgets=(budget,)))
    plan = SourceComposition.from_windows(0., tuple(windows))
    witnesses = (FiniteInterval(20.5, 190.5) if high else FiniteInterval(8.5, 178.5), FiniteInterval(24., 176.))
    phase = SimpleNamespace(composition=plan, output_footprints=tuple(rows), native_witness_ranges=witnesses)
    image = np.full((200, 400, 3), (65500, 65511, 65535), dtype=np.uint16)
    image[14:185, 10:-10] = 500
    if high:
        image = image[::-1]
    if vertical:
        image = image.transpose(1, 0, 2)
    read = raster_exterior_plan(plan, rows, 20., phase=phase)
    return phase, np.ascontiguousarray(image), RasterExteriorRead(read, read.visits, 0, read.temporary_bytes)


class ScannerMarginTest(unittest.TestCase):
    def test_preserve_member_and_native_witness_on_either_side_and_axis(self):
        for vertical in (False, True):
            for high in (False, True):
                for direction in (1, -1):
                    phase, image, reserve = two_rails(vertical, high, direction)
                    read = read_raster_exterior(image, reserve)
                    self.assertIs(read.high, high)
                    final = compose_raster_material(phase.composition, phase.output_footprints, read, 20., phase=phase)
                    self.assertTrue(final.supported)
                    for i, (w, prior) in enumerate(zip(final.windows, phase.composition.windows, strict=True)):
                        self.assertEqual(w.joint_spans_px, (100., (174., 171.)[i]))
                        self.assertEqual(w.mandatory_source_footprint, prior.mandatory_source_footprint)
                        self.assertEqual(w.raster_source_footprint, prior.mandatory_source_footprint)
                        for k in (0, 1):
                            before = [p[k] for p in prior.required_source_footprint]
                            after = [p[k] for p in w.required_source_footprint]
                            if k == int(vertical):
                                self.assertEqual(after, before)
                            else:
                                self.assertEqual((min if high else max)(after), (min if high else max)(before))

    def test_no_credit_for_disconnected_background_or_a_bright_opposite_edge(self):
        for change in ('opposite', 'single', 'end', 'depth', 'edge'):
            phase, image, reserve = two_rails()
            if change == 'opposite':
                image[183:, 20:150] = image[0, 0]
            elif change == 'single':
                image[3, 52, 1] -= 1
            elif change == 'end':
                image[80, 0, 0] -= 1
            elif change == 'depth':
                image[:22, 52] = image[0, 0]
            else:
                image[-1, 80, 0] -= 1
            read = read_raster_exterior(image, reserve)
            final = compose_raster_material(phase.composition, phase.output_footprints, read, 20., phase=phase)
            self.assertEqual(final.windows[0], phase.composition.windows[0], change)

    def test_cannot_transfer_a_read_to_other_probes_or_omit_the_phase(self):
        phase, image, reserve = two_rails()
        read = read_raster_exterior(image, reserve)
        altered = replace(read.plan, opposite_probes=read.plan.opposite_probes[::-1])
        with self.assertRaises(ValueError):
            compose_raster_material(phase.composition, phase.output_footprints, replace(read, plan=altered),
                                    20., phase=phase)
        with self.assertRaises(ValueError):
            compose_raster_material(phase.composition, phase.output_footprints, read, 20.)
        with self.assertRaises(ValueError):
            replace(read, high=not read.high)


class RasterExteriorTest(unittest.TestCase):
    def test_bound_first_change_and_keep_the_other_side_in_both_orientations(self):
        for vertical in (False, True):
            for high in (False, True):
                for direction in (1, -1):
                    old, rows, reserve = strip(vertical, direction)
                    image = scanner()
                    image[8:12, 250:370] = 500
                    if high:
                        image = image[::-1]
                    if vertical:
                        image = image.transpose(1, 0, 2)
                    read = read_raster_exterior(image, reserve)
                    self.assertIs(read.high, high)
                    new = compose_raster_material(old, rows, read, 20.)
                    self.assertTrue(new.supported)
                    for i, window in enumerate(new.windows):
                        cut = (11, 7)[::direction][i]
                        self.assertEqual(window.joint_spans_px, (100., 200.-cut))
                        self.assertEqual(window.raster_source_footprint, rows[i].mandatory_source_footprint)
                        self.assertEqual(window.member_budgets, (window.coverage,))
                        self.assertEqual(window.fixed_size, old.windows[i].fixed_size)
                        values = [p[0 if vertical else 1] for p in window.required_source_footprint]
                        self.assertEqual((min(values), max(values)),
                                         (-.5, 199.5-cut) if high else (cut-.5, 199.5))

    def test_one_code_in_one_channel_including_tilt_halo_never_counts_as_background(self):
        original, rows, reserve = strip()
        for x in (27, 100, 154):
            image = scanner()
            image[2, x, 1] -= 1
            read = read_raster_exterior(image, reserve)
            result = compose_raster_material(original, rows, read, 20.)
            self.assertEqual(result.windows[0], original.windows[0])
            self.assertEqual(result.windows[1].joint_spans_px, (100., 189.))
        # Support from the farther pair of samples can confirm a shallow
        # fringe but the first altered pixel still stops the removable band.
        image = scanner()
        image[9, 60:90, 1] -= 1
        result = compose_raster_material(original, rows, read_raster_exterior(image, reserve), 20.)
        self.assertEqual(result.windows[0].joint_spans_px, (100., 192.))

    def test_uniform_highlight_missing_end_or_broken_flank_cannot_shorten(self):
        original, rows, reserve = strip()
        for edit in ("flat", "both", "ends", "bright", "gap", "opposite", "one_channel"):
            image = scanner()
            if edit == "flat":
                image[:] = image[0, 0]
            elif edit == "both":
                image[-1] = image[0]
            elif edit == "ends":
                image[100, -1, 0] -= 1
            elif edit == "bright":
                image[12:19, 80:105] = 65200
            elif edit == "gap":
                image[:, 80:105] = image[0, 0]
            elif edit == "opposite":
                image[-1, 20:150] = image[0, 0]
            else:
                image[12:19, 80:105, 0] = 65500
            result = compose_raster_material(original, rows, read_raster_exterior(image, reserve), 20.)
            self.assertEqual(result.windows[0], original.windows[0], edit)

    def test_replay_rejects_invalid_profiles_or_insufficient_reserve(self):
        original, rows, reserve = strip()
        read = read_raster_exterior(scanner(), reserve)
        for fields in (dict(available_visits=reserve.plan.visits-1), dict(live_bytes=1),
                       dict(exterior_rgb=(65535,)), dict(profiles_hex=read.profiles_hex[2:]),
                       dict(profiles_hex="xx"+read.profiles_hex[2:])):
            with self.assertRaises(ValueError):
                replace(read, **fields)
        with self.assertRaises(ValueError):
            compose_raster_material(original, rows, replace(read, profiles_hex="00000000"+read.profiles_hex[8:]), 20.)
        with self.assertRaises(ValueError):
            read_raster_exterior(scanner(), read)
        with self.assertRaises(ValueError):
            read_raster_exterior(scanner().astype(np.uint8), reserve)
        with self.assertRaises(ValueError):
            compose_raster_material(original, rows, read, 21.)

    def test_independent_protection_and_all_original_rows_are_required(self):
        old, rows, reserve = strip()
        first, second = old.windows
        guard = WindowGuard(cross=FiniteInterval(0., 199.))
        self.assertIsNone(raster_exterior_plan(old, rows[:1], 20.))
        self.assertIsNone(raster_exterior_plan(old, rows[::-1], 20.))
        for window in (replace(first, guard=guard),
                       replace(first, requested_source_footprint=rectangle(-2., -.5, 142., 200.)),
                       replace(first, sampling_authority_box=Box(0, 0, 180, 200))):
            self.assertIsNone(raster_exterior_plan(replace(old, windows=(window, second)), rows, 20.))
        rows[-1].raster_axis_long_start_px = None
        with self.assertRaises(ValueError):
            compose_raster_material(old, rows, read_raster_exterior(scanner(), reserve), 20.)
