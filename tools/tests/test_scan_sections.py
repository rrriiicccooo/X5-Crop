"""Counterexamples for local material limits on an independently qualified scan."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest
from unittest.mock import Mock, patch

import numpy as np

from tools.regression.phase_output_validation import validate_common_phase_content
from tools.tests.test_direct_composition import rectangle
from tools.tests.test_raster_exterior import strip
from x5crop.domain import Box, FiniteInterval as Span
from x5crop.detection.photo_geometry.native_profile_scan import ProfileScanProtection, _with_sections
from x5crop.detection.photo_geometry.native_scan_sections import ConnectedRailCells, ScanSection, scan_sections
from x5crop.detection.photo_geometry.source_geometry import SourceFixedOutputSize
from x5crop.detection.photo_geometry.template_bracketed_output import BracketedProtection, InteriorScanProtection
from x5crop.detection.photo_geometry.template_scan_delivery import (
    _Witnesses, _local_window, _peak_limits, _reductions, _rim_axes, _rim_centers, _terminal_span,
    _reserved_limits, _seam_window, field_delivery, measured_material_window,
)


class ScannerSectionTest(unittest.TestCase):
    def test_reserved_first_exposure_keeps_the_shared_contact_and_all_remaining_witnesses(self):
        sections = (None, None, ScanSection(200, 370, 4, Span(18., 180.)),
                    ScanSection(340, 500, 4, Span(17., 182.)), None)
        original = Span(5., 194.)
        limits = tuple(s.material if s else original for s in sections)
        rays = (Row(ordinal=3, cell=Box(12, 210, 34, 270)), Row(ordinal=4, cell=Box(105, 410, 186, 420)))
        coverage = Row(reserved=Row(scene_rays=rays))

        def member(t, start):
            peak = Row(trace_coordinates_px=(t,), trace_position_intervals_px=(Span(start, start+1.),))
            edge = Row(trace_coordinates_px=(249,), trace_position_intervals_px=(Span(20., 24.),),
                       coarse_native_constraint=None, native_continuity_constraint=peak)
            fit = Row(direct_bindings=(edge,))
            return Row(cross_context=Row(competition=Row(best=fit, runner_up=fit)))

        members = (member(352, 15.), member(352, 14.))
        def review(s=sections, visits=10**6, capacity=10**6):
            result = _reserved_limits(s, limits, coverage, members, visits, capacity)
            return None if result is None else result[0]

        self.assertEqual(review(), (original, original, Span(11.5, 180.), Span(14., 185.5), original))
        self.assertIsNone(review(visits=1))
        self.assertIsNone(review(capacity=1))
        self.assertIsNone(review((None, sections[2], *sections[2:])))
        self.assertIsNone(review((*sections[:-1], sections[3])))
        members = (*members, member(190, 9.))
        self.assertEqual(review()[2:4], (Span(9., 180.), Span(9., 185.5)))
        coverage.reserved.scene_rays = (Row(ordinal=1, cell=rays[0].cell),)
        self.assertIsNone(review())

    def test_each_interior_keeps_the_whole_connected_cell_and_every_original_column(self):
        work = Row(remaining_visits=10**8, remaining_bytes=10**8, reserve=lambda *a, **k: True)
        template = Row(frame_width_px=Span(80., 100.))
        spans = tuple(Span(x, x+100.) for x in (10., 155., 300., 485.))
        cuts = np.full((2, 30), 40, dtype=np.uint32)
        rails = ConnectedRailCells(80, 560, 20, tuple(cuts))
        columns = np.full((2, 600), 30, dtype=np.uint32)
        columns[1, 204] = 14
        columns[0, 337] = 0
        self.assertIsNone(rails.minima(79, 100))
        self.assertIsNone(rails.minima(518, 561))
        cuts[0, 6] = 11
        self.assertEqual(rails.minima(139, 180), (11, 40))
        self.assertEqual(rails.minima(140, 180), (40, 40))
        sections = scan_sections(work, template, (600, 200), spans, columns, 2, rails=rails)
        self.assertIsNone(sections[0])
        self.assertIsNone(sections[-1])
        self.assertIsNone(sections[2])
        self.assertEqual(sections[1].material, Span(8.5, 187.5))
        self.assertIsNone(sections[1].scanner_center_sum)
        scan = Row(intervals=tuple((x, Span(5., 190.)) for x in spans))
        witnesses = _Witnesses(scan, sections)
        witnesses.include(2, Box(7, 193, 188, 209))
        self.assertEqual(witnesses.freeze()[2][:2], (Span(5., 190.), Span(6.5, 187.5)))
        self.assertIsNone(_local_window(None, None, (), scan, None, (), None))
        work.remaining_visits = 8192+128*len(spans)*616
        self.assertFalse(scan_sections(work, template, (600, 200), spans, columns, 2, rails=rails))

    def test_short_roll_keeps_even_unbonded_columns_beyond_the_last_wall(self):
        work = Row(remaining_visits=10**8, remaining_bytes=10**8, reserve=lambda *a, **k: True)
        template = Row(frame_width_px=Span(80., 100.))
        intervals = tuple((Span(x, x+100.), Span(6., 190.)) for x in (50., 190., 330.))
        tail = Row(protection=Row(intervals=intervals))
        first = np.full((2, 600), 20, dtype=np.int32)
        runs = first.copy()
        first[0, 432] = 9
        runs[:, 431:] = -1
        def read():
            return _with_sections((), None, tail, work, template, (600, 200),
                                  tuple(zip(first, runs, strict=True)), 2, (0, 0, 50, 50), 60, 431)
        result = read()
        self.assertIs(result.tail, tail)
        self.assertIsNone(result.protection)
        a, b, c = result.sections
        self.assertIsNone(a.scanner_center_sum)
        self.assertIsNotNone(b.scanner_center_sum)
        self.assertIsNone(c.scanner_center_sum)
        self.assertEqual((b.material.minimum, c.material.minimum), (17.5, 6.5))
        work.remaining_visits = 0
        self.assertEqual(read().sections, ())

    def test_bonded_profiles_require_complete_column_pairs_and_retain_each_transition(self):
        work = Row(remaining_visits=10**8, remaining_bytes=10**8, reserve=lambda *a, **k: True)
        template = Row(frame_width_px=Span(80., 100.))
        spans = (Span(50., 150.), Span(250., 350.))
        first = np.full((2, 400), 20, dtype=np.int32)
        first[1] += 15
        runs = first.copy()
        runs[0, 100] += 2
        runs[1, 110] += 3

        def measure(start=0, stop=400):
            return scan_sections(work, template, (400, 200), spans, first, 2, depths=(50, 50),
                                 profile_runs=(start, stop, *runs))[0]

        original = measure()
        self.assertEqual(original.scanner_center_sum, Span(177., 190.))
        self.assertEqual(measure(original.first, original.past), original)
        self.assertIsNone(measure(start=original.first+1).scanner_center_sum)
        self.assertIsNone(measure(stop=original.past-1).scanner_center_sum)
        for bad in (-1, 19, 50):
            runs[0, 100] = bad
            self.assertIsNone(measure().scanner_center_sum)
            self.assertEqual(measure().material, original.material)
        runs[0, 100] = 32
        # One contrary column prevents a one-sided trim.
        self.assertEqual(measure().scanner_center_sum.maximum, 200.)
        self.assertEqual(_reductions(Span(17.5, 181.5), original.material, 150.,
                                    (measure().scanner_center_sum,)), (0, 0))

    def test_join_before_reading_minima_and_cover_half_pixel_ties(self):
        work = Row(remaining_visits=10**8, remaining_bytes=10**8, reserve=lambda *a, **k: True)
        template = Row(frame_width_px=Span(80., 100.))
        spans = tuple(Span(i-.5, i+99.5) for i in (10, 150, 300, 450))
        profiles = np.full((2, 580), 20, dtype=np.int32)
        profiles[0, 148] = 12
        profiles[1, 390] = 30
        reviews = scan_sections(work, template, (580, 200), spans, profiles, 2, joined=(1, 2), depths=(30, 30))
        self.assertEqual(reviews[1], reviews[2])
        self.assertEqual(reviews[1].material, Span(9.5, 181.5))
        self.assertIsNone(reviews[2].scanner_center_sum)
        self.assertEqual(reviews[3].scanner_center_sum, Span(195., 203.))
        section = ScanSection(6, 115, 3, Span(10., 190.))
        self.assertTrue(section.covers(spans[0], 580))
        self.assertFalse(replace(section, first=7).covers(spans[0], 580))
        self.assertFalse(replace(section, past=113).covers(spans[0], 580))
        work.remaining_bytes = 1
        self.assertFalse(scan_sections(work, template, (580, 200), spans, profiles, 2))

    def test_shared_foreign_and_contradictory_peak_obligations(self):
        sections = (ScanSection(0, 40, 1, Span(10., 50.)), ScanSection(30, 70, 1, Span(11., 52.)))
        ledger = _Witnesses(None, sections)
        ledger.include(1, Box(3, 5, 16, 10))
        ledger.include(2, Box(20, 55, 61, 63))
        ranges = ledger.freeze()[2]
        self.assertEqual(ledger.freeze()[4], (4.5, 62.5))
        self.assertEqual(ranges, (Span(2.5, 50.), Span(11., 60.5)))
        self.assertEqual(_peak_limits(sections, ranges, {(35, Span(9., 55.)), (35, Span(4., 56.))}),
                         (Span(2.5, 56.), Span(4., 60.5)))
        self.assertEqual(_peak_limits(sections, ranges, {(80, Span(1., 85.))}), (Span(1., 85.),)*2)

    def test_orthogonal_tip_never_changes_material_and_an_unpaired_contact_can_only_veto(self):
        work = Row(remaining_visits=10**8, remaining_bytes=10**8, reserve=lambda *a, **k: True)
        template = Row(frame_width_px=Span(80., 100.), frame_height_px=Span(120., 170.))
        ink = np.zeros((500, 200), dtype=bool)
        ink[20:480, 30:185] = True
        ink[17:20, 90:181] = True

        def measure(field, *, orthogonal=True, reach=40, joined=()):
            def prefix(p):
                return np.where(p.any(axis=1), p.argmax(axis=1), 40)
            profiles = prefix(field[:, :40]), prefix(field[:, ::-1][:, :40])
            ends = (prefix(field[:40].T), prefix(field[::-1][:40].T)) if orthogonal else ()
            return scan_sections(work, template, field.shape, (Span(17., 108.), Span(392., 483.)),
                                 profiles, 2, depths=(40, 40), ends=ends, reach=reach, joined=joined)

        original = measure(ink, orthogonal=False)[0]
        self.assertIsNone(original.scanner_center_sum)
        first, last = measure(ink)
        self.assertEqual(first.material, original.material)
        self.assertEqual(first.scanner_center_sum, Span(210., 402.))
        self.assertEqual(last.scanner_center_sum, Span(210., 218.))
        self.assertEqual(measure(ink[::-1])[1].scanner_center_sum, first.scanner_center_sum)
        self.assertEqual(measure(ink[:, ::-1])[0].scanner_center_sum, Span(-4., 188.))
        self.assertIsNone(measure(ink, reach=21)[0].scanner_center_sum)
        self.assertIsNone(measure(ink, joined=(0, 1))[0].scanner_center_sum)
        # A single upper contact can veto the interior's positive bias.
        contrary = ink.copy()
        contrary[17:20] = False
        contrary[16, 39] = True
        veto = measure(contrary)[0].scanner_center_sum
        self.assertEqual(veto, Span(-4., 218.))
        self.assertEqual(_reductions(Span(0., 199.), Span(25., 194.), 160., (veto,)), (5, 5))
        # Even an isolated departure outside the side scans counts. At
        # equality the union could contain a complete frame height.
        contrary = ink.copy()
        contrary[16, 65] = True
        self.assertIsNone(measure(contrary)[0].scanner_center_sum)
        # A missing rail inside the measured image is never a tip.
        ink[55, :40] = False
        self.assertIsNone(measure(ink)[0].scanner_center_sum)

    def test_only_unanimous_bias_can_change_the_center(self):
        current = Span(0., 100.)
        protected = Span(18., 96.)
        self.assertEqual(_reductions(current, protected, 80.), (4, 4))
        self.assertEqual(_reductions(current, protected, 80., (Span(111., 115.), Span(99., 107.))), (4, 4))
        self.assertEqual(_reductions(current, protected, 80., (Span(111., 115.),)), (15, 4))
        self.assertEqual(_reductions(current, Span(4., 82.), 96., (Span(85., 89.),)), (0, 4))
        self.assertEqual(_reductions(current, Span(-.5, 82.), 80., (Span(85., 89.),)), (0, 0))

    def test_slope_extremes_and_unpaired_contacts_are_vetoes(self):
        scan = Row(height_ids=('a', 'b'), height=Span(60., 80.), intervals=((Span(0., 100.), None),), guard=1)
        def side(pos):
            return Row(budget_limited=False, contact=None if pos is None else Row(position_px=Span.exact(pos)))
        attempt = Row(physical_ordinal=1, measured_height_px=scan.height, spectra=(), supplemental_rays=(),
                      original_rays=(Row(trace=40, top=side(22), bottom=side(92)),))
        read = Row(observation_ids=scan.height_ids, measured_height_px=scan.height, attempts=(attempt,))
        def member(angle, scale=16.):
            binding = Row(full_direction_interval_degrees=Span.exact(angle))
            source = Row(scale_authority=Row(height_axis_px_per_mm=Span.exact(scale)))
            return Row(cross_context=Row(competition=Row(best=Row(direct_bindings=(binding,))),
                                         output_source_geometry=source))
        section = ScanSection(0, 600, 1, Span(20., 96.), Span(112., 120.))
        def reductions(members):
            axes = _rim_axes(read, scan, members)
            centers = _rim_centers(section, Span(410., 510.), axes, Span(0., 100.))
            return _reductions(Span(0., 100.), section.material, 70., centers)
        self.assertEqual(reductions([member(0)]), (16, 4))
        self.assertEqual(reductions([member(0), member(-2)]), (4, 4))
        self.assertEqual(reductions([member(0), member(0, 32.)]), (4, 4))
        scan.guard = 5
        # A wide wall probe still confirms the direction, but it does
        # not set the precision of the independently measured height.
        self.assertEqual(reductions([member(0)]), (16, 4))
        self.assertEqual(reductions([member(0, 80.)]), (10, 4))
        self.assertEqual(reductions([member(-.25)]), (4, 4))
        scan.guard = 7
        self.assertEqual(reductions([member(0)]), (4, 4))
        scan.guard = 1
        attempt.supplemental_rays = (Row(trace=45, top=side(8), bottom=side(None)),)
        self.assertEqual(reductions([member(0)]), (4, 4))
        attempt.spectra = (Row(conflict=True),)
        self.assertFalse(_rim_axes(read, scan, [member(0)]))

    def test_actual_window_and_all_original_members_in_both_orientations(self):
        for vertical in (False, True):
            plan, rows, _ = strip(vertical)
            row = rows[0]
            def polygon(y, h):
                return rectangle(y, 40., h, 100.) if vertical else rectangle(40., y, 100., h)
            row.mandatory_source_footprint = polygon(1., 198.)
            w = replace(plan.windows[0], joint_spans_px=(100., 198.),
                        fixed_size=SourceFixedOutputSize("strip", 94., 180.),
                        mandatory_source_footprint=polygon(1., 198.),
                        requested_source_footprint=polygon(1., 198.), required_source_footprint=polygon(1., 198.))
            scan = Row(source_shape=(400, 200), intervals=((Span(40., 140.), Span(1., 199.)),),
                       height=Span(176., 180.))
            section = ScanSection(0, 170, 3, Span(10., 190.))
            row.enclosing_veto_indices = ()
            row.envelope = Row(lane_ordinal=1, canonical_source_footprint=polygon(10., 180.))
            row.raster_axis_long_start_px = row.native_compartment_protection = None
            row.members = (row, row)
            def member(y):
                source = Row(**vars(row))
                source.mandatory_source_footprint = polygon(y, 190.-y)
                protection = Row(scan=scan, enclosing_mandatory=(polygon(10., 180.),))
                return Row(output_footprints=(row,), optical_original_outputs=(source,), strip_protection=protection)
            def deliver(other):
                return _local_window(w, row, [member(10.), other], scan, section, (), section.material)
            self.assertIs(deliver(member(1.)), w)
            new = deliver(member(3.))
            self.assertEqual(new.field_source_footprint, polygon(1., 198.))
            self.assertEqual(new.required_source_footprint, polygon(3., 194.))
            self.assertEqual(len(new.member_budgets), 2)
            self.assertTrue(new.supported)
            orphan = member(10.)
            orphan.optical_original_outputs[0].geometry_id = 'another'
            self.assertIs(deliver(orphan), w)
            only = replace(plan, inferred_cycle_px=0.)
            selection = Row(composition=only, proof=Row(members=(), common_member_keys=()), compartments=None)
            self.assertIs(field_delivery(selection, (scan, (section, section), (), 0, ())), only)

            scan = ProfileScanProtection("source", "lane:0", w.width_axis, (400, 200),
                tuple((Span(a, b), Span(1., 199.)) for a, b in ((40, 140), (130, 210), (200, 290), (280, 375))),
                (Span(130, 140), Span(200, 210), Span(280, 290)), ("top", "bottom"), Span(176., 180.), 1)
            section = replace(section, scanner_center_sum=Span(190., 194.))
            def paired(y):
                item = Row(**vars(row))
                item.envelope = Row(lane_ordinal=1, canonical_source_footprint=polygon(y, 180.))
                m = member(y)
                m.optical_original_outputs[0].envelope = item.envelope
                m.output_footprints = (item,)
                return m
            def deliver_pair(a, b):
                row.members = (a.output_footprints[0], b.output_footprints[0])
                return _local_window(w, row, [a, b], scan, section, (), section.material)
            moved = deliver_pair(paired(1.), paired(1.))
            self.assertEqual(moved.required_source_footprint, polygon(1., 192.))
            self.assertEqual(moved.field_source_footprint, polygon(1., 198.))
            self.assertTrue(moved.supported)
            self.assertIs(deliver_pair(paired(1.), paired(10.)), w)
            section = replace(section, scanner_center_sum=None)
            self.assertIs(deliver_pair(paired(1.), paired(1.)), w)

    def test_terminal_replay_keeps_both_scanner_ends_and_the_history_of_all_other_roles(self):
        cells = tuple(Span(i+10., i+90.) for i in range(0, 400, 100))
        limits = tuple((Span(x.minimum-2., x.maximum+2.), Span(1., 198.)) for x in cells)
        scan = InteriorScanProtection("s", "l", strip()[0].windows[0].width_axis, (400, 200), limits,
            Row(source_id="s", lane_id="l", pairs=(1, 2)), (2, 3), ("t", "b"), Span(174., 180.), cells, 2)
        fit = Row(role_bindings=(True,)*8)
        held = Row(registered=((0, "start", Span(3., 15.)), (1, "inner", Span(83., 97.)),
                               (7, "end", Span(380., 397.))),
                   terminal_support=(Span(11., 14.), Span(381., 393.)), held_role=3,
                   edges=(("light", Span(190., 197.)), ("other", Span(189., 191.))))
        original = scan._include_history(list(limits), (fit, None), held, held.registered)
        reduced = scan.terminal_delivery_intervals((fit, None), held)
        self.assertEqual((original[0][0], original[-1][0]), (Span(1., 99.), Span(308., 399.)))
        self.assertEqual((reduced[0][0], reduced[-1][0]), (Span(8., 99.), Span(308., 395.)))
        self.assertEqual(reduced[1:3], original[1:3])
        self.assertEqual(reduced[1][0].maximum, 199.)

    def test_only_the_outer_end_moves_and_a_single_original_member_can_veto(self):
        for vertical in (False, True):
            plan, rows, _ = strip(vertical)
            for i, w in enumerate(plan.windows):
                def polygon(a, b):
                    return rectangle(2., a, 196., b-a) if vertical else rectangle(a, 2., b-a, 196.)
                first = 260. if i else 40.
                initial = polygon(first, first+100.)
                w = replace(w, fixed_size=SourceFixedOutputSize("strip", 91., 180.),
                            joint_spans_px=(100., 196.), mandatory_source_footprint=initial,
                            requested_source_footprint=initial, required_source_footprint=initial)
                row = rows[i]
                row.mandatory_source_footprint = initial
                row.members = (row,)
                long, short = Span(first, first+100.), Span(2., 198.)
                photo = polygon(260., 352.) if i else polygon(48., 140.)
                envelope = Row(canonical_source_footprint=photo, feasible_source_footprint=photo)
                source = Row(envelope=envelope, mandatory_source_footprint=photo)
                member = Row(optical_original_outputs=(source, source))
                limit = 355.2 if i else 44.8
                narrowed = _terminal_span(w, (member,), long, short, limit)
                self.assertEqual(narrowed, Span(260., 356.) if i else Span(44., 140.))
                trial = measured_material_window(w, row, int(vertical), long, narrowed.minimum, narrowed.maximum)
                self.assertTrue(trial.supported)
                self.assertEqual(trial.field_source_footprint, initial)
                self.assertEqual(trial.joint_spans_px, (96., 196.))
                self.assertEqual(trial.required_source_footprint, polygon(narrowed.minimum, narrowed.maximum))
                self.assertEqual(trial.expected_dimensions(0., w.fixed_size.raster_target(400)), trial.joint_spans_px)
                veto = Row(optical_original_outputs=(Row(envelope=envelope, mandatory_source_footprint=initial),)*2)
                self.assertEqual(_terminal_span(w, (member, veto), long, short, limit), long)
                self.assertEqual(_terminal_span(w, (member,), long, short, 359.1 if i else 40.9), long)
                self.assertEqual(_terminal_span(replace(w, guard=w.guard.include(length=long)),
                                                (member,), long, short, limit), long)

    def test_seam_keeps_the_already_proved_rail_and_all_orthogonal_tips(self):
        for vertical in (False, True):
            plan, rows, _ = strip(vertical)
            w, row = plan.windows[0], rows[0]
            def shape(points):
                return tuple((b, a) for a, b in reversed(points)) if vertical else points
            original = shape(((40., 0.), (140., 10.), (140., 190.), (40., 199.)))
            window = shape(((40., 0.), (140., 0.), (140., 199.), (40., 199.)))
            photo = shape(((52., 8.), (138., 8.), (138., 192.), (52., 192.)))
            w = replace(w, fixed_size=SourceFixedOutputSize("strip", 91., 181.), joint_spans_px=(100., 199.),
                        mandatory_source_footprint=original, requested_source_footprint=window,
                        required_source_footprint=window)
            scan = Mock(spec=BracketedProtection)
            row.mandatory_source_footprint = original
            row.members = (row,)
            row.enclosing_veto_indices = ()
            row.raster_axis_long_start_px = row.native_compartment_protection = None
            row.envelope = Row(lane_ordinal=1, canonical_source_footprint=photo, feasible_source_footprint=photo)
            member = Row(output_footprints=(row,), optical_original_outputs=(row,), bracketed_protection=scan)
            cross = measured_material_window(w, row, 1-int(vertical), Span(0., 199.), 2., 196.)
            trial = _seam_window(cross, row, (member,), scan, (True, 44.9))
            self.assertTrue(trial.supported)
            self.assertEqual(trial.field_source_footprint, original)
            self.assertEqual(trial.joint_spans_px, (96., 194.))
            self.assertIn(shape(((44., 2.),))[0], trial.mandatory_source_footprint)
            self.assertIn(shape(((44., 196.),))[0], trial.mandatory_source_footprint)
            self.assertIs(_seam_window(cross, row, (member,), scan, (False, 137.)), cross)
            row.enclosing_veto_indices = (0,)
            self.assertIs(_seam_window(cross, row, (member,), scan, (True, 44.9)), cross)

    def test_replay_veto_sees_exact_final_window(self):
        def plan(edge):
            return Row(windows=(Row(required_source_footprint=rectangle(edge, 20., 80., 100.)),))
        expected = plan(15.)
        selected = Row(composition=plan(10.), delivery_composition=expected, lane_id='L', placement_id='P')
        base = 'x5crop.detection.photo_geometry.'
        with patch(base+'content_topology.build_content_topology_index', return_value='index'), \
                patch(base+'content_veto.content_veto_assessment', return_value=Row(facts=(), vetoed=True)) as veto:
            with self.assertRaisesRegex(ValueError, 'content protection'):
                validate_common_phase_content(selected, {'content_veto_facts': []}, {'selected_placement_id': 'P'},
                    {'content_occupancy': [{'lane_id': 'L'}]}, layout=None, read_proof=lambda row, cls: row)
        veto.assert_called_once_with(selected, (expected.windows[0].required_source_footprint,),
                                     'index', joint_plan=expected)
