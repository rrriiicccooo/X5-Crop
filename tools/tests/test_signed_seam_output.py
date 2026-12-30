"""Signed wall rechecks can limit only unsupported extensions on an inferred face."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryEvidenceState, PositionSource
from x5crop.detection.photo_geometry.native_literal_stock import InteriorStockAnchor, _interior_anchors
from x5crop.detection.photo_geometry.native_signed_seam import _signed_limit, reserved_seam_limits
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis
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

    def test_aggregate_can_preserve_but_never_replace_original_rays(self):
        region = PhysicalLineRegion(10., ((90., 0.), (91., 0.)))
        bounds = FiniteInterval(80., 100.)
        traces = (5, 15)
        part = Record(ordinal=2, witness_indices=(0,), original_trace_bounds=((5, bounds), (15, bounds)))
        parts = (None, part, Record(witness_indices=(), original_trace_bounds=(), ordinal=3), None)
        raw = {t: Record(transition_id=t, query_id='q', trace_coordinate_px=t, polarity=-1,
                         physical_position_interval_px=FiniteInterval(88., 92.)) for t in traces}
        edge = Record(measurement_basis=Basis.DIRECT_WITH_AGGREGATE, evidence_state=BoundaryEvidenceState.SUPPORT,
            observation_id="edge", physical_line_region=region, sequence_connection_constraint=None,
            effective_full_position_interval_px=bounds, trace_coordinates_px=traces, transition_ids=traces, polarity=-1)
        work = Record(remaining_visits=10**6, remaining_bytes=10**6, reserve=lambda *a, **kw: True)

        def anchors():
            return _interior_anchors(parts, (bounds,)*5, (edge,), raw, traces, work)

        self.assertEqual(anchors(), (InteriorStockAnchor(3, "edge", -1, traces, region),))
        edge.measurement_basis = Basis.CROSS_HEIGHT_AGGREGATE
        self.assertFalse(anchors())
        edge.measurement_basis = Basis.DIRECT_TRACE
        raw[5].query_id = 'other'
        self.assertFalse(anchors())
        raw[5].query_id = 'q'
        raw[5].physical_position_interval_px = FiniteInterval(88., 101.)
        self.assertFalse(anchors())
        raw[5].physical_position_interval_px = bounds
        work.remaining_visits = 0
        self.assertFalse(anchors())

    def reserved(self, low):
        self.build(low=low)
        fit = self.placement.sequence_fit
        fit.role_bindings = [None]*4 + fit.role_bindings + [None]*2
        self.placement.frames = (None, None, *self.placement.frames, None)
        missing = 6 if low else 5
        fit.frame_width_inference.inferred_role_indices = (missing,)
        fact = SourceFrameWidthTopologyFact(3, (missing,), FiniteInterval(-2., 20.), 10., EvidenceState.UNAVAILABLE)
        topology = Record(facts=(fact,), source_frame_width_authority_id="width")
        anchors, direct, records = [], [], []
        for i, b in enumerate(fit.role_bindings):
            if b is None:
                continue
            direct.append(Record(role_index=i, state=EvidenceState.SUPPORTED, observation_id=b.observation_id,
                                 trace_coordinates_px=(10,)))
            anchors.append(InteriorStockAnchor(i//2+1, b.observation_id, -1 if i%2 else 1,
                                              (i,), b.line_evidence.physical_line_region))
            records.append((i, 10, None))
        authority = Record(state=EvidenceState.SUPPORTED, facts=tuple(direct))
        phase = Record(direct_role_binding_authority=authority, source_frame_width_topology_assessment=topology)
        member = Record(phase_assessment=phase, adjacency=Record(state=EvidenceState.SUPPORTED),
                        placement=self.placement, source_frame_width_authority=Record(authority_id="width"),
                        output_footprints=(None, None, *self.rows, None),
                        guarded_optical_intervals=(None, None, *self.intervals, None))
        coverage = Record(interior_anchors=tuple(anchors), reserved=Record(scene_rays=()), intervals=(None,)*5,
                          signed_full_edges=("left" if low else "right",), divider_intervals=((1, 2), (95, 106)))
        roles = Record(reserved_prefix=True, raw_position_records=tuple(records),
                       original_witnesses=((Record(top=120, bottom=125), 0), (Record(top=75, bottom=80), 0)))
        parts = (None, None, Record(witness_indices=(1,)), Record(witness_indices=(0,)), None)
        evidence = Record(connected_optical=Record(literal_coverage=coverage), roles=roles,
                          partition=Record(unassigned=(), compartments=parts))
        return evidence, member

    def test_reserved_prefix_has_no_new_authority_and_all_survivors_must_agree(self):
        for low in (True, False):
            e, member = self.reserved(low)
            i, bound = (3, 86.) if low else (2, 114.)
            coverage = e.connected_optical.literal_coverage
            self.assertEqual(reserved_seam_limits(e, [member], 10**6, 10**6), {i: (low, bound)})
            self.assertEqual(member.phase_assessment.source_frame_width_topology_assessment.facts[0].state,
                             EvidenceState.UNAVAILABLE)
            self.assertFalse(reserved_seam_limits(e, [member], 0, 10**6))
            self.assertFalse(reserved_seam_limits(e, [member], 10**6, 0))
            _, other = self.reserved(low)
            other.source_frame_width_authority.authority_id = "different"
            self.assertFalse(reserved_seam_limits(e, [member, other], 10**6, 10**6))
            coverage.reserved.scene_rays = (Record(ordinal=i+1, cell=Record(top=85, bottom=118)),)
            self.assertEqual(reserved_seam_limits(e, [member], 10**6, 10**6),
                             {i: (low, 84.5 if low else 117.5)})
            a, b = coverage.interior_anchors
            coverage.interior_anchors = replace(a, ordinal=2), b
            self.assertFalse(reserved_seam_limits(e, [member], 10**6, 10**6))
            coverage.interior_anchors = a, b
            coverage.signed_full_edges = ()
            self.assertFalse(reserved_seam_limits(e, [member], 10**6, 10**6))
