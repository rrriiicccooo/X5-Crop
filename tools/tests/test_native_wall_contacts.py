"""Duplicate scene protection can change only across an independently measured wall."""

import unittest
from dataclasses import replace
from types import SimpleNamespace as Row

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_material_compartments import (
    NativeCompartmentUnassignedWitness as Hit, NativeMaterialCompartment as Part,
    NativeMaterialPartition as Partition,
)
from x5crop.detection.photo_geometry.native_partition_scene_inventory import NativePartitionSceneRead
from x5crop.detection.photo_geometry.native_tapered_scan import (
    TaperedScanProtection, TaperedScanRead, _column_ranges,
)
from x5crop.detection.photo_geometry.native_wall_contacts import (
    WallContactDivision, contact_replay_work, divided_contacts, measure_wall_contacts, output_intervals,
)
from x5crop.detection.photo_geometry.template_strip_output import strip_witnesses_covered


class NativeWallContactsTest(unittest.TestCase):
    def setUp(self):
        spans = (Span(1.5, 128.5), Span(105.5, 260.5), Span(199.5, 350.5), Span(365.5, 498.5))
        scan = TaperedScanProtection('s', 'l', BoundaryAxis.X, (500, 100),
            tuple((x, Span(2.5, 97.5)) for x in spans), (Id('top'), Id('bottom')), Span(70., 90.),
            (Id('first'), Id('last')), 1, Span(105.5, 128.5), 10, 180.,
            _column_ranges(spans, 1, 500, 180.), (None, None, None))
        self.read = TaperedScanRead((), scan)
        parts = tuple(Part(i, x, (), ()) for i, x in enumerate(spans, 1))
        raw = (parts[0], replace(parts[1], source_normal_extent_px=Span(105.5, 224.5)),
               replace(parts[2], source_normal_extent_px=Span(236.5, 350.5)), parts[3])
        self.partition = Partition(parts, (Hit(1, (2,)), Hit(0, (3,))))
        left, right = Box(20, 200, 35, 215), Box(55, 246, 70, 261)
        self.cells = ((right, 1), (left, 0))
        self.scene = NativePartitionSceneRead(Partition(raw, (Hit(7, (2,)), Hit(9, (3,)))), (), (9, 7),
            ((right, Id('r'), (4.,)*3), (left, Id('l'), (3.,)*3)), ((7, 2), (9, 2)))
        self.material = np.zeros((61, 100), dtype=bool)
        self.material[25:37] = True
        self.wall = Row(first=200, material=self.material, original_stock_columns=(5, 95))
        self.kernels = (20, 40, 5)
        self.template = Row(frame_width_px=Span(95., 160.))

    def test_only_remote_cross_extrapolation_into_verified_background_is_bounded(self):
        from x5crop.detection.photo_geometry.model import BoundaryRole
        from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
        from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence
        from x5crop.detection.photo_geometry.template_strip_output import (
            StripMemberProtection, distant_cross_extrapolations,
        )

        def binding(role, band):
            return Row(role=role, evidence=CrossEvidence.DIRECT, role_authorized=True,
                       independent_support_region_count=2, trace_coordinates_px=(395., 405.),
                       trace_position_intervals_px=(band, band), full_interval_px=band)
        top = binding(BoundaryRole.TOP, Span(40., 44.))
        bottom = binding(BoundaryRole.BOTTOM, Span(83., 85.))
        pair = Row(direct_pair=True, direct_bindings=(top, bottom),
                   boundary_use=OutputBoundaryUse.APERTURE_PAIR, conditional_family_ids=(), measurement_scope_id=None)
        context = Row(local_refinements_closed=True, competition=Row(runner_up=pair))
        original = self.read.protection
        lengths = tuple(x for x, _ in original.intervals)
        for axis, step in ((BoundaryAxis.X, 1), (BoundaryAxis.Y, -1)):
            scan = replace(original, width_axis=axis, source_shape=(500, 150),
                           intervals=tuple((x, Span(20., 117.)) for x in lengths))
            polygons = tuple(tuple((x, y)[::step] for x in (s.minimum, s.maximum)
                                   for y in (30., 142. if i in (0, 3) else 100.))
                             for i, s in enumerate(lengths))
            selected = distant_cross_extrapolations(scan, context, polygons)
            self.assertEqual(selected, (1,))
            protection = StripMemberProtection(scan, lengths, polygons, distant_cross_ordinals=selected)
            self.assertEqual(protection.intervals[0][1], Span(20., 127.))
            self.assertEqual(protection.intervals[-1][1], Span(20., 142.))
            self.assertEqual(protection.alternate_mandatory, polygons)
            self.assertEqual(replace(protection, distant_cross_ordinals=()).intervals[0][1].maximum, 142.)
        for key, value in (("trace_coordinates_px", (30., 45.)), ("full_interval_px", Span(27., 44.)),
                           ("role_authorized", False), ("independent_support_region_count", 1)):
            previous = getattr(top, key)
            setattr(top, key, value)
            self.assertFalse(distant_cross_extrapolations(scan, context, polygons))
            setattr(top, key, previous)
        pair.measurement_scope_id = "conditional"
        self.assertFalse(distant_cross_extrapolations(scan, context, polygons))
        with self.assertRaisesRegex(ValueError, "remote alternate"):
            replace(protection, distant_cross_ordinals=(1, 1))

    def measure(self, *, visits=10**7, memory=10**7, partial=1):
        self.work = NativeCompartmentBudget('s', 'l', available_value_visits=visits,
            persistent_input_bytes=0, maximum_temporary_bytes=memory)
        return measure_wall_contacts(self.read, (self.wall, None), self.scene, self.partition,
                                     self.cells, partial, self.kernels, self.template, self.work)

    def test_retain_open_components_entire_gap_and_original_scan_registration(self):
        measured = self.measure()
        scan = measured.protection
        self.assertEqual(scan.contact_divisions, (WallContactDivision(2, 220, 241, 5, Span(224.5, 236.5)),))
        self.assertEqual(replace(scan, contact_divisions=()), self.read.protection)
        spans = output_intervals(scan)
        self.assertEqual(tuple(x for x, _ in spans), (
            Span(1.5, 128.5), Span(105.5, 236.5), Span(224.5, 350.5), Span(365.5, 498.5)))
        self.assertEqual(tuple(y for _, y in spans), tuple(y for _, y in scan.intervals))
        stock = Row(gap=Row(ordinal=1), kernels=self.kernels, scan=measured, face_order=(1,),
                    chains=(), flanks=(), wall_scenes=())
        optical = Row(bounded_scene_read=self.scene, tapered_stock=stock)
        divider = Row(partition=self.partition, roles=Row(original_witnesses=self.cells), connected_optical=optical)
        self.assertTrue(strip_witnesses_covered(scan, divider))
        self.assertEqual(contact_replay_work(scan, divider), self.work.steps[0].value_visit_bound)
        self.assertEqual(contact_replay_work(self.read.protection, divider), 0)
        self.assertEqual(divided_contacts(scan, divider, stock), {2})
        stock.kernels = (20, 40, 6)
        with self.assertRaisesRegex(ValueError, 'scene contacts'):
            divided_contacts(scan, divider, stock)
        stock.kernels = self.kernels
        divider.roles.original_witnesses = self.cells[::-1]
        with self.assertRaisesRegex(ValueError, 'scene contacts'):
            divided_contacts(scan, divider, stock)

    def test_broken_thin_diagonal_or_multiple_passages_keep_both_complete_boxes(self):
        for kind in ('broken', 'thin', 'diagonal', 'two', 'edge'):
            with self.subTest(kind=kind):
                self.material.fill(False)
                self.material[25:37] = True
                if kind == 'broken':
                    self.material[:, 55] = False
                elif kind == 'edge':
                    self.material[:, 0] = False
                elif kind == 'thin':
                    self.material[29:37, 55] = False
                elif kind == 'diagonal':
                    self.material[31:37, :50] = False
                    self.material[25:31, 50:] = False
                else:
                    self.material[31] = False
                self.assertIs(self.measure(), self.read)
                self.assertEqual(len(self.work.steps), 2)

    def test_contact_identity_partial_seam_unknown_side_and_unmeasured_rail(self):
        original = self.scene
        self.assertIs(self.measure(partial=2), self.read)
        for scene in (replace(original, shared_wall_cells=((7, 2), (7, 2))),
                      replace(original, measured_indices=(7, 9)),
                      replace(original, measured_indices=(7, 7)),
                      replace(original, shared_wall_cells=((7, 2),))):
            self.scene = scene
            self.assertIs(self.measure(), self.read)
        self.scene = original
        self.wall.original_stock_columns = (21, 95)
        self.assertIs(self.measure(), self.read)
        self.wall.original_stock_columns = (5, 95)
        self.partition = replace(self.partition, unassigned=(Hit(1, (2, 3)), Hit(0, (3,))))
        self.assertIs(self.measure(), self.read)

    def test_reject_crossing_original_extremes_stale_extent_or_insufficient_frame_width(self):
        self.template.frame_width_px = Span(127., 160.)
        self.assertIs(self.measure(), self.read)
        self.template.frame_width_px = Span(95., 160.)
        parts = self.scene.geometry.compartments
        for high in (214., 226.):
            raw = (parts[0], replace(parts[1], source_normal_extent_px=Span(105.5, high)), *parts[2:])
            self.scene = replace(self.scene, geometry=replace(self.scene.geometry, compartments=raw))
            self.assertIs(self.measure(), self.read)
        self.scene = replace(self.scene, geometry=replace(self.scene.geometry, compartments=parts))
        self.partition = replace(self.partition, compartments=parts)
        self.assertIs(self.measure(), self.read)

    def test_replay_rejects_duplicates_partial_or_forged_overlap(self):
        scan = self.measure().protection
        cut, = scan.contact_divisions
        for cuts in ((cut, cut), (replace(cut, ordinal=1),), (replace(cut, ordinal=3),), [cut], (None,)):
            with self.assertRaises(ValueError):
                replace(scan, contact_divisions=cuts)
        with self.assertRaises(ValueError):
            replace(cut, shared=Span(225., 234.))

    def test_optional_read_never_consumes_unavailable_work(self):
        self.measure()
        first, second = self.work.steps
        for steps, limits in ((0, dict(visits=first.value_visit_bound-1)),
                              (0, dict(memory=first.live_byte_bound-1)),
                              (1, dict(visits=first.value_visit_bound+second.value_visit_bound-1)),
                              (1, dict(memory=second.live_byte_bound-1))):
            self.assertIs(self.measure(**limits), self.read)
            self.assertEqual(len(self.work.steps), steps)
            self.assertFalse(self.work.exhausted)
