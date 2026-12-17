"""Only immutable native anchors can stop re-fitting a historical member."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

from tools.tests.template_test_support import phase_edge
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.native_material_compartments import NativeMaterialCompartment
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.template_direct_role_authority import DirectRoleAuthorityBasis
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse
from x5crop.detection.photo_geometry.template_phase_output import PhaseMemberOutputWork, _member_work_units
from x5crop.detection.photo_geometry.template_strip_completion import fixed_strip_conflict


class StripFixedAnchorTest(unittest.TestCase):
    def setUp(self):
        angle = FiniteInterval(-1., 1.)
        key = ObservationId("boundary-edge:1")
        peaks = tuple(ObservationId(f"photo-transition:{n}") for n in range(3))
        traces = (1, 9, 20)
        region = PhysicalLineRegion(10., ((18., -.01), (22., .01)))
        edge = replace(phase_edge(str(key), 20.), physical_line_region=region,
            full_position_interval_px=FiniteInterval(18., 22.), transition_ids=peaks, trace_coordinates_px=traces,
            canonical_direction_degrees=0., fit_direction_interval_degrees=angle, full_direction_interval_degrees=angle,
            qualified_anchor_roles=(BoundaryRole.END,))
        self.edge = edge
        self.intrinsic = {key: (DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,)}
        self.line = Row(observation_id=key, reference_trace_px=10., fit_direction_interval_degrees=angle,
            physical_position_offset_px=FiniteInterval.exact(0.), physical_line_region=region,
            fit_position_interval_px=edge.fit_position_interval_px, sequence_connection_constraint=None)
        self.binding = Row(observation_id=key, use=SequenceBindingUse.PHASE_ANCHOR,
            canonical_position_px=20., line_evidence=self.line, fit_position_interval_px=edge.fit_position_interval_px,
            full_position_interval_px=edge.effective_full_position_interval_px)
        self.template = Row(direction=1, count=2, roles=(Row(role=BoundaryRole.START), Row(role=BoundaryRole.END))*2)
        parts = tuple(NativeMaterialCompartment(i, limits, tuple((t, limits) for t in traces), ())
            for i, limits in enumerate((FiniteInterval(0., 30.), FiniteInterval(40., 80.)), 1))
        rows = tuple(zip(peaks, traces, (FiniteInterval(19., 20.),)*3, strict=True))
        self.roles = NativeOrdinalRoleEvidence(1, parts, (), (), rows, allow_scene_role_refutation=False)

    def check(self, *, limit=10000, guard=3, **changed):
        def fit(binding):
            return Row(template=self.template, role_bindings=(None, None, None, binding))
        return fixed_strip_conflict(fit(self.binding), fit(changed.get("projected", self.binding)),
            self.roles, {self.edge.observation_id: self.edge}, self.intrinsic, guard, limit)

    def test_same_physical_contradiction_as_the_complete_member_in_both_directions(self):
        for direction in (1, -1):
            self.template.direction = direction
            self.roles = replace(self.roles, direction=direction)
            facts, paid = self.check()
            original = Row(template=self.template, role_bindings=(None, None, None, self.binding))
            expected, _ = self.roles.role_conflicts((original, original), {self.edge.observation_id:self.edge},
                transition_guard_px=3, work_limit=10000)
            self.assertEqual(facts, expected)
            self.assertEqual(len(facts), int(direction == 1))
            self.assertEqual(self.check(limit=paid), (facts, paid))
            self.assertFalse(self.check(limit=paid-1)[0])
            self.assertEqual(_member_work_units(PhaseMemberOutputWork(fixed_anchor_check_work_units=paid), 4), paid)
        with self.assertRaises(ValueError):
            PhaseMemberOutputWork(fixed_anchor_check_work_units=-1)

    def test_no_early_contradiction_on_guard_contact_missing_measurements_or_unconfirmed_order(self):
        self.assertFalse(self.check(guard=20)[0])
        for override in (dict(raw_position_records=()), dict(allow_scene_role_refutation=True),
                         dict(single_scene_contact=(self.edge.observation_id, True))):
            with patch.object(self, "roles", replace(self.roles, **override)):
                self.assertFalse(self.check()[0])
        self.intrinsic.clear()
        self.assertFalse(self.check()[0])

    def test_a_changed_or_removable_role_stays_in_the_normal_projection(self):
        self.assertFalse(self.check(projected=None)[0])
        changed = Row(**vars(self.binding))
        changed.canonical_position_px += 1.
        self.assertFalse(self.check(projected=changed)[0])
        for obj, field, value in ((self.binding, 'use', SequenceBindingUse.LOCAL_REFINEMENT),
                (self.binding, 'full_position_interval_px', FiniteInterval(18., 40.)),
                (self.line, 'physical_position_offset_px', FiniteInterval.exact(1.)),
                (self.line, 'sequence_connection_constraint', object()), (self.binding, 'line_evidence', None)):
            with patch.object(obj, field, value):
                self.assertFalse(self.check()[0])
        self.edge = replace(self.edge, qualified_anchor_roles=(BoundaryRole.START,))
        self.assertFalse(self.check()[0])
