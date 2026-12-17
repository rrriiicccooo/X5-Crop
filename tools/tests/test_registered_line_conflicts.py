"""A real leading contact and the common tilt of an interior edge are separate tests."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

from x5crop.domain import Box, FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.native_guarded_lattice_scene import (
    GuardedBoundRoleRefutation, registered_joint_witnesses,
)
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_registered_contacts import registered_entry_conflict
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse


def contact(center):
    span = Span(center-2., center+2.)
    return NS(trace_intervals=(span,)*6, region=NS(vertices=((center, 0.),), project=lambda t: span))


class RegisteredLineTest(unittest.TestCase):
    def setUp(self):
        self.peaks = tuple(ObservationId(f"peak:{x}") for x in (200, 500, 800))
        bounds = Span(99, 100)
        traces = (200, 500, 800)
        self.edge = NS(observation_id=ObservationId("interior"), sequence_connection_constraint=None,
            reference_trace_px=500., full_position_interval_px=bounds, position_protection_interval_px=None,
            full_direction_interval_degrees=Span(-.1, .1), trace_coordinates_px=traces, transition_ids=self.peaks,
            physical_line_region=NS(vertices=((99., 0.), (100., .001))),
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE)
        line = NS(observation_id=self.edge.observation_id, reference_trace_px=500., sequence_connection_constraint=None,
                  fit_direction_interval_degrees=Span(-.1, .1), physical_position_offset_px=Span.exact(0.),
                  physical_line_region=self.edge.physical_line_region)
        binding = NS(use=SequenceBindingUse.PHASE_ANCHOR, line_evidence=line, full_position_interval_px=bounds,
                     observation_id=self.edge.observation_id)
        self.fit = NS(role_bindings=(None, None, None, binding, None, None),
            template=NS(direction=1, count=3, frame_width_px=Span(890, 920)),
            pitch_fit=NS(frame_width_px=Span(900, 920)), phase_anchor_observation_ids=(self.edge.observation_id,),
            adjacency_relations=(), model_full_role_intervals_px=(Span(-90, -60), Span(800, 860), bounds, bounds),
            phase_lattice_fit=NS(direction=1, integer_slot_offset=-1, authority=NS(cycle_origin_px=0.),
                                 absolute_phase_interval_px=Span(-90, -60)))
        self.rays = tuple(GuardedSceneRay(2, x, ObservationId(f"scene:{x}"), Box(x-2, 111, x+3, 116), i//2, "ff", True)
                          for i, x in enumerate((10, 90, 430, 600, 900, 990)))
        self.roles = NS(direction=1, compartments=(1, 2, 3), scene_rays_by_ordinal={2: self.rays},
                        positions_by_transition=dict(zip(self.peaks, ((x, bounds) for x in traces), strict=True)))
        self.fronts = NS(evidence=NS(separator_material_ids=tuple(ObservationId(f"face:{i}") for i in range(4)),
                                    pairs=(NS(width_px=Span(895, 910)), NS(width_px=Span(900, 920)))),
                         contacts=tuple(map(contact, (100, 1000, 2100, 3000))))
        self.scanner = NS(plan=NS(observation_id=ObservationId("scanner")), profiles=(NS(outer_rows=range(80)),)*6)
        self.divider = NS(registered_texture=object(), bound_scene_roles=self.roles, source_shape=(3200, 1001),
            registered_strip=NS(fronts=self.fronts, rim=NS(measured_height_px=Span(950, 960))),
            terminal_scenes=(self.scanner,), dividers=(NS(original_face_pairs=()),)*2)

    def joint(self, *others):
        return registered_joint_witnesses(self.divider, 3, (self.fit, *others), self.edge, 8)

    def test_common_sign_retains_every_ray_and_model(self):
        a, b = self.joint()
        claim = GuardedBoundRoleRefutation(3, 1, 8, self.edge.observation_id, self.peaks, 1, a, b)
        with self.assertRaises(ValueError):
            replace(claim, joint_witnesses=a)
        other = NS(**vars(self.fit))
        other.model_full_role_intervals_px = (*self.fit.model_full_role_intervals_px[:3], Span(99., 102.))
        self.assertFalse(self.joint(other))  # Guard touches the cell after the half pixel allowance.
        self.roles.positions_by_transition[self.peaks[0]] = (200, Span(99., 103.))
        self.assertFalse(self.joint())

    def test_one_tilt_sign_can_save_a_member(self):
        self.assertTrue(self.joint())
        # A peak far enough left lets one positive tilt reach all six cells.
        self.roles.positions_by_transition[self.peaks[0]] = (200, Span(99., 102.))
        self.roles.scene_rays_by_ordinal[2] = tuple(replace(r, trace=x, cell=Box(x-2, 113, x+3, 118))
            for r, x in zip(self.rays, (300, 340, 440, 600, 900, 990), strict=True))
        self.assertFalse(self.joint())

    def test_no_reuse_or_missing_qualifications(self):
        self.roles.scene_rays_by_ordinal[2] = self.rays[:-1]
        self.assertFalse(self.joint())
        self.roles.scene_rays_by_ordinal[2] = (*self.rays[:-1],
            replace(self.rays[-1], scene_parent_id=self.rays[0].scene_parent_id))
        self.assertFalse(self.joint())
        self.roles.scene_rays_by_ordinal[2] = self.rays
        self.fit.adjacency_relations = (object(),)
        self.assertFalse(self.joint())
        self.fit.adjacency_relations = ()
        self.fit.role_bindings[3].line_evidence.physical_position_offset_px = Span(0., 1.)
        self.assertFalse(self.joint())
        self.fit.role_bindings[3].line_evidence.physical_position_offset_px = Span.exact(0.)
        self.fronts.evidence = None
        self.assertFalse(self.joint())

    def entry(self, *others, limit=10**6):
        return registered_entry_conflict(self.divider, (self.fit, *others), 8, limit)

    def test_no_inference_from_negative_slot_alone(self):
        claim, spent = self.entry()
        self.assertIsNotNone(claim)
        self.assertEqual(self.entry(limit=spent-1), (None, 0))
        later = NS(**vars(self.fit))
        later.role_bindings = (self.fit.role_bindings[3], *self.fit.role_bindings[1:])
        self.assertIsNone(self.entry(later)[0])
        later.role_bindings = self.fit.role_bindings
        later.model_full_role_intervals_px = (Span(-90, 1), *self.fit.model_full_role_intervals_px[1:])
        self.assertIsNone(self.entry(later)[0])
        later.model_full_role_intervals_px = (Span(-90, -60), Span(800, 990))
        self.assertIsNone(self.entry(later)[0])
        self.scanner.profiles = (*self.scanner.profiles, NS(outer_rows=range(42)))
        self.assertIsNone(self.entry()[0])
