"""Only a complete registered face can exclude its opposite historical use."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tools.regression.phase_output_validation import validate_guarded_model_scene_sources
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.native_guarded_material_faces import (
    GuardedDividerFaceAttempt, GuardedMaterialFacePlan, GuardedMaterialFaceRead,
)
from x5crop.detection.photo_geometry.native_guarded_opposite_face import refute_guarded_opposite_face
from x5crop.detection.photo_geometry.native_material_face_connection import (
    NativeMaterialFaceConnection, NativeMaterialFaceSample,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis


class GuardedOppositeFaceTest(unittest.TestCase):
    def setUp(self):
        self.traces = (5, 15, 25)
        self.keys = tuple(ObservationId(f"trace:{x}") for x in self.traces)
        self.identity, self.peer = map(ObservationId, ("native", "independent"))
        self.direction = FiniteInterval(-.5, .5)
        self.full = FiniteInterval(49., 51.)
        region = PhysicalLineRegion(15., ((50., 0.),))
        self.edge = NS(observation_id=self.identity, measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
            sequence_connection_constraint=None, native_broad_supports=(), polarity=1,
            transition_ids=self.keys, trace_coordinates_px=self.traces, position_protection_interval_px=None,
            reference_trace_px=15., fit_direction_interval_degrees=self.direction,
            full_direction_interval_degrees=self.direction, physical_line_region=region,
            full_position_interval_px=self.full)
        line = NS(observation_id=self.identity, reference_trace_px=15., physical_line_region=region,
            sequence_connection_constraint=None, fit_direction_interval_degrees=self.direction,
            physical_position_offset_px=FiniteInterval.exact(0.))
        self.binding = NS(observation_id=self.identity, line_evidence=line, full_position_interval_px=self.full)
        self.raw = dict(zip(self.keys, ((t, self.full) for t in self.traces), strict=True))
        self.samples = tuple(NativeMaterialFaceSample(t, (key,), self.full, 10.)
                             for key, t in zip(self.keys, self.traces, strict=True))
        self.scale = 32.
        self.guard = SPEC.local_window_px(self.scale) // 2

    def run_case(self, *, direction=1, dark=False, limit=100000, samples=None, lost=False, other=()):
        bindings = [None] * 4
        bindings[2 if dark else 1] = self.binding
        fit = NS(template=NS(direction=direction, count=2), role_bindings=tuple(bindings[::direction]))
        plan = GuardedMaterialFacePlan(1, dark, self.identity, self.peer)
        face = NativeMaterialFaceConnection(ObservationId("stock:1"), self.identity, self.peer, dark,
            self.edge.physical_line_region, self.samples if samples is None else samples)
        attempt = GuardedDividerFaceAttempt(1, True, (face,))
        read = GuardedMaterialFaceRead((plan,), (None, None), (attempt,))
        left, right = other, (self.identity, self.peer)
        if dark:
            left, right = right, left
        divider = NS(plan=NS(left_ids=left, right_ids=right))
        intervals = ((FiniteInterval(0., 49.), FiniteInterval(70., 90.)) if dark else
                     (FiniteInterval(0., 30.), FiniteInterval(51., 90.)))
        parts = tuple(NS(original_trace_bounds=tuple((t, interval) for t in self.traces)) for interval in intervals)
        self.guarded = NS(direction=direction, partition=NS(compartments=parts), face_read=read,
            ordinal_roles=NS(positions_by_transition=self.raw), divider_reads=(divider,), confirmed_divider_faces={})
        self.fit = fit
        second = NS(template=fit.template, role_bindings=(None,)*4) if lost else fit
        result, cost = refute_guarded_opposite_face(self.guarded, (fit, second), {self.identity: self.edge},
            transition_guard_px=self.guard, work_limit=limit)
        self.assertLessEqual(cost, limit)
        return result, cost

    def test_signed_side_direction_and_work_bound(self):
        for dark in (False, True):
            self.edge.polarity = -1 if dark else 1
            for direction in (1, -1):
                result, cost = self.run_case(direction=direction, dark=dark)
                self.assertEqual(result.role_index, 2 if dark == (direction > 0) else 1)
                self.assertEqual(result.opposite_face_id, self.peer)
                self.assertIsNone(self.run_case(direction=direction, dark=dark, limit=cost - 1)[0])
        self.assertIsNone(self.run_case()[0])

    def test_missing_trace_role_or_continuity_keeps_competitor(self):
        self.assertIsNone(self.run_case(lost=True)[0])
        self.assertIsNone(self.run_case(other=(ObservationId("other"),))[0])
        self.assertIsNone(self.run_case(samples=self.samples[:-1])[0])
        changed = replace(self.samples[-1], source_transition_ids=(self.keys[0],))
        self.assertIsNone(self.run_case(samples=(*self.samples[:-1], changed))[0])
        with patch.object(self.binding.line_evidence, "physical_position_offset_px", FiniteInterval(-1., 0.)):
            self.assertIsNone(self.run_case()[0])
        for key, value in (("position_protection_interval_px", FiniteInterval(30., 50.)),
                           ("sequence_connection_constraint", object()),
                           ("full_direction_interval_degrees", FiniteInterval(-75., 75.))):
            with patch.object(self.edge, key, value):
                self.assertIsNone(self.run_case()[0])
        self.raw[self.keys[1]] = (self.traces[1], FiniteInterval(30. + self.guard, 50.))
        self.assertIsNone(self.run_case()[0])
        del self.raw[self.keys[2]]
        self.assertIsNone(self.run_case()[0])

    def test_replay_requires_the_measured_peer_and_original_domain(self):
        result, cost = self.run_case()
        parent = NS(input_fit=self.fit, projected_fit=self.fit, record_ordinal=0)
        scope = NS(scope_id="a", members=(parent,))
        member = NS(scope_id="a", record_ordinal=0, local_fit=None, phase_assessment=None, cross_context=None,
            compartment_role_conflicts=(result,), work=NS(native_compartment_check_work_units=cost))
        proof = NS(scopes=(scope,), members=(member,))
        args = dict(original_edges=({"observation_id": str(self.identity)},), read_proof=lambda row, model: self.edge,
                    width_scale=self.scale)
        validate_guarded_model_scene_sources(proof, self.guarded, **args)
        for changed in (replace(result, opposite_face_id=ObservationId("different")),
                        replace(result, native_position=FiniteInterval.exact(50.)), replace(result, trace=25)):
            member.compartment_role_conflicts = (changed,)
            with self.assertRaisesRegex(ValueError, "opposite face"):
                validate_guarded_model_scene_sources(proof, self.guarded, **args)
