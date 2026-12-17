"""The stock read authorizes an existing side only at its measured ordinal."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import EvidenceState, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState, BoundaryRole
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_divider_ordinal import SourceDividerRead, complete_registered_sequence
from x5crop.detection.photo_geometry.native_divider_stock_face import measure_stock_faces
from x5crop.detection.photo_geometry.native_optical_compartments import OpticalStockCorePlan
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.native_strip_registration import unbound_stock_confirmed, unbound_stock_windows
from x5crop.detection.photo_geometry.observation_types import (
    AggregateEdgeResolutionKind as Resolution, BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis,
    SeparatorMaterialPolarity,
)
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

    def prepare_disputed_pair(self):
        self.query.trace_axis_scale_px_per_mm = self.query.boundary_axis_scale_px_per_mm = FiniteInterval.exact(12.)
        traces = self.query.trace_positions_px = (5, 16, 30)
        self.plan = replace(self.plan, original_trace_positions=traces)
        self.read = replace(self.read, plan=self.plan)
        self.query.lane_id = "lane:test"
        self.regional = ObservationId('regional-a'), ObservationId('regional-b')
        for i, name in enumerate(self.pair + self.regional):
            x, sign = (31.5, -1) if i % 2 == 0 else (95.5, 1)
            positions = traces[1:] if i == 1 else traces
            keys = tuple(ObservationId(f'{name}-{t}') for t in positions)
            for key, t in zip(keys, positions, strict=True):
                self.raw[key] = SimpleNamespace(transition_id=key, trace_coordinate_px=t, query_id="anchor",
                    physical_position_interval_px=FiniteInterval(x - 1, x + 1), polarity=sign)
            self.edges[name] = SimpleNamespace(observation_id=name, transition_ids=keys, polarity=sign,
                trace_coordinates_px=positions, sequence_connection_constraint=None, reference_trace_px=16.,
                position_protection_interval_px=None, full_position_interval_px=FiniteInterval(x-1, x+1),
                full_direction_interval_degrees=FiniteInterval.exact(0.),
                physical_line_region=PhysicalLineRegion(16., ((x, 0.),)),
                measurement_basis=(BoundaryEdgeMeasurementBasis.DIRECT_TRACE if i < 2
                                   else BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE))
        self.bands = tuple(SimpleNamespace(left_edge_observation_id=a, right_edge_observation_id=b,
            measurement_basis=basis, material_support_region_count=n, material_polarity=SeparatorMaterialPolarity.DARK,
            evidence_state=BoundaryEvidenceState.SUPPORT, gap_interval_px=FiniteInterval(60., 66.))
            for (a, b), n, basis in ((self.pair, 2, SeparatorBandMeasurementBasis.DIRECT_TRACE),
                                     (self.regional, 3, SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE)))
        self.resolutions = (
            SimpleNamespace(state=EvidenceState.SUPPORTED, kind=Resolution.REDUNDANT_EXISTING_EDGE,
                support_observation_id=self.regional[0], final_edge_observation_id=self.pair[0],
                compatible_existing_edge_ids=(self.pair[0],)),
            SimpleNamespace(state=EvidenceState.SUPPORTED, kind=Resolution.STANDALONE_EDGE,
                support_observation_id=self.regional[1], final_edge_observation_id=self.regional[1],
                compatible_existing_edge_ids=()))

    def disputed_requests(self, *, visits=10**7, plans=()):
        budget = NativeCompartmentBudget("test", "lane:test", available_value_visits=visits,
            persistent_input_bytes=0, maximum_temporary_bytes=10**7)
        return unbound_stock_windows(self.query, self.plan.source_shape, self.edges, self.raw, self.bands,
                                     self.resolutions, plans, 70., budget)

    def measure_wide(self, requests, *, visits=10**7, replay=None):
        budget = NativeCompartmentBudget("test", "lane:test", available_value_visits=visits,
            persistent_input_bytes=0, maximum_temporary_bytes=10**7)
        return measure_stock_faces(self.rgb if replay is None else None, (self.read,), (), self.edges,
            self.raw, self.roles, self.query, budget, unbound=requests, replay=replay)

    def test_read_must_have_unique_anchor_compatible_full_domains_and_own_budget(self):
        self.prepare_disputed_pair()
        request, = self.disputed_requests()
        self.assertEqual((request.pair, request.side, request.regional_id), (self.pair, 1, self.regional[1]))
        self.assertFalse(self.disputed_requests(visits=0))
        self.assertFalse(self.disputed_requests(plans=((self.pair, self.plan),)))
        self.assertFalse(unbound_stock_confirmed((request,), (replace(self.read, full_stock_barrier=False),)))
        self.assertFalse(unbound_stock_confirmed((request,), (replace(self.read, original_face_pairs=()),)))
        self.bands += (self.bands[1],)
        self.assertFalse(self.disputed_requests())
        self.bands = self.bands[:2]
        regional = self.edges[self.regional[1]]
        ray = self.raw[regional.transition_ids[0]]
        ray.query_id = "unrelated"
        self.assertFalse(self.disputed_requests())
        ray.query_id = "anchor"
        regional.physical_line_region = PhysicalLineRegion(16., ((95.5, .01),))
        self.assertFalse(self.disputed_requests())

    def test_wide_read_preserves_direct_holes_and_requires_every_trace_and_same_original_wall(self):
        self.prepare_disputed_pair()
        requests = self.disputed_requests()
        reads, roles = self.measure_wide(requests)
        self.assertEqual(reads[0].common_cuts, (96,))
        self.assertFalse(roles.paired_stock_faces)
        self.assertEqual(len(roles.wide_stock_faces), 1)
        self.assertEqual(len(reads[0].raw_ids), 2)
        self.assertEqual(self.measure_wide(requests, replay=reads), (reads, roles))
        self.assertFalse(self.measure_wide(requests, visits=0)[0])
        self.rgb[96:, :10, 0] = 100
        failed, missing = self.measure_wide(requests)
        self.assertFalse(failed[0].common_cuts)
        self.assertFalse(missing.wide_stock_faces)
        self.rgb[57, 5, 1] += 1
        with self.assertRaisesRegex(ValueError, "own stock wall"):
            self.measure_wide(requests)

    def test_wide_read_does_not_upgrade_the_other_side_or_a_different_support_count(self):
        self.prepare_disputed_pair()
        reads, roles = self.measure_wide(self.disputed_requests())
        left, right = self.pair
        fit = SimpleNamespace(template=SimpleNamespace(count=2, direction=1),
                              role_bindings=(None, self.edges[left], self.edges[right], None))
        fact = DirectRoleAuthorityFact(2, 2, BoundaryRole.START, right, ObservationId("band"), 2,
            (Basis.PARTIAL_HEIGHT_SEPARATOR_PAIR,), (), EvidenceState.SUPPORTED,
            trace_coordinates_px=self.edges[right].trace_coordinates_px)
        authority = DirectRoleBindingAuthority(EvidenceState.SUPPORTED, (fact,), (), None)
        result = confirmed_stock_face_authority(authority, fit, roles)
        self.assertEqual(result.facts[0].supporting_native_compartment_face_ids, (reads[0].face_id,))
        self.assertEqual(result.facts[0].independent_support_region_count, 2)
        wrong = replace(authority, facts=(replace(fact, independent_support_region_count=3),))
        self.assertEqual(confirmed_stock_face_authority(wrong, fit, roles), wrong)
        fit.role_bindings = (None, self.edges[right], self.edges[left], None)
        self.assertEqual(confirmed_stock_face_authority(authority, fit, roles), authority)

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
