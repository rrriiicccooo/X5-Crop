"""A search window is not an output obligation, but every reachable picture still is."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

import numpy as np

from x5crop.domain import EvidenceState, FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, PositionSource
from x5crop.detection.photo_geometry.native_compartment_output import OpticalOrdinalOutputProtection
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_scoped_optical_coverage import (
    ScopedOpticalCoverage, _unbound_span,
)
from x5crop.detection.photo_geometry.native_terminal_material_interface import (
    TerminalMaterialInterfaceRay, _stock_limit,
)
from x5crop.detection.photo_geometry.native_terminal_stock_protection import TerminalStockProtection
from x5crop.detection.photo_geometry.output_model import SequenceProjectionConstraintBasis
from x5crop.detection.photo_geometry.template_cross_model import CrossLineProjectionBasis


def budget(visits=10**7):
    return NativeCompartmentBudget("src", "lane", available_value_visits=visits,
                                   maximum_temporary_bytes=10**7, persistent_input_bytes=0)


class JointReachTests(unittest.TestCase):
    def scene(self, axis=BoundaryAxis.X, direction=1):
        authority = NS(constraints=(NS(constraint_id="joint"),))
        parent = NS(fit=NS(role_bindings=(None, None)), reference_trace_px=50., lattice_authority=authority)
        domain = NS(width_axis=axis, frame_ordinal=1, lattice_input=parent)
        start, end = (NS(reference_trace_px=50., position_source=PositionSource.INFERRED_SEQUENCE,
                         line_evidence=None, canonical_position_px=x) for x in (100., 200.)[::direction])
        frame = NS(lane_ordinal=1, start=start, end=end)
        def corners(a, b, c, d):
            return tuple((x, y) if axis == BoundaryAxis.X else (y, x) for x in (a, b) for y in (c, d))
        envelope = NS(lane_ordinal=1, global_lattice_constraint_ids=("joint",),
                      sequence_constraint_basis=SequenceProjectionConstraintBasis.GLOBAL_LATTICE_AUTHORITY,
                      feasible_source_footprint=corners(92, 208, 0, 100),
                      canonical_source_footprint=corners(100, 200, 5, 95))
        output = NS(envelope=envelope, native_compartment_protection=None,
                    mandatory_source_footprint=corners(90, 210, 2, 98))
        return domain, frame, output

    def test_wider_side_stops_at_balance_or_protected_reach(self):
        for axis in (BoundaryAxis.X, BoundaryAxis.Y):
            for direction in (1, -1):
                scene = self.scene(axis, direction)
                self.assertEqual(_unbound_span(*scene, Span(85, 260), Span(0, 100), 3), Span(85, 217))
                self.assertEqual(_unbound_span(*scene, Span(40, 215), Span(0, 100), 3), Span(83, 215))
                self.assertEqual(_unbound_span(*scene, Span(80, 260), Span(0, 100), 3), Span(80, 220))
                scene[1].start.reference_trace_px = 100.
                self.assertEqual(_unbound_span(*scene, Span(85, 260), Span(0, 100), 3), Span(85, 220))

    def test_any_measured_role_or_missing_joint_authority_keeps_original(self):
        scan = Span(85, 260)
        for mutate in (
            lambda d, f, o: setattr(d.lattice_input.fit, "role_bindings", (None, object())),
            lambda d, f, o: setattr(f.start, "line_evidence", object()),
            lambda d, f, o: setattr(o.envelope, "global_lattice_constraint_ids", ()),
            lambda d, f, o: setattr(o, "native_compartment_protection", object()),
            lambda d, f, o: setattr(o.envelope, "lane_ordinal", 2),
        ):
            scene = self.scene()
            mutate(*scene)
            self.assertIs(_unbound_span(*scene, scan, Span(0, 100), 3), scan)
        with self.assertRaises(ValueError):
            ScopedOpticalCoverage(((scan, Span(0, 100)),), ((), ()), (), acquisition_spans=(Span(86, 260),))


class MaterialWallTests(unittest.TestCase):
    def scene(self, increasing=True):
        wall = NS(first=100, support=Span(99.5, 119.5), material=np.ones((20, 101), dtype=bool))
        plan = NS(source_shape=(300, 101), axis_kernels=(6, 12, 2), increasing_side=increasing)
        faces = (Span(50, 60), Span(160, 170))[::1 if increasing else -1]
        rays = tuple(TerminalMaterialInterfaceRay(t, ObservationId(f"ray-{t}"), Span(60, 160), *faces)
                     for t in (10, 50, 90))
        return wall, rays, plan

    def test_keep_wall_and_transition_in_either_direction(self):
        for increasing, limit in ((True, 133.5), (False, 85.5)):
            wall, rays, plan = self.scene(increasing)
            self.assertEqual(_stock_limit(wall, rays, plan, budget()), limit)
            plan.increasing_side = not increasing
            self.assertIsNone(_stock_limit(wall, rays, plan, budget()))

    def test_distinct_contacts_and_a_thick_path_are_both_required(self):
        wall, rays, plan = self.scene()
        for bad in (replace(rays[1], connected_stock_px=Span(100, 160)),
                    replace(rays[1], photo_face_px=Span(80, 96)),
                    replace(rays[1], marker_face_px=Span(135, 145)),
                    replace(rays[1], trace_px=10)):
            self.assertIsNone(_stock_limit(wall, (rays[0], bad, rays[2]), plan, budget()))
        work = budget(1)
        self.assertIsNone(_stock_limit(wall, rays, plan, work))
        self.assertFalse(work.exhausted)
        self.assertFalse(work.steps)
        wall.material[:, 50] = False
        wall.material[9, 50] = True
        self.assertIsNone(_stock_limit(wall, rays, plan, budget()))

    def test_registered_face_and_physical_projection_required_without_losing_scene(self):
        face = TerminalStockProtection("src", "lane", "query", BoundaryAxis.Y, 1, BoundaryRole.END,
            ObservationId("band"), ObservationId("photo"), ObservationId("outer"), Span(50, 200),
            ObservationId("marker"), interface_stock_limit_px=133.5)
        self.assertEqual(face.required_source_normal_px, Span(50, 200))
        self.assertEqual(face.output_normal_px, Span(50, 133.5))
        for change in (dict(stock_interface_edge_id=None), dict(terminal_exterior_px=140.),
                       dict(interface_stock_limit_px=200.)):
            with self.assertRaises(ValueError):
                replace(face, **change)
        proof = OpticalOrdinalOutputProtection("src", "lane", "query", BoundaryAxis.Y, (300, 101), 1,
                                               (Span(0, 30), Span(40, 200)), Span(5, 139))
        fit = NS(template=NS(direction=1), role_bindings=(None, NS(observation_id=face.inner_edge_id)))
        cross = NS(line_projection_basis=CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION,
                   longitudinal_projection_authority=NS(state=EvidenceState.SUPPORTED))
        placement = NS(sequence_fit=fit, cross_fit=cross, terminal_stock_protections=(face,))
        self.assertEqual(proof.for_placement(placement).long_intervals[-1], Span(40, 139))
        self.assertEqual(proof.long_intervals[-1], Span(40, 200))
        cross.longitudinal_projection_authority = None
        self.assertIs(proof.for_placement(placement), proof)
        cross.longitudinal_projection_authority = NS(state=EvidenceState.SUPPORTED)
        fit.role_bindings[-1].observation_id = face.stock_interface_edge_id
        self.assertIs(proof.for_placement(placement), proof)
