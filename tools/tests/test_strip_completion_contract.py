"""Local reassignment requires the complete original neighbours on both sides."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.template_model import SeparatorRelation, SeparatorRelationKind
from x5crop.detection.photo_geometry.template_strip_completion import measured_strip_faces, strip_recovery_plan


class MeasuredStripCompletionTest(unittest.TestCase):
    def setUp(self):
        self.walls = tuple(Record(observation_id=f'wall-{i}', gap_interval_px=FiniteInterval(1., 2.),
            left_edge_observation_id=f'end-{i}', right_edge_observation_id=f'start-{i+1}') for i in range(1, 5))
        strip = Record(band_ids=tuple(b.observation_id for b in self.walls))
        self.source = Record(roles=Record(direction=1), signed_strip_order='complete',
            partition=Record(unassigned=()), connected_optical=Record(paired_strip=strip))

    def plan(self, retired=(6,'end-3'), *, missing=(3,4,5), replacements=None):
        values = [(f'start-{i}',f'end-{i}') for i in range(1,6)]
        keys = [k for pair in values for k in pair]
        for i, key in (replacements or {}).items():
            keys[i] = key
        bindings = tuple(None if i in missing else Record(observation_id=k) for i,k in enumerate(keys))
        fit = Record(template=Record(direction=1, count=5), role_bindings=bindings,
            calibrated_nominal_grid_fit_state=object(), frame_width_inference=None,
            bound_observation_ids=tuple(b.observation_id for b in bindings if b))
        return strip_recovery_plan(fit, self.source, self.walls, set() if retired is None else {retired})

    def test_intact_neighbours_can_supply_one_or_both_faces_of_one_interior(self):
        for missing in ((4,), (5,), (4,5)):
            wanted = tuple((i,k) for i,k in ((4,'start-3'), (5,'end-3')) if i in missing)
            self.assertEqual(self.plan(None, missing=missing), (('wall-2','wall-3'), wanted))
        for missing in ((), (0,), (3,4), (4,5,6), (4,7), (9,)):
            self.assertIsNone(self.plan(None, missing=missing))
        for index in (2,3,4,6,7):
            self.assertIsNone(self.plan(None, missing=(5,), replacements={index:'other'}))
        self.assertIsNone(self.plan(None, missing=(5,), replacements={0:'end-3'}))

    def test_only_the_independently_retired_opposite_between_verified_neighbours(self):
        self.assertEqual(self.plan(), (('wall-2','wall-3'), ((3,'end-2'),(4,'start-3'),(5,'end-3'))))
        self.assertEqual(self.plan((3,'start-3'), missing=(4,5,6)),
                         (('wall-2','wall-3'), ((4,'start-3'),(5,'end-3'),(6,'start-4'))))
        self.assertIsNone(self.plan((6,'other')))
        self.assertIsNone(self.plan(missing=(4,5)))
        for i in (2,6,7):
            self.assertIsNone(self.plan(replacements={i:'other'}))
        self.assertIsNone(self.plan(replacements={1:'end-3'}))
        self.source.signed_strip_order = None
        self.assertIsNone(self.plan())

    def test_unassigned_content_and_unmeasured_gaps_cannot_supply_a_pair(self):
        cell = Record(intersected_ordinals=(1,))
        self.source.partition.unassigned = (cell,)
        self.assertIsNotNone(self.plan())
        for contact in ((), (2,), (3,), (4,5)):
            cell.intersected_ordinals = contact
            self.assertIsNone(self.plan())
        self.source.partition.unassigned = ()
        self.walls[1].gap_interval_px = FiniteInterval(0., 2.)
        self.assertIsNone(self.plan())

    def test_two_measured_relations_must_match_the_slots_and_each_original_edge(self):
        def relation(i):
            return SeparatorRelation(i, SeparatorRelationKind.NARROW, FiniteInterval(-2., -1.), -1.5,
                ObservationId(f'wall-{i}'), ObservationId(f'end-{i}'), ObservationId(f'start-{i+1}'),
                FiniteInterval(1., 2.), 1.5)

        a, b = relation(2), relation(3)
        keys, roles = self.plan()
        self.assertTrue(measured_strip_faces(keys, roles, (a,b)))
        self.assertTrue(measured_strip_faces(keys, roles[1:], (a,b)))
        self.assertTrue(measured_strip_faces(keys, roles[2:], (a,b)))
        self.assertFalse(measured_strip_faces(keys, roles[2:], (b,)))
        self.assertFalse(measured_strip_faces(keys, roles[:1], (a,b)))
        self.assertFalse(measured_strip_faces(keys, roles, (a,)))
        self.assertFalse(measured_strip_faces(keys, roles, (a,replace(b,relation_ordinal=4))))
        self.assertFalse(measured_strip_faces(keys, roles, (a,replace(b,end_edge_observation_id=ObservationId('other')))))
        self.assertFalse(measured_strip_faces(keys, roles[::-1], (a,b)))
