"""Signed wall rechecks can limit only unsupported extensions on an inferred face."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, PositionSource
from x5crop.detection.photo_geometry.native_signed_seam import _signed_limit
from x5crop.detection.photo_geometry.template_current_output import guarded_current_window_bounds
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse, SequenceRoleLineEvidence
from x5crop.detection.photo_geometry.template_phase_model import SourceFrameWidthTopologyFact, SourceStockAdjacencySupport


class SignedSeamTest(unittest.TestCase):
    def build(self, low=True, vertical=False, slope=.1):
        axis = BoundaryAxis.Y if vertical else BoundaryAxis.X
        size = WorkspaceExtent(40, 200) if vertical else WorkspaceExtent(200, 40)
        observed, missing = (1, 2) if low else (2, 1)
        identities = ObservationId("left"), ObservationId("right")
        bindings = [None] * 4

        def anchor(index, x, tilt=0.):
            pos = FiniteInterval(x-1, x+1)
            line = SequenceRoleLineEvidence(identities[index//2], 19.5, pos, FiniteInterval.exact(0.),
                PhysicalLineRegion(19.5, ((x-1, tilt), (x+1, tilt))))
            bindings[index] = Record(use=SequenceBindingUse.PHASE_ANCHOR, observation_id=line.observation_id,
                                     line_evidence=line)
            return Record(position_source=PositionSource.OBSERVED_TRANSITION,
                          full_position_interval_px=pos, line_evidence=line)

        self.face = anchor(observed, 90 if low else 110, slope)
        parent = anchor(missing ^ 1, 175 if low else 25)
        offset = FiniteInterval(-80., -70.) if low else FiniteInterval(70., 80.)
        self.inferred = Record(position_source=PositionSource.INFERRED_SEQUENCE,
            full_position_interval_px=FiniteInterval(94., 105.),
            line_evidence=replace(parent.line_evidence, physical_position_offset_px=offset))
        bounds = (None, self.face, self.inferred, parent) if low else (parent, self.inferred, self.face, None)
        frames = tuple(Record(start=start, end=end) for start, end in zip(bounds[::2], bounds[1::2], strict=True))
        width = Record(state=EvidenceState.SUPPORTED, inferred_role_indices=(missing,), width_px=PositiveInterval(70., 80.))
        fit = Record(role_bindings=bindings, frame_width_inference=width)
        self.placement = Record(sequence_fit=fit, frames=frames)
        self.intervals = ((FiniteInterval(20, 95), None), (FiniteInterval(105, 180), None))
        support = SourceStockAdjacencySupport("source", "query", (95, 106), identities, FiniteInterval(-3., 20.), observed)
        self.fact = SourceFrameWidthTopologyFact(1, (missing,), FiniteInterval(0., 20.), 10., EvidenceState.SUPPORTED, support)

        def rect(a, b):
            return tuple(p[::-1] if vertical else p for p in ((a, 4), (b, 4), (b, 36), (a, 36)))

        self.rows = tuple(Record(source_extent=size, width_axis=axis, mandatory_source_footprint=rect(a, b),
            envelope=Record(canonical_source_footprint=rect(a+20, b-20), feasible_source_footprint=rect(a+14, b-14)))
            for a, b in ((10, 120), (80, 190)))

    def limit(self):
        return _signed_limit(self.placement, self.rows, self.intervals, self.fact)

    def test_both_directions_keep_the_tilt_over_the_whole_scan_plus_one_pixel(self):
        for vertical in (False, True):
            self.build(vertical=vertical)
            self.assertEqual(self.limit(), (1, True, 86.))
            self.build(low=False, vertical=vertical)
            self.assertEqual(self.limit(), (0, False, 114.))

    def test_feasible_corner_and_inferred_interval_are_never_lost(self):
        self.build()
        self.rows[1].envelope.feasible_source_footprint = ((83., 4.), (175., 4.), (175., 36.), (96., 36.))
        self.assertEqual(self.limit(), (1, True, 82.))
        self.inferred.full_position_interval_px = FiniteInterval(81., 107.)
        self.assertEqual(self.limit(), (1, True, 80.))

    def test_crossed_wall_unbound_face_wrong_width_and_different_anchor_do_not_qualify(self):
        self.build(slope=1.)
        self.assertIsNone(self.limit())
        self.build()
        self.intervals = ((FiniteInterval(20, 95), None), (FiniteInterval(94, 180), None))
        self.assertIsNone(self.limit())
        self.build()
        self.inferred.line_evidence = replace(self.inferred.line_evidence, physical_position_offset_px=FiniteInterval(-79., -70.))
        self.assertIsNone(self.limit())
        self.build()
        self.placement.sequence_fit.role_bindings[1].use = SequenceBindingUse.LOCAL_REFINEMENT
        self.assertIsNone(self.limit())
        self.build()
        self.fact = replace(self.fact, stock_adjacency_support=None)
        self.assertIsNone(self.limit())

    def test_optional_work_cannot_consume_the_original_qualification_reserve(self):
        self.build()
        self.placement.frames[0].start = Record(line_evidence=None)
        def charge(work, storage, adjacency):
            return guarded_current_window_bounds(self.rows, adjacency, self.placement, work, storage)
        topology = Record(facts=(self.fact,))
        base = charge(10**7, 10**7, None)
        work, storage, admitted = charge(10**7, 10**7, topology)
        self.assertTrue(admitted)
        self.assertEqual(charge(work, storage, topology), (work, storage, True))
        self.assertEqual(charge(work-1, storage, topology), base)
        self.assertEqual(charge(work, storage-1, topology), base)
