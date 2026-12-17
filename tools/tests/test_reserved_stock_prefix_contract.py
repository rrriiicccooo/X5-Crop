"""A long film leader may reserve an extra count but never supply a positive exposure."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_literal_stock import literal_stock_partition
from x5crop.detection.photo_geometry.native_material_compartments import (
    NativeMaterialCompartment, NativeMaterialPartition,
)
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.native_reserved_leader import (
    ReservedStockPrefix, _line_extent, confirmed_picture_sequence, prefix_compartments,
)
from x5crop.detection.photo_geometry.native_reserved_role import ReservedRoleConflict, refute_reserved_role


class ReservedStockPrefixTest(unittest.TestCase):
    def setUp(self):
        self.prefix = ReservedStockPrefix(ObservationId('last:start'), (0, 2),
            ((5, 700, FiniteInterval(697, 704)), (15, 702, FiniteInterval(699, 706))),
            '', FiniteInterval(695, 708), (10, 890), 5, 200., ObservationId('scanner:exit'), '00')

    def test_exit_keeps_guard_and_every_original_trace(self):
        with self.assertRaises(ValueError):
            replace(self.prefix, scan_limits=(10, 891))
        with self.assertRaises(ValueError):
            replace(self.prefix, scanner_exit_id=self.prefix.last_start_id)
        with self.assertRaises(ValueError):
            replace(self.prefix, channels=(0,))
        line = NS(vertices=((700., 0.), (701., 0.), (701., .5), (700., .5)), reference_trace_px=10.)
        self.assertIsNotNone(_line_extent(line, self.prefix.contacts, 1, 20))
        contacts = (*self.prefix.contacts, (18, 711, FiniteInterval(709, 712)))
        self.assertIsNone(_line_extent(line, contacts, 1, 20))

    def test_order_proof_is_inapplicable_to_a_shortened_last_step(self):
        prior = FiniteInterval(200., 220.)
        fit = NS(template=NS(count=4, pitch_px=prior), pitch_fit=NS(pitch_interval_px=prior),
                 adjacency_relations=())
        shortened = NS(**{**vars(fit), 'adjacency_relations': (
            NS(relation_ordinal=3, delta_interval_px=FiniteInterval(-1., 5.)),)})
        self.assertTrue(NativeOrdinalRoleEvidence.permits_prefix_order(None, (fit,)))
        self.assertFalse(NativeOrdinalRoleEvidence.permits_prefix_order(None, (fit, shortened)))
        self.assertEqual((None, 0), refute_reserved_role(NS(roles=NS(reserved_prefix=False)), (fit,), {}, 5, 500))

    def test_reservation_does_not_relabel_the_first_picture_or_supply_ordinary_anchors(self):
        span = FiniteInterval(200., 399.)
        original = NativeMaterialCompartment(1, span, ((12, span),), (7, 8, 9))
        coverage = NS(reserved=self.prefix, head_core=(180, 195), intervals=((FiniteInterval(10., 212.), span),))
        source = NativeMaterialPartition((original,), ())
        extra, photo = prefix_compartments(source, coverage).compartments
        self.assertEqual((1, (), FiniteInterval(-.5, 212.)),
                         (extra.ordinal, extra.witness_indices, extra.source_normal_extent_px))
        self.assertEqual((2, original.witness_indices, FiniteInterval(179.5, 399.)),
                         (photo.ordinal, photo.witness_indices, photo.source_normal_extent_px))
        self.assertIsNone(literal_stock_partition(NS(connected_optical=NS(literal_coverage=coverage))))

    def test_scene_count_requires_regions_and_distinct_original_pictures(self):
        rays = tuple(GuardedSceneRay(i, j, ObservationId(f'parent:{i}:{j}'),
            Box(j, i*250, j+1, i*250+20), j, '00', True) for i in (2, 3, 4) for j in range(3))
        def check(rows, allowed=True, pitch=175.):
            template = NS(count=4, frame_width_px=FiniteInterval(pitch, 190.))
            work = NS(reserve=lambda *args, **kwargs: allowed)
            return confirmed_picture_sequence(rows, template, (1200, 20), self.prefix, work)
        self.assertTrue(check(rays))
        self.assertFalse(check(rays, pitch=120.))
        self.assertFalse(check(rays, False))
        self.assertFalse(check(rays[:-1]))
        self.assertFalse(check((*rays[:-1], replace(rays[-1], separate_from_stock=False))))
        self.assertFalse(check(tuple(replace(r, cell=Box(r.trace, 450, r.trace+1, 470)) for r in rays)))

    def test_unresolved_contact_at_the_guard_is_not_a_refutation(self):
        conflict = ReservedRoleConflict(0, ObservationId('front'), (ObservationId('p'),),
            self.prefix.last_start_id, 5, FiniteInterval(21., 31.), None, 15., None, None)
        with self.assertRaises(ValueError):
            replace(conflict, latest_start_px=16.)
        with self.assertRaises(ValueError):
            replace(conflict, observation_id=self.prefix.last_start_id)
