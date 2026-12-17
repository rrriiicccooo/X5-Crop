"""Independent interior dimensions and protection for a reserved first slot."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import EvidenceState, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_bracketed_size import (
    BracketedPhotoSize, BracketedPhotoWidth, _above_stock, measure_bracketed_size,
)
from x5crop.detection.photo_geometry.native_film_material import _distance, paired_stock_color_planes
from x5crop.detection.photo_geometry.native_separated_rim import _Rim, _first_shoulder
from x5crop.detection.photo_geometry.template_bracketed_output import BracketedProtection
from x5crop.detection.photo_geometry.template_frame_width import (
    DirectFrameWidthObservation, NativeCompartmentWidthEvidence, SourceFrameWidthAuthority,
    SourceFrameWidthAuthorityPlacementScope as Scope,
)
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse, SourceFrameWidthAuthorityBasis as Basis


class InteriorMeasurementTest(unittest.TestCase):
    def test_mixed_sign_hull_plane_does_not_establish_a_bright_picture(self):
        maximum = np.array([4100., 4400., 4400.])
        planes = np.array([[1., -.8, 0., -700.]])
        dark = np.tile([3974., 287., 1730.], (10, 1))
        self.assertTrue(np.all(_distance(dark, planes) > 1000))
        self.assertFalse(_above_stock(dark, maximum, planes))
        bright = np.tile([15500., 6000., 7000.], (10, 1))
        self.assertTrue(_above_stock(bright, maximum, planes))
        bright[4] = dark[0]
        self.assertFalse(_above_stock(bright, maximum, planes))

    def test_scanner_fringe_cannot_skip_a_second_image_plateau(self):
        hull = np.array(paired_stock_color_planes(np.array([[4000., 4000., 4000.]])))
        plan = _Rim((11, 31, 1), 200, 600, (65535,)*3)
        rgb = np.full((200, 31, 3), 64500, dtype=np.uint16)
        rgb[45:95] = 59000
        rgb[95:120] = 4000
        rgb[120:] = 20000
        def shoulder():
            return _first_shoulder(rgb, 15, (hull,), plan, np.array([63000]*3))
        self.assertIsNotNone(shoulder())
        rgb[45:95] = 27000
        self.assertIsNone(shoulder())

    def test_clipped_terminal_cannot_shrink_the_design_width(self):
        coverage = Row(reserved=Row(), intervals=((Span(100., 195.), Span(10., 100.)),)*6)
        template = Row(count=6, direction=1, frame_width_px=Span(90., 100.))
        self.assertIsNone(measure_bracketed_size(None, None, None, template, (), None, None, None,
                                                 coverage, None, None))


class BracketedOutputTest(unittest.TestCase):
    def setUp(self):
        ids = tuple(Id(f'width:{i}') for i in range(4))
        pairs = tuple(DirectFrameWidthObservation(a, b, a, b, Span(86., 94.))
                      for a, b in (ids[:2], ids[2:]))
        self.width = NativeCompartmentWidthEvidence("scan", "lane", ids, pairs)
        self.intervals = tuple((Span(a, b), Span(10., 90.)) for a, b in
                               ((10, 112), (101, 198), (201, 298), (301, 398), (401, 498)))
        self.plan = BracketedProtection("scan", "lane", BoundaryAxis.X, (510, 110), self.intervals,
            self.width, (3, 5), (Id("upper"), Id("lower")), Span(70., 80.), Id("entry"), Span(5., 12.),
            Id("first"), Id("last"), Id("exit"))

    @staticmethod
    def fit(end=None):
        def start(identity, x):
            return Row(observation_id=Id(identity), use=SequenceBindingUse.PHASE_ANCHOR,
                       canonical_position_px=x, full_position_interval_px=Span(x-1., x+1.))
        return Row(template=Row(count=5, direction=1), adjacency_relations=(),
                   role_bindings=(start("entry", 11.), None, start("first", 105.), None, start("a", 205.),
                                  None, start("b", 305.), None, start("last", 405.), end))

    def test_width_cannot_share_rays_or_supply_its_own_height(self):
        left = BracketedPhotoWidth(3, (0, 1), (2, 3), Span(202., 206.), Span(292., 296.))
        right = BracketedPhotoWidth(5, (4, 5), (6, 7), Span(402., 406.), Span(492., 496.))
        size = BracketedPhotoSize((left, right), self.width, None)
        with self.assertRaises(ValueError):
            replace(size, faces=(left, replace(right, first=(2, 5))))
        with self.assertRaises(ValueError):
            replace(size, rim=Row(attempts=(Row(physical_ordinal=5),)))
        with self.assertRaises(ValueError):
            replace(self.plan, width_ordinals=(2, 5))
        with self.assertRaises(ValueError):
            replace(self.plan, intervals=(*self.intervals[:-1], (Span(401, 498), Span(15, 90))))

    def test_width_uses_both_photos_without_turning_their_ids_into_bound_roles(self):
        anchors = tuple(x.observation_id if x else None for x in self.fit().role_bindings)
        authority = SourceFrameWidthAuthority("width", EvidenceState.SUPPORTED, Scope.RETAINED_UNRESOLVED_PROPOSAL,
            0, anchors, (None,)*10, Basis.MEASURED_PARTITION, (3, 5), (), Span(86., 94.), 90.,
            self.width.separator_material_ids, None, None, partition_width=self.width)
        for kwargs in (dict(width_px=Span(87., 94.)), dict(partition_width=None),
                       dict(placement_scope=Scope.RESOLVED_PLACEMENT), dict(supporting_role_observation_ids=anchors),
                       dict(supporting_frame_ordinals=(4, 5)), dict(observation_ids=authority.observation_ids[:2])):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                replace(authority, **kwargs)

    def test_registered_end_width_requires_first_and_last_independent_photos(self):
        anchors = (None, Id("left"), Id("right"), None, Id("last"), None)
        authority = SourceFrameWidthAuthority("width", EvidenceState.SUPPORTED, Scope.RETAINED_UNRESOLVED_PROPOSAL,
            0, anchors, (None,)*6, Basis.MEASURED_REGISTERED_ENDS, (1, 3), (), Span(86., 94.), 90.,
            self.width.separator_material_ids, None, None, partition_width=self.width)
        for kwargs in (dict(supporting_frame_ordinals=(2, 3)), dict(supporting_frame_ordinals=(1, 2)),
                       dict(basis=Basis.MEASURED_PARTITION), dict(placement_phase_anchor_observation_ids=(None,)*6),
                       dict(width_px=Span(87., 94.)), dict(partition_width=None)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                replace(authority, **kwargs)

    def test_measured_interior_width_requires_two_corresponding_same_side_anchors(self):
        anchors = (None, None, Id("left"), None, Id("right"), None, None, None)
        authority = SourceFrameWidthAuthority("width", EvidenceState.SUPPORTED, Scope.RETAINED_UNRESOLVED_PROPOSAL,
            0, anchors, (None,)*8, Basis.MEASURED_INTERIOR_PAIR, (2, 3), (), Span(86., 94.), 90.,
            self.width.separator_material_ids, None, None, partition_width=self.width)
        for kwargs in (dict(supporting_frame_ordinals=(1, 2)), dict(basis=Basis.MEASURED_PARTITION),
                       dict(placement_phase_anchor_observation_ids=(Id("held"), *anchors[1:])),
                       dict(placement_phase_anchor_observation_ids=(*anchors[:4], Id("left"), *anchors[5:])),
                       dict(placement_phase_anchor_observation_ids=(*anchors[:4], None, Id("right"), None, None))):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                replace(authority, **kwargs)

    def test_independent_transverse_width_requires_both_terminal_anchors(self):
        anchors = (Id("first"), None, None, None, None, None, None, Id("last"))
        authority = SourceFrameWidthAuthority("width", EvidenceState.SUPPORTED, Scope.RETAINED_UNRESOLVED_PROPOSAL,
            0, anchors, (None,)*8, Basis.MEASURED_TRANSVERSE_PAIR, (2, 3), (), Span(86., 94.), 90.,
            self.width.separator_material_ids, None, None, partition_width=self.width)
        for kwargs in (dict(supporting_frame_ordinals=(1, 2)), dict(basis=Basis.MEASURED_INTERIOR_PAIR),
                       dict(placement_phase_anchor_observation_ids=(*anchors[:7], Id("first"))),
                       dict(placement_phase_anchor_observation_ids=(*anchors[:6], Id("last"), None))):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                replace(authority, **kwargs)

    def test_removed_terminal_keeps_all_corners_offsets_and_scanner_entry(self):
        line = Row(observation_id=Id("far"), physical_line_region=PhysicalLineRegion(50., ((494., .05),)),
                   physical_position_offset_px=Span.exact(0.), sequence_connection_constraint=None)
        old = Row(observation_id=Id("far"), canonical_position_px=494., full_position_interval_px=Span(493., 495.),
                  line_evidence=line)
        fits = (self.fit(old), self.fit())
        self.assertEqual(self.plan.member_intervals(fits)[0][0], Span(5., 112.))
        self.assertFalse(self.plan.member_intervals((self.fit(),)))
        line.physical_position_offset_px = Span(0., 3.)
        self.assertFalse(self.plan.member_intervals(fits))
        line.physical_position_offset_px = Span.exact(0.)
        line.physical_line_region = PhysicalLineRegion(50., ((494., .05), (494., -.11)))
        self.assertFalse(self.plan.member_intervals(fits))
        line.physical_line_region = None
        self.assertFalse(self.plan.member_intervals(fits))

    def test_scanner_is_never_the_first_or_last_photographed_anchor(self):
        fit = self.fit()
        self.assertTrue(self.plan.matches_fit(fit, complete=True))
        fit.role_bindings[2].observation_id = Id("entry")
        self.assertFalse(self.plan.matches_fit(fit, complete=True))
        fit = self.fit()
        fit.role_bindings[-2].observation_id = Id("exit")
        self.assertFalse(self.plan.matches_fit(fit, complete=True))
