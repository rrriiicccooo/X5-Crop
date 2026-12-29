"""A change of scanner colour alone cannot identify the film edge."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from tools.tests.test_direct_composition import rectangle
from tools.tests.test_raster_exterior import strip
from x5crop.domain import FiniteInterval as Span
from x5crop.detection.photo_geometry.direct_composition import SourceComposition
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_contact_separator_model import NativeOpticalRailSide
from x5crop.detection.photo_geometry.native_optical_exterior import OpticalExteriorPlan
from x5crop.detection.photo_geometry.native_raster_exterior import RasterExteriorRead, read_raster_exterior
from x5crop.detection.photo_geometry.native_registered_end import read_turn, registered_turn, turn_trims
from x5crop.detection.photo_geometry.native_registered_margin import (
    RegisteredMarginPlan, _additional_trims, _balance, _blocked_cells, _first_unresolved, _literal_cell,
    _signed_depths, _trims, _validate_literal_cells, registered_margin_plan, registered_windows,
)
from x5crop.detection.photo_geometry.native_scoped_optical_coverage import ConnectedOpticalRails
from x5crop.detection.photo_geometry.output_model import fixed_output_coverage
from x5crop.detection.photo_geometry.source_geometry import SourceFixedOutputSize


def scanner(vertical):
    source = np.full((200, 400, 3), 62000, np.uint16)
    source[19:-19] = 1000
    side = NativeOpticalRailSide((19, 21), 17, (61000,)*3, (62000,)*3)
    rail = OpticalExteriorPlan('field', 'lane:0', BoundaryAxis.Y if vertical else BoundaryAxis.X,
        'wall', 200, 400, Span(90., 108.), Span(50., 345.), (), (4, 8, 2), (side, side), 40)
    pair = ConnectedOpticalRails(rail, (np.full(rail.cell_count, 19, '<u4').tobytes().hex(),)*2)
    plan = RegisteredMarginPlan(pair, ((1, 20, 165, 17, 17),), 2, (0,))
    return source, RasterExteriorRead(plan, plan.visits, 0, plan.temporary_bytes)


def photos(vertical):
    base, rows, _ = strip(vertical)
    windows, originals = [], []
    for index, (w, row) in enumerate(zip(base.windows, rows, strict=True), 1):
        def area(start, height):
            x = 40. if index == 1 else 260.
            return rectangle(start, x, height, 106.) if vertical else rectangle(x, start, 106., height)

        row.fixed_size = SourceFixedOutputSize("strip", 100., 160.)
        row.lane_id, row.lane_ordinal = w.lane_id, index
        row.raster_axis_long_start_px = None
        row.native_compartment_protection = None
        row.mandatory_source_footprint = row.requested_source_footprint = area(12.5, 174.)
        row.envelope = Row(canonical_source_footprint=area(20., 160.), feasible_source_footprint=area(19., 162.))
        original = Row(**vars(row))
        original.mandatory_source_footprint = area(18., 164.)
        originals.append(original)
        budget = fixed_output_coverage(row)
        windows.append(replace(w, fixed_size=row.fixed_size, joint_spans_px=(106., 174.),
                               mandatory_source_footprint=area(12.5, 174.), required_source_footprint=area(12.5, 174.),
                               requested_source_footprint=area(12.5, 174.), coverage=budget, member_budgets=(budget,)))
    edge = Row(trace_position_intervals_px=(Span(19., 20.), Span(180., 181.)), observation_id='trace',
               native_continuity_constraint=None, coarse_native_constraint=None)
    fit = Row(boundary_use=rows[0].boundary_use, direct_bindings=(edge,))
    owner = Row(cross_fit=fit, support_connection_for=lambda k: None, support_protection_for=lambda k: None,
                lane_id='lane:0', width_axis=rows[0].width_axis, output_slot_count=2)
    proof = Row(placement=owner, optical_original_outputs=originals, outputs=tuple(rows),
                measured_optical_windows=None, optical_ordinal_protection=None,
                cross_context=Row(competition=Row(runner_up=None)))
    return SourceComposition.from_windows(0., tuple(windows)), rows, proof


class RegisteredMarginTest(unittest.TestCase):
    def test_turn_needs_a_paired_run_a_continuous_bend_and_the_entire_open_end(self):
        current, earlier = Span(12.5, 186.5), Span(15., 174.)
        for high in (True, False):
            for side in (1, 0):
                source, read = scanner(not high)
                rail = read.plan.rails.plan
                source.fill(62000)
                source[19:-29, 32:356] = 1000
                depths = np.full((2, rail.cell_count), 41, '<u4')
                depths[:, 2:22] = np.array([[19], [29]])
                before = earlier
                if not high:
                    depths, source = depths[:, ::-1], source[:, ::-1]
                if not side:
                    depths, source = depths[::-1], source[::-1]
                    before = Span(199.-earlier.maximum, 199.-earlier.minimum)
                slot, a, b = (2, 240, 395) if high else (1, 5, 160)
                def plan(cuts=depths, old=before):
                    return registered_turn(rail, cuts, slot, 2, a, b, current, old, (12, 12), 4)
                turn = plan()
                self.assertEqual((turn.high, turn.side), (high, side))
                self.assertIsNone(plan(old=current))
                for value in (19, 41):
                    changed = depths.copy()
                    changed[side, turn.past-1 if high else turn.first] = value
                    self.assertIsNone(plan(cuts=changed))
                component = np.zeros((41, rail.cell_count), bool)
                component[29] = depths[side] == 29
                def scan(pixels, first=depths[side]):
                    data = read_turn(pixels, rail, turn, depths[side], first, component)
                    self.assertEqual(len(data), 4*turn.words(rail))
                    return np.frombuffer(data, '<u4')
                def trim(words):
                    return turn_trims(rail, turn, depths[side], current, words)
                raw = scan(source)
                self.assertEqual(trim(raw), (0, 4) if side else (4, 0))
                # A single unresolved grouped response still vetoes the whole side.
                first = depths[side].copy()
                first[turn.first+1] = 15
                self.assertEqual(trim(scan(source, first)), (0, 0))
                damaged = raw.copy()
                damaged[7] = 2
                with self.assertRaises(ValueError):
                    trim(damaged)
                for column in (399, 354, 350, 324):
                    image = source.copy()
                    if column == 399:
                        image[99, column if high else -1-column, 0] = 0
                    else:
                        image[:, column if high else -1-column] = 62000
                    self.assertEqual(trim(scan(image)), (0, 0))
                jump = raw.copy()
                jump[11] = 21
                self.assertEqual(trim(jump), (0, 0))

    def test_only_the_confirmed_wider_side_can_spend_an_asymmetric_surplus(self):
        depths = np.array([22, 22, 20, 15], dtype='<u4'), np.array([18, 17, 18, 17], dtype='<u4')
        current = Span(9.5, 189.5)
        self.assertEqual(_balance(current, Span(19.5, 181.5), depths, 200, slice(None)), 2)
        self.assertEqual(_balance(current, Span(17.5, 179.5), depths, 200, slice(None)), 0)
        self.assertEqual(_trims((0, 13), 10, -4), (0, 4))
        self.assertEqual(_trims((17, 0), 9, 13), (9, 0))
        self.assertEqual(_trims((3, 14), 12, 5), (3, 3))
        self.assertEqual(_trims((3, 14), 12, -5), (3, 8))
        self.assertEqual(_additional_trims((8, 24), (22, 24), 44, -3), (20, 23))
        self.assertEqual(_additional_trims((8, 24), (22, 24), 45, -3), (21, 24))
        self.assertEqual(_additional_trims((24, 0), (24, 17), 44, 3), (20, 17))
        self.assertEqual(_additional_trims((0, 24), (17, 24), 20, -3), (8, 11))

    def test_each_earlier_signed_contact_needs_its_own_return_and_a_shared_rail(self):
        pixels = np.full((50, 16, 3), 60000, np.uint16)
        pixels[14:22] = 36000
        pixels[22:34] = 48000
        pixels[34:] = 1000
        grouped = np.zeros(50, bool)
        grouped[[14, 34]] = True
        component = np.zeros(50, bool)
        component[34] = True
        def recheck(first=14):
            return _literal_cell(pixels, grouped, first, 34, (4, 8, 2), component)
        limit, anchor, signed = recheck()
        self.assertEqual((limit, anchor), (34, 34))
        self.assertEqual(signed.tolist(), [32]*16)
        grouped[16] = True
        self.assertIsNone(recheck(16))
        self.assertEqual(recheck()[0], 16)
        grouped[16] = False
        component[34] = False
        self.assertIsNone(recheck())
        component[34] = True
        pixels[34:, 0] = 48000
        self.assertIsNone(recheck())
        pixels[34:, 0] = 1000
        pixels[22:34, 0, 1] = 36000
        self.assertIsNone(recheck())
        # The grouped median never saw this still earlier, unreturned step.
        pixels[12:34, 0] = 34000
        self.assertEqual(recheck()[0], 12)

    def test_recheck_budget_is_per_side_and_replay_requires_whole_registered_cells(self):
        first = np.array([13, 13, 17, 18], dtype='<u4')
        contact = np.full(4, 19)
        needed = np.full(64, 17)
        self.assertEqual(_blocked_cells(needed, first, contact, 16, 2, 2), {0, 1})
        self.assertFalse(_blocked_cells(needed, first, contact, 16, 2, 1))
        _, reserve = scanner(False)
        plan = reserve.plan
        connected = np.full(plan.rails.plan.cell_count, 19)
        data = np.zeros((plan.length, 5), dtype='<u4')
        data[64:80, 1:] = 13, 17, 19, 19
        _validate_literal_cells(plan, data, connected, 0)
        for index, column, value in ((65, 1, 12), (65, 2, 0), (65, 3, 18), (65, 4, 20)):
            edited = data.copy()
            edited[index, column] = value
            with self.assertRaises(ValueError):
                _validate_literal_cells(plan, edited, connected, 0)
        data[67, 3:] = 0
        with self.assertRaises(ValueError):
            _validate_literal_cells(plan, data, connected, 0)

    def test_a_fractional_edge_stays_fixed_while_the_registered_side_is_checked(self):
        for vertical in (False, True):
            source, reserve = scanner(vertical)
            composition, rows, proof = photos(vertical)
            w, other = composition.windows
            area = rectangle(14.75, 40., 171.75, 106.) if vertical else rectangle(40., 14.75, 106., 171.75)
            rows[0].mandatory_source_footprint = rows[0].requested_source_footprint = area
            budget = fixed_output_coverage(rows[0])
            w = replace(w, joint_spans_px=(106., 171.75), mandatory_source_footprint=area,
                        requested_source_footprint=area, required_source_footprint=area,
                        coverage=budget, member_budgets=(budget,))
            original = SourceComposition.from_windows(0., (w, other))
            plan = registered_margin_plan(original, rows, (reserve.plan.rails, proof))
            self.assertEqual(plan.requests[0][0], 1)
            self.assertEqual(plan.balance_px[0], -1)
            read = RasterExteriorRead(plan, plan.visits, 0, plan.temporary_bytes)
            def deliver():
                rgb = source.transpose(1, 0, 2) if vertical else source
                profiles = read_raster_exterior(rgb, read).profiles_hex
                result = registered_windows(original, rows, plan, profiles)
                return {p[int(not vertical)] for p in result.windows[0].required_source_footprint}
            self.assertEqual(deliver(), {14.75, 185.5})
            source[-11, 115, 1] = 0
            self.assertEqual(deliver(), {14.75, 186.5})

    def test_single_column_can_block_one_side_without_losing_the_other(self):
        for vertical in (False, True):
            source, reserve = scanner(vertical)
            windows, rows, _ = photos(vertical)
            source[10, 115, 1] = 0
            read = read_raster_exterior(source.transpose(1, 0, 2) if vertical else source, reserve)
            plan = replace(reserve.plan, balance_px=(-2,))
            result = registered_windows(windows, rows, plan, read.profiles_hex)
            w = result.windows[0]
            self.assertEqual({p[int(not vertical)] for p in w.required_source_footprint}, {12.5, 184.5})
            self.assertEqual(w.expected_dimensions(0., w.fixed_size.raster_target(plan.length)), (106., 172.))
            self.assertEqual(registered_windows(windows, rows, replace(plan, balance_px=(2,)),
                                                read.profiles_hex), windows)
            with self.assertRaises(ValueError):
                replace(w, prior_strip_normal_px=Span(11.5, 186.5)).expected_dimensions(0., (106., 168.))

    def test_reversal_needs_both_windows_all_channels_and_another_signed_step(self):
        raw = np.full((60, 16, 3), 50000, np.uint16)
        hits = np.zeros((60, 1), bool)
        hits[[7, 9, 28], 0] = True
        def first():
            return _first_unresolved(raw, hits, np.array([28]), 16, 3)[0]
        self.assertEqual(first(), 7)
        raw[12:15, :, :2] = 10000
        self.assertEqual(first(), 7)
        raw[12:15, :, 2] = 10000
        self.assertEqual(first(), 28)
        hits[23] = True
        self.assertEqual(first(), 23)

    def test_delayed_literal_contact_has_to_belong_to_the_attached_component(self):
        original = np.full((50, 2, 3), 62000, np.uint16)
        original[:28] = 1000
        attached = np.zeros(50, bool)
        attached[19] = True
        self.assertFalse(_signed_depths(original, 19, (4, 8, 2), attached).any())
        attached[22] = True
        original[-1, 1, 2] = 0
        self.assertEqual(_signed_depths(original, 19, (4, 8, 2), attached).tolist(), [19, 0])

    def test_both_orientations_keep_the_centre_ordinal_and_pre_scan_obligations(self):
        for vertical in (False, True):
            source, reserve = scanner(vertical)
            windows, rows, proof = photos(vertical)
            parent = reserve.plan.rails, proof
            plan = registered_margin_plan(windows, rows, parent)
            self.assertEqual([q[0] for q in plan.requests], [1, 2])
            self.assertIsNone(registered_margin_plan(replace(windows, inferred_cycle_px=100.), rows, parent))
            source[10, 115, :] = 32000
            def deliver():
                pixels = source.transpose(1, 0, 2) if vertical else source
                read = read_raster_exterior(pixels, reserve)
                return registered_windows(windows, rows, reserve.plan, read.profiles_hex)
            result = deliver()
            before, after = windows.windows[0], result.windows[0]
            self.assertTrue(result.supported)
            self.assertEqual(after.joint_spans_px, (106., 170.))
            self.assertEqual(after.prior_strip_normal_px, Span(12.5, 186.5))
            self.assertEqual(after.field_source_footprint, before.mandatory_source_footprint)
            self.assertIs(result.windows[1], windows.windows[1])
            # No independent direction was established for this symmetric pair.
            source[10, 115, 1] = 0
            self.assertEqual(deliver(), windows)
            proof.cross_context.competition.runner_up = Row(direct_bindings=(
                Row(trace_position_intervals_px=(Span(13., 14.),), native_continuity_constraint=None,
                    coarse_native_constraint=None),))
            self.assertIsNone(registered_margin_plan(windows, rows, parent))
            with self.assertRaises(ValueError):
                replace(reserve, available_visits=reserve.plan.visits-1)
            with self.assertRaises(ValueError):
                registered_windows(windows, rows, reserve.plan, '00')
            with self.assertRaises(ValueError):
                registered_windows(windows, rows, reserve.plan, 'ff'*(24*reserve.plan.length))
