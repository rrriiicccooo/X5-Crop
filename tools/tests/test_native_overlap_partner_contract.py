"""Unbound negative-gap partners are conditional on one original photo ordinal."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

from tools.tests.template_test_support import phase_edge, phase_sequence_measurement, phase_template, placement_sequence
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_material_compartments import NativeMaterialCompartment
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.native_overlap_partner import measure_overlap_exclusions
from x5crop.detection.photo_geometry.template_adjacency_coverage import assess_adjacency_observation_coverage
from x5crop.detection.photo_geometry.template_adjacency_topology import (
    observe_adjacency_continuity, overlap_partner_excluded, unbound_registered_adjacency_counterevidence,
)
from x5crop.detection.photo_geometry.template_overlap import observe_overlap_edge_pairs
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId


def _edge(index, position):
    edge = phase_edge(f"sequence:{index}", position)
    direction = FiniteInterval(-.1, .1)
    return replace(edge, qualified_anchor_roles=((BoundaryRole.END if index % 2 else BoundaryRole.START),),
                   transition_ids=tuple(ObservationId(f"peak:{index}:{t}") for t in edge.trace_coordinates_px),
                   canonical_direction_degrees=0., fit_direction_interval_degrees=direction,
                   full_direction_interval_degrees=direction,
                   physical_line_region=PhysicalLineRegion(edge.reference_trace_px, ((position, 0.),)))


class NativeOverlapPartnerContractTest(unittest.TestCase):
    def setUp(self):
        self.edges = tuple(_edge(i, x) for i, x in enumerate((100., 200., 195., 295.)))
        measurement = phase_sequence_measurement("overlap-ordinal", FiniteInterval(0., 500.))
        self.pair, = observe_overlap_edge_pairs(
            self.edges, (), (measurement,), direction=1, maximum_overlap_px=12.)
        fit = placement_sequence(phase_template(2), missing=(0, 2, 3))
        intervals = list(fit.model_full_role_intervals_px)
        intervals[1:3] = (FiniteInterval(180., 240.),) * 2
        self.fit = replace(fit, model_full_role_intervals_px=tuple(intervals))
        self.coverage = assess_adjacency_observation_coverage(
            self.fit, (measurement,), directly_observed_ordinals=())
        positions = tuple((identity, trace, edge.full_position_interval_px)
                          for edge in self.edges for identity, trace in zip(
                              edge.transition_ids, edge.trace_coordinates_px, strict=True))
        parts = (NativeMaterialCompartment(1, FiniteInterval(0., 201.), (), ()),
                 NativeMaterialCompartment(2, FiniteInterval(204., 320.), (), ()))
        self.roles = NativeOrdinalRoleEvidence(1, parts, (), (), positions, allow_scene_role_refutation=False)
        self.wall = SimpleNamespace(used_optical_rails=True, exterior_anchor=object())
        self.query = SimpleNamespace(boundary_axis_scale_px_per_mm=SimpleNamespace(maximum=6.))

    def proofs(self, *, roles=None, edges=None, transverse=21, visits=1_000_000, wall=None):
        work = NativeCompartmentBudget("source:test", "lane:test", available_value_visits=visits,
                                       persistent_input_bytes=0, maximum_temporary_bytes=1_000_000)
        roles = roles or self.roles
        walls = (wall or self.wall,) * (len(roles.compartments) - 1)
        return measure_overlap_exclusions((self.pair,), edges or self.edges, walls, roles,
                                          self.query, transverse, work)

    def test_only_the_registered_missing_role_is_excluded(self):
        proof, = self.proofs()
        self.assertEqual(proof.partner_role_index, 2)
        self.assertLess(proof.original_envelope_px.maximum, proof.guarded_photo_px.minimum)
        domain = SimpleNamespace(native_ordinal_roles=replace(self.roles, overlap_partner_exclusions=(proof,)))
        args = self.fit, self.edges, self.coverage, (self.pair,)
        self.assertEqual(unbound_registered_adjacency_counterevidence(*args), ((1, self.pair),))
        self.assertFalse(unbound_registered_adjacency_counterevidence(*args, source_domain=domain))
        observation, = observe_adjacency_continuity(self.fit, self.edges, (), self.coverage,
                                                     (self.pair,), source_domain=domain)
        self.assertEqual(observation.state, EvidenceState.SUPPORTED)
        self.assertIsNone(observation.next_start_observation_id)
        self.assertIsNone(self.fit.role_bindings[2])
        other = replace(self.pair, observation_id=ObservationId("other:pair"))
        self.assertFalse(overlap_partner_excluded(domain, self.fit, 1, other))
        self.assertFalse(overlap_partner_excluded(domain, placement_sequence(phase_template(2)), 1, self.pair))
        with self.assertRaises(ValueError):
            replace(proof, original_envelope_px=proof.guarded_photo_px)

    def test_mirrored_partition_and_other_ordinal_do_not_share_the_exclusion(self):
        reversed_roles = replace(self.roles, direction=-1)
        self.assertNotIn(2, [p.partner_role_index for p in self.proofs(roles=reversed_roles)])
        first = NativeMaterialCompartment(1, FiniteInterval(-100., -1.), (), ())
        three = replace(self.roles, compartments=(first, *(replace(part, ordinal=part.ordinal + 1)
                                                         for part in self.roles.compartments)))
        self.assertEqual([p.partner_role_index for p in self.proofs(roles=three) if p.partner_id ==
                          self.pair.next_start_edge_observation_id], [4])

    def test_every_raw_transition_and_the_full_angle_must_be_protected(self):
        partner = self.edges[2]
        missing = tuple(row for row in self.roles.raw_position_records if row[0] != partner.transition_ids[-1])
        self.assertFalse(self.proofs(roles=replace(self.roles, raw_position_records=missing)))
        protected = tuple((identity, trace, FiniteInterval(193., 208.) if identity == partner.transition_ids[-1]
                           else value) for identity, trace, value in self.roles.raw_position_records)
        self.assertFalse(self.proofs(roles=replace(self.roles, raw_position_records=protected)))
        self.assertFalse(self.proofs(transverse=400))
        aliases = list(self.edges)
        aliases[2] = replace(partner, raw_evidence_group_id=ObservationId("raw:group"))
        self.assertFalse(self.proofs(edges=tuple(aliases)))

    def test_missing_optical_anchor_or_reserve_leaves_original_veto_in_place(self):
        self.assertFalse(self.proofs(visits=1))
        self.assertFalse(self.proofs(wall=SimpleNamespace(used_optical_rails=True, exterior_anchor=None)))
