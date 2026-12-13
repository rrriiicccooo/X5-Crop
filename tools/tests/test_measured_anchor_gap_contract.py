from types import SimpleNamespace as Row
import unittest

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.template_lattice_authority import measured_anchor_gap
from x5crop.detection.photo_geometry.template_model import ordered_template_roles


class MeasuredAnchorGapTests(unittest.TestCase):
    def _example(self, direction=1):
        self.template = Row(roles=ordered_template_roles(4), count=4, direction=direction,
            frame_width_px=FiniteInterval(95, 115), gap_prior_px=FiniteInterval.exact(5))
        self.pitch = FiniteInterval(100, 125)
        self.direct = {}
        for i, role in enumerate(self.template.roles):
            identity = ObservationId(f"edge:{i}")
            position = 500 + direction * (120 * role.slot_index + 100 * (i % 2))
            self.direct[identity] = Row(observation_id=identity, evidence_group_id=identity,
                binding_support_id=identity, line_evidence=Row(reference_trace_px=30.),
                full_interval_px=FiniteInterval(position - .25, position + .25),
                direct=True, intrinsic_coordinate_basis=True, qualified_anchor_roles=(role.role,))
        self.mapping = tuple(enumerate(self.direct))

    def _measure(self):
        return measured_anchor_gap(self.template, self.mapping, self.direct, self.pitch)

    def test_whole_source_width_and_pitch_exclude_the_singleton_in_both_directions(self):
        for direction in (-1, 1):
            self._example(direction)
            measured = self._measure()
            self.assertTrue(measured.contains(20))
            self.assertGreater(measured.minimum, 5)
            self.assertLess(measured.minimum, 20)
            self.assertGreater(measured.maximum, 20)
            self.pitch = FiniteInterval(100, 105)
            self.assertIsNone(self._measure())

    def test_unobserved_photo_or_single_complete_width_cannot_supply_the_gap(self):
        self._example()
        self.mapping = self.mapping[2:]
        self.assertIsNone(self._measure())
        self._example()
        self.mapping = tuple(pair for pair in self.mapping if pair[0] % 2 == 0 or pair[0] == 7)
        self.assertIsNone(self._measure())

    def test_groups_coordinates_and_common_trace_must_be_independent_and_registered(self):
        for attribute in ("evidence_group_id", "binding_support_id", "intrinsic_coordinate_basis", "direct",
                          "line_evidence", "qualified_anchor_roles"):
            self._example()
            first, other, *_ = self.direct.values()
            replacement = dict(line_evidence=Row(reference_trace_px=31.), qualified_anchor_roles=(),
                               direct=False, intrinsic_coordinate_basis=False)
            setattr(other, attribute, replacement.get(attribute, getattr(first, attribute)))
            self.assertIsNone(self._measure(), attribute)

    def test_overlapping_coordinate_envelopes_and_contradictory_centers_stay_unresolved(self):
        self._example()
        for fact in self.direct.values():
            center = fact.full_interval_px.center
            fact.full_interval_px = FiniteInterval(center - 15, center + 15)
        self.assertIsNone(self._measure())
        self._example()
        self.direct[self.mapping[1][1]].full_interval_px = FiniteInterval.exact(690)
        self.assertIsNone(self._measure())
