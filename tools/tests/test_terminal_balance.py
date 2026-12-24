"""Optional end space cannot supersede a measured edge or an original obligation."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

from tools.tests.test_direct_composition import photo
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.direct_composition import WindowGuard, compose_source
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryEvidenceState
from x5crop.detection.photo_geometry.native_terminal_balance import TerminalPair, balance_terminal_windows
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity,
)


class TerminalBalanceTest(unittest.TestCase):
    def setUp(self):
        self.rows = (photo(1, 160., 100., 50.), photo(2, 301., 100., 50.))
        self.plan = compose_source(self.rows)
        rays = (55, 75, 95)
        samples = []

        def edge(name, x, sign):
            ids = tuple(f"{name}:{t}" for t in rays)
            for trace, identity in zip(rays, ids, strict=True):
                query = NS(source_extent=self.rows[0].source_extent, boundary_axis=BoundaryAxis.X)
                native = NS(query=query, coherent_background_preference_side=-sign)
                samples.append(NS(transition_id=identity, native_background_texture=native,
                    trace_coordinate_px=trace, gradient_z=6., tone_z=5., texture_z=4., polarity=sign,
                    right_tone_mean=20.+sign*10., left_tone_mean=20., local_noise=1.,
                    physical_position_interval_px=FiniteInterval(x-.5, x+.5)))
            return NS(observation_id=name, measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                      evidence_state=BoundaryEvidenceState.SUPPORT, polarity=sign, transition_ids=ids,
                      canonical_direction_degrees=0., reference_trace_px=75., canonical_position_px=x,
                      effective_full_position_interval_px=FiniteInterval(x-.5, x+.5),
                      physical_line_region=PhysicalLineRegion(75., ((x, 0.),)))

        self.pair = TerminalPair("gap", edge("end", 259., -1), edge("start", 302., 1), tuple(samples))
        self.band = NS(observation_id="gap", measurement_basis=SeparatorBandMeasurementBasis.DIRECT_TRACE,
            left_edge_observation_id="end", right_edge_observation_id="start",
            material_polarity=SeparatorMaterialPolarity.DARK, evidence_state=BoundaryEvidenceState.SUPPORT,
            material_support_region_count=3, material_contrast_interval=FiniteInterval(1., 4.),
            gap_interval_px=FiniteInterval(40., 45.), transition_ids=tuple(s.transition_id for s in samples))
        self.relation = NS(relation_ordinal=1, separator_band_observation_id="gap",
            signed_gap_interval_px=self.band.gap_interval_px, end_edge_observation_id="end",
            next_start_edge_observation_id="start")

    def balance(self, plan=None, *, rows=None, reader=None):
        return balance_terminal_windows(plan or self.plan, rows or self.rows, (self.relation,), (self.band,), 4.,
                                        reader or (lambda i, b: self.pair))

    def test_only_the_extra_inner_margin_moves_and_all_measurements_survive(self):
        result = self.balance()
        self.assertTrue(result.supported)
        self.assertIs(result.windows[0], self.plan.windows[0])
        before, after = self.plan.windows[-1], result.windows[-1]
        self.assertIs(after.terminal_pair, self.pair)
        self.assertLess(after.joint_spans_px[0], before.joint_spans_px[0])
        self.assertGreaterEqual(after.joint_spans_px[0], before.fixed_size.frame_width_px)
        self.assertEqual(after.joint_spans_px[1], before.joint_spans_px[1])
        self.assertEqual(after.mandatory_source_footprint, before.mandatory_source_footprint)
        self.assertEqual(after.requested_source_footprint[1:3], before.requested_source_footprint[1:3])
        self.assertEqual(after.member_budgets, (after.coverage,))
        self.assertNotEqual(after.coverage, before.coverage)

    def test_interchanged_ordinal_or_incomplete_material_does_not_trim(self):
        self.relation.relation_ordinal = 2
        self.assertIs(self.balance(), self.plan)
        self.relation.relation_ordinal = 1
        self.band.material_support_region_count = 2
        self.assertIs(self.balance(), self.plan)
        self.band.material_support_region_count = 3
        self.pair.samples[0].native_background_texture.coherent_background_preference_side = -1
        self.assertIs(self.balance(), self.plan)

    def test_tilt_must_match_the_rays_and_protect_the_extreme_corner(self):
        self.pair.right.canonical_direction_degrees = 3.
        self.assertIs(self.balance(), self.plan)
        self.pair.right.canonical_direction_degrees = 0.
        self.pair.right.physical_line_region = PhysicalLineRegion(75., ((302., 0.), (298., -.06)))
        self.assertIs(self.balance(), self.plan)

    def test_extra_guard_blocks_the_optional_join_before_any_trace_lookup(self):
        guarded = compose_source(self.rows, guards=(WindowGuard(), WindowGuard(FiniteInterval(300., 303.))))
        self.assertIs(self.balance(guarded, reader=lambda *_: self.fail("unexpected lookup")), guarded)

    def test_reverse_ordinal_keeps_the_same_physical_scan_end(self):
        rows = tuple(replace(row, sequence_direction=-1, envelope=replace(row.envelope, lane_ordinal=i))
                     for i, row in enumerate(self.rows[::-1], 1))
        self.relation.end_edge_observation_id = "start"
        self.relation.next_start_edge_observation_id = "end"
        result = self.balance(compose_source(rows), rows=rows)
        self.assertIs(result.windows[0].terminal_pair, self.pair)
        self.assertIsNone(result.windows[-1].terminal_pair)
