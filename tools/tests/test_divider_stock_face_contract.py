"""The stock read authorizes an existing side only at its measured ordinal."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import EvidenceState, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_divider_ordinal import SourceDividerRead, complete_registered_sequence
from x5crop.detection.photo_geometry.native_divider_stock_face import measure_stock_faces
from x5crop.detection.photo_geometry.native_optical_compartments import OpticalStockCorePlan
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis as Basis, DirectRoleAuthorityFact, DirectRoleBindingAuthority, confirmed_stock_face_authority,
)


class DividerStockFaceTest(unittest.TestCase):
    def setUp(self):
        self.rgb = np.full((128, 36, 3), 2000, dtype=np.uint16)
        self.rgb[32:96] = 100
        traces = (1, 16, 34)
        self.query = SimpleNamespace(query_id="baseline", trace_positions_px=traces)
        self.plan = OpticalStockCorePlan((128, 36), (56, 72), traces, 2, (8, 16, 2))
        self.pair = ObservationId("left"), ObservationId("right")
        self.read = SourceDividerRead((self.pair,), self.plan, self.rgb[56:72].astype("<u2").tobytes().hex(),
                                      None, "", False, None, True)
        self.roles = NativeOrdinalRoleEvidence(1, (1, 2), (), (), (), allow_scene_role_refutation=False)
        self.registered = ((self.pair, object()),)
        self.edges, self.raw = {}, {}
        for identity, sign, cut in zip(self.pair, (-1, 1), (32, 96), strict=True):
            points = tuple(ObservationId(f"point-{sign}-{trace}") for trace in traces)
            for key, trace in zip(points, traces, strict=True):
                self.raw[key] = SimpleNamespace(query_id="anchor", trace_coordinate_px=trace, polarity=sign,
                    physical_position_interval_px=FiniteInterval(cut - 1., cut + 1.))
            self.edges[identity] = SimpleNamespace(
                observation_id=identity, polarity=sign, trace_coordinates_px=traces, transition_ids=points,
                physical_line_region=PhysicalLineRegion(16., ((cut - .5, 0.),)),
                measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE)

    def measure(self, *, replay=None, visits=2_000_000):
        budget = NativeCompartmentBudget("source:test", "lane:test", available_value_visits=visits,
                                         persistent_input_bytes=0, maximum_temporary_bytes=1_000_000)
        return measure_stock_faces(self.rgb if replay is None else None, (self.read,), self.registered, self.edges,
                                   self.raw, self.roles, self.query, budget, replay=replay)

    def test_only_complete_registered_sequence_can_precede_clipped_terminals(self):
        plans = ((self.pair, self.plan),)
        self.assertTrue(complete_registered_sequence(plans, self.registered, 2))
        self.assertFalse(complete_registered_sequence(plans, (), 2))
        self.assertFalse(complete_registered_sequence(plans, self.registered, 3))
        self.assertFalse(complete_registered_sequence(plans * 2, self.registered, 3))
        with self.assertRaises(ValueError):
            replace(self.read, used_optical_rails=True)

    def test_both_polarities_follow_original_order_and_replay_same_rgb(self):
        for direction in (1, -1):
            self.roles = replace(self.roles, direction=direction)
            reads, roles = self.measure()
            self.assertEqual([r.common_cuts for r in reads], [(32,), (96,)])
            self.assertEqual([item[0] for item in roles.paired_stock_faces], [1, 2] if direction > 0 else [2, 1])
            self.assertEqual(self.measure(replay=reads), (reads, roles))
            edited = replace(reads[1], original_rgb_hex="ffff" + reads[1].original_rgb_hex[4:])
            with self.assertRaisesRegex(ValueError, "registered stock"):
                self.measure(replay=(reads[0], edited))

    def test_spike_wrong_domain_or_missing_rays_cannot_extend_a_face(self):
        self.rgb[80, 16, 0] = 2000
        reads, roles = self.measure()
        self.assertEqual([r.common_cuts for r in reads], [(32,), ()])
        self.assertEqual(len(roles.paired_stock_faces), 1)
        self.rgb[80, 16, 0] = 100
        edge = self.edges[self.pair[1]]
        edge.physical_line_region = PhysicalLineRegion(16., ((96.5, 0.),))
        self.assertFalse(self.measure()[0][1].common_cuts)
        edge.trace_coordinates_px = (1, 16)
        self.assertEqual(len(self.measure()[0]), 1)
        self.raw[edge.transition_ids[0]].query_id = "unrelated"
        self.assertFalse(self.measure()[0])

    def test_unpaid_ambiguous_or_extended_wall_cannot_supply_a_role(self):
        self.assertFalse(self.measure(visits=0)[0])
        self.read = replace(self.read, full_stock_barrier=False)
        self.assertFalse(self.measure()[0])
        self.read = replace(self.read, full_stock_barrier=True, original_face_pairs=(self.pair, self.pair[::-1]))
        self.assertFalse(self.measure()[0])
        self.read = replace(self.read, original_face_pairs=(self.pair,))
        self.registered = ()
        self.assertFalse(self.measure()[0])

    def test_role_cannot_borrow_another_partner_count_direction_or_support(self):
        left, right = self.pair
        roles = self.measure()[1]
        fit = SimpleNamespace(template=SimpleNamespace(count=2, direction=1),
                              role_bindings=(None, self.edges[left], self.edges[right], None))
        fact = DirectRoleAuthorityFact(2, 2, BoundaryRole.START, right, ObservationId("band"), 3,
            (Basis.PARTIAL_HEIGHT_SEPARATOR_PAIR,), (), EvidenceState.SUPPORTED,
            trace_coordinates_px=self.edges[right].trace_coordinates_px)
        authority = DirectRoleBindingAuthority(EvidenceState.SUPPORTED, (fact,), (), None)
        result = confirmed_stock_face_authority(authority, fit, roles)
        self.assertTrue(result.facts[0].has_width_independent_coordinate_authority)
        self.assertEqual(result.facts[0].supporting_native_compartment_face_ids, (roles.paired_stock_faces[1][-1],))
        partial = replace(authority, facts=(replace(fact, independent_support_region_count=2),))
        self.assertEqual(confirmed_stock_face_authority(partial, fit, roles), partial)
        for invalid in (replace(roles, direction=-1), replace(roles, compartments=(1, 2, 3)),
                        replace(roles, paired_stock_faces=roles.paired_stock_faces[:1])):
            self.assertEqual(confirmed_stock_face_authority(authority, fit, invalid), authority)
        fit.role_bindings = (None, self.edges[right], self.edges[right], None)
        self.assertEqual(confirmed_stock_face_authority(authority, fit, roles), authority)
