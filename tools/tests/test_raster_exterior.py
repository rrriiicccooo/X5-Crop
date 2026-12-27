"""Original scanner perimeter and the material part of a whole-axis proof."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from tools.tests.test_direct_composition import rectangle
from x5crop.domain import Box, FiniteInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.direct_composition import DirectPhotoWindow, SourceComposition, WindowGuard
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence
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


def bracketed_rails(vertical=False, high=False, direction=1):
    from x5crop.detection.photo_geometry.native_contact_separator_model import NativeContactExteriorAnchor

    base, pixels, _ = two_rails(vertical, high, direction)
    axis = int(vertical)
    template = base.composition.windows[0]
    prior = base.output_footprints[0]

    def move(polygon, start):
        return tuple(tuple(v if j != axis else start+v-polygon[0][axis]
                           for j, v in enumerate(pt)) for pt in polygon)

    windows, rows = [], []
    for i, start in enumerate((0., 98., 202., 299.)[::direction], 1):
        requested = move(template.required_source_footprint, start)
        mandatory = move(template.mandatory_source_footprint, start)
        row = SimpleNamespace(**{**vars(prior), 'geometry_id': f'slot:{i}',
            'mandatory_source_footprint': mandatory, 'requested_source_footprint': requested})
        row.members = (SimpleNamespace(**vars(row)),)
        budget = fixed_output_coverage(row)
        guard = WindowGuard(FiniteInterval(start+5., start+95.))
        windows.append(replace(template, geometry_id=row.geometry_id, lane_ordinal=i, guard=guard,
            mandatory_source_footprint=mandatory, requested_source_footprint=requested,
            required_source_footprint=requested, coverage=budget, member_budgets=(budget,)))
        rows.append(row)
    layout = SourceComposition.from_windows(0., tuple(windows))
    anchors = tuple(NativeContactExteriorAnchor(x, (65500, 65511, 65535), (15, 14) if high else (14, 15))
                    for x in (94, 200, 306))
    parts = tuple(SimpleNamespace(source_normal_extent_px=FiniteInterval(a, b))
                  for a, b in ((2, 90), (102, 195), (205, 297), (310, 396)))
    evidence = SimpleNamespace(width_axis=template.width_axis, direction=direction, lane_id='lane:0',
        source_shape=(400, 200), partition=SimpleNamespace(compartments=parts, unassigned=()),
        connected_optical=SimpleNamespace(exact_exterior_anchors=anchors))
    ranges = (base.native_witness_ranges[1], *base.native_witness_ranges, base.native_witness_ranges[1])
    selection = SimpleNamespace(composition=layout, delivery_composition=layout, compartments=evidence,
        output_footprints=tuple(rows), native_witness_ranges=(), anchored_witness_ranges=ranges[::direction])
    plan = raster_exterior_plan(layout, rows, 20., phase=selection)
    return selection, pixels, RasterExteriorRead(plan, plan.visits, 0, plan.temporary_bytes)


class AnchoredMarginTest(unittest.TestCase):
    @staticmethod
    def deliver(phase, read):
        return compose_raster_material(phase.composition, phase.output_footprints, read, 20., phase=phase)

    def test_per_slot_with_witness_veto_in_both_directions_and_axes(self):
        for vertical in (False, True):
            for high in (False, True):
                for direction in (1, -1):
                    phase, pixels, reserve = bracketed_rails(vertical, high, direction)
                    plan = self.deliver(phase, read_raster_exterior(pixels, reserve))
                    self.assertTrue(plan.supported)
                    source = phase.composition.windows[::direction]
                    for i, (w, trim) in enumerate(zip(plan.windows[::direction], (0, 6, 9, 0), strict=True)):
                        self.assertEqual(w.joint_spans_px, (100., 180.-trim))
                        self.assertEqual(w.mandatory_source_footprint, source[i].mandatory_source_footprint)
                        self.assertEqual(w.guard, source[i].guard)
                        if trim:
                            self.assertEqual(w.raster_source_footprint, w.mandatory_source_footprint)
                            j = int(not vertical)
                            edge = min if high else max
                            self.assertEqual(edge(p[j] for p in w.required_source_footprint),
                                             edge(p[j] for p in source[i].required_source_footprint))
                        else:
                            self.assertEqual(w, source[i])

    def test_disconnected_exterior_opposite_hole_or_failed_contact_blocks_only_its_slot(self):
        for change in ('outside', 'inside', 'anchor', 'unsigned', 'jump', 'corner'):
            phase, pixels, reserve = bracketed_rails()
            if change == 'outside':
                pixels[2, 130, 1] -= 1
            elif change == 'inside':
                pixels[179, 130] = pixels[0, 0]
            elif change == 'anchor':
                pixels[13, 94] = 500
            elif change == 'unsigned':
                pixels[15:21, 130] = pixels[0, 0]
            elif change == 'jump':
                pixels[7:14, 130] = 500
            else:
                pixels[2, reserve.plan.probes[0].first, 1] -= 1
            result = self.deliver(phase, read_raster_exterior(pixels, reserve))
            self.assertEqual(result.windows[1], phase.composition.windows[1], change)
            self.assertEqual(result.windows[2].joint_spans_px, (100., 171.), change)

    def test_first_change_and_opposite_contact_each_bound_the_cut(self):
        for change, trim in (('first', 4), ('far', 7)):
            phase, pixels, reserve = bracketed_rails()
            if change == 'first':
                pixels[8:14, 239] = 500
                pixels[12:14, 238:241] = 500
            else:
                pixels[181:185, 239] = pixels[0, 0]
            result = self.deliver(phase, read_raster_exterior(pixels, reserve))
            self.assertEqual(result.windows[2].joint_spans_px, (100., 180.-trim), change)

    def test_cannot_reuse_other_anchors_or_ignore_unassigned_pixels_or_budget(self):
        phase, pixels, reserve = bracketed_rails()
        read = read_raster_exterior(pixels, reserve)
        with self.assertRaises(ValueError):
            replace(reserve, available_visits=reserve.available_visits-1)
        with self.assertRaises(ValueError):
            replace(reserve, maximum_bytes=reserve.maximum_bytes-1)
        with self.assertRaises(ValueError):
            replace(read, profiles_hex=read.profiles_hex[:-2])
        with self.assertRaises(ValueError):
            read_raster_exterior(pixels, read)
        optics = phase.compartments.connected_optical
        original = optics.exact_exterior_anchors
        optics.exact_exterior_anchors = (replace(original[0], trace_px=93), *original[1:])
        with self.assertRaises(ValueError):
            self.deliver(phase, read)
        optics.exact_exterior_anchors = original[::-1]
        self.assertIsNone(raster_exterior_plan(phase.composition, phase.output_footprints, 20., phase=phase))
        optics.exact_exterior_anchors = original
        phase.compartments.partition.unassigned = (1,)
        self.assertIsNone(raster_exterior_plan(phase.composition, phase.output_footprints, 20., phase=phase))


class ScannerMarginTest(unittest.TestCase):
    def test_separate_the_first_colour_change_from_the_continuous_film_edge(self):
        for change in ("fringe", "disconnected", "partial", "unbounded", "jump"):
            phase, image, reserve = two_rails()
            image[7, 52, 1] -= 1
            if change == "disconnected":
                image[19, 100] = image[0, 0]
            elif change == "partial":
                image[180, 99] = image[0, 0]
            elif change == "unbounded":
                image[9:14, 100] = 500
            elif change == "jump":
                image[10:14, 100] = 500
                image[14:19, 101] = image[0, 0]
            read = read_raster_exterior(image, reserve)
            final = compose_raster_material(phase.composition, phase.output_footprints, read, 20., phase=phase)
            expected = 177. if change == "fringe" else 180.
            self.assertEqual(final.windows[0].joint_spans_px[1], expected, change)
            self.assertEqual(final.windows[1].joint_spans_px[1], 171.)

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


def global_pairs(vertical=False, high=False):
    phase, image, _ = two_rails(vertical, high, -1)
    for row in phase.output_footprints:
        member, = row.members
        member.envelope.canonical_source_footprint = member.envelope.feasible_source_footprint = (
            row.mandatory_source_footprint)
        row.members += (SimpleNamespace(**vars(member)),)

    def placement(extra):
        def contact(role, y):
            return SimpleNamespace(role=role, evidence=CrossEvidence.DIRECT, role_authorized=True,
                trace_coordinates_px=(60, 310), trace_position_intervals_px=(FiniteInterval.exact(y),)*2)
        fit = SimpleNamespace(direct_pair=True, inferred_bindings=(), direct_bindings=(
            contact(BoundaryRole.TOP, 20. if high else 12.5-extra),
            contact(BoundaryRole.BOTTOM, 186.5+extra if high else 179.)))
        return SimpleNamespace(cross_fit=fit)

    common = SimpleNamespace(output_footprints=phase.output_footprints, budget_supported=True,
        composition=phase.composition, photo_frame_cross=None, frame_member_indices=(), enclosing_member_indices=(),
        native_photo_output_size_proof=None, exterior_cross_stage=None, placements=(placement(0), placement(5)))
    return common, image


class CommonScannerMarginTest(unittest.TestCase):
    def test_all_contacts_and_existing_longitudinal_corrections_survive(self):
        for vertical in (False, True):
            for high in (False, True):
                common, image = global_pairs(vertical, high)
                rows = common.output_footprints
                first, other = common.composition.windows
                transport = SimpleNamespace(covers=lambda w, c: c == 0.)
                other = replace(other, measured_transport=transport)
                parent = SourceComposition.from_windows(0., (first, other))
                plan = raster_exterior_plan(parent, rows, 20., common=common)
                self.assertEqual(plan.common_trace_count, 8)
                read = read_raster_exterior(image, RasterExteriorRead(plan, plan.visits, 0, plan.temporary_bytes))
                final = compose_raster_material(parent, rows, read, 20., common=common)
                self.assertIs(final.windows[1], other)
                self.assertEqual(final.windows[0].joint_spans_px, (100., 176.))
                self.assertEqual(len(final.windows[0].member_budgets), 2)
                self.assertEqual(final.windows[0].raster_source_footprint, first.mandatory_source_footprint)
                with self.assertRaises(ValueError):
                    compose_raster_material(parent, rows, read, 20.)
                with self.assertRaises(ValueError):
                    replace(read, rail_runs_hex="")
                common.placements[-1].cross_fit.direct_bindings[0].role_authorized = False
                with self.assertRaises(ValueError):
                    compose_raster_material(parent, rows, read, 20., common=common)

    def test_opposite_contact_outside_the_original_window_withholds_the_trim(self):
        common, image = global_pairs(high=True)
        rows, parent = common.output_footprints, common.composition
        binding = common.placements[-1].cross_fit.direct_bindings[0]
        # The first slot's edge is 16.5. The contact plus its guard reaches 16.
        binding.trace_position_intervals_px = (FiniteInterval.exact(20.), FiniteInterval.exact(17.))
        plan = raster_exterior_plan(parent, rows, 20., common=common)
        reserve = RasterExteriorRead(plan, plan.visits, 0, plan.temporary_bytes)
        result = compose_raster_material(parent, rows, read_raster_exterior(image, reserve), 20., common=common)
        self.assertEqual(result.windows[0], parent.windows[0])
        self.assertEqual(result.windows[1].joint_spans_px[1], 176.)

    def test_opposite_background_needs_an_independent_full_contact_in_every_column(self):
        common, image = global_pairs()
        rows, parent = common.output_footprints, common.composition
        plan = raster_exterior_plan(parent, rows, 20., common=common)
        reserve = RasterExteriorRead(plan, plan.visits, 0, plan.temporary_bytes)
        image[182:] = image[0, 0]
        image[180, 310] = image[0, 0]
        result = compose_raster_material(parent, rows, read_raster_exterior(image, reserve), 20., common=common)
        self.assertEqual(result.windows[0], parent.windows[0])
        self.assertEqual(result.windows[1].joint_spans_px[1], 176.)
        self.assertIsNone(raster_exterior_plan(replace(parent, inferred_cycle_px=10.), rows, 20., common=common))
        for key in ("exterior_cross_stage", "native_photo_output_size_proof", "photo_frame_cross",
                    "enclosing_member_indices", "frame_member_indices"):
            altered = SimpleNamespace(**{**vars(common), key: (1,)})
            self.assertIsNone(raster_exterior_plan(parent, rows, 20., common=altered), key)

    def test_stop_at_the_closest_measured_midline(self):
        common, image = global_pairs()
        rows = common.output_footprints
        windows = []
        for w in common.composition.windows:
            moved = tuple((x, y+5) for x, y in w.requested_source_footprint)
            windows.append(replace(w, requested_source_footprint=moved, required_source_footprint=moved))
        parent = common.composition = SourceComposition.from_windows(0., tuple(windows))
        common.placements = common.placements[:1]
        for row in rows:
            row.members = row.members[:1]
        image[11:14, 300:311] = 500
        plan = raster_exterior_plan(parent, rows, 20., common=common)
        reserve = RasterExteriorRead(plan, plan.visits, 0, plan.temporary_bytes)
        result = compose_raster_material(parent, rows, read_raster_exterior(image, reserve), 20., common=common)
        self.assertEqual(result.windows[0], parent.windows[0])
        # The centre offset is -4 in doubled coordinates and the measured
        # midline offset is -1. Only three pixels can come off the low side.
        self.assertEqual(result.windows[1].joint_spans_px[1], 177.)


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
