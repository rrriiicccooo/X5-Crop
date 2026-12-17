"""Conditional Frame geometry must match a fresh projection and every physical input."""

from dataclasses import replace
import unittest

from tools.tests.test_photo_frame_output_replay_contract import _fixture, _produce
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.template_member_numeric_work import (
    MemberNumericWork, MemberNumericWorkBoundExceeded,
)
from x5crop.detection.photo_geometry.template_output import _output_footprint_from_template_placement
from x5crop.detection.photo_geometry.template_phase_native_output import NativePhaseOutputWork
from x5crop.detection.photo_geometry.template_retained_frame_geometry import (
    matching_frame_leaves, rebind_frame_leaf, retained_frame_parent,
)
from x5crop.run_local_identity import source_identity_scope


class RetainedFrameGeometryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        case = _fixture()
        cls.lane = case.prepared.lane
        cls.batch, cls.attempt = _produce(case)
        cls.common = cls.attempt.common_output
        cls.indices = cls.common.frame_member_indices
        cls.placements = tuple(replace(p, placement_id=f"member:current:{i}")
                               for i, p in enumerate(cls.common.placements))
        cls.width_ids = (None, None)

    def _match(self, work, placements=None, indices=None):
        return matching_frame_leaves(self.common, self.placements if placements is None else placements,
            self.indices if indices is None else indices, self.width_ids, self.lane, "horizontal", work)

    def test_native_footprints_match_new_projection_and_materialization(self):
        work = MemberNumericWork(6_000_000)
        originals = self._match(work)
        self.assertEqual(len(originals), len(self.placements))
        with source_identity_scope(reserved_ids=tuple(m.geometry_id for m in originals)):
            for original, current in zip(originals, self.placements, strict=True):
                projection = project_format_placement(current)
                rebound = rebind_frame_leaf(original, current, projection, work)
                fresh = _output_footprint_from_template_placement(current, projection,
                    lane=self.lane, layout="horizontal", lane_ordinal=original.lane_ordinal)
                self.assertEqual(rebound, fresh)
                self.assertNotEqual(rebound.geometry_id, original.geometry_id)
                self.assertEqual(rebound.envelope.placement_id, current.placement_id)
        self.assertGreater(work.comparison_units, 0)
        self.assertGreater(work.materialization_units, 0)

    def test_any_changed_slot_or_authority_denies_the_full_batch(self):
        work = MemberNumericWork(6_000_000)
        changed = replace(self.placements[-1], width_authority_px=FiniteInterval(0.0, 499.0))
        self.assertFalse(self._match(work, (*self.placements[:-1], changed)))
        self.assertFalse(self._match(work, self.placements[::-1]))
        self.assertFalse(self._match(work, self.placements[:-1]))
        self.assertFalse(self._match(work, indices=self.indices[::-1]))
        self.assertIsNone(retained_frame_parent(self.attempt, self.batch))  # resolved, not a retained review
        self.assertIsNone(retained_frame_parent(self.attempt, None))
        with self.assertRaises(MemberNumericWorkBoundExceeded):
            self._match(MemberNumericWork(1))
        with self.assertRaises(ValueError):
            NativePhaseOutputWork(rebound_output_count=1)
