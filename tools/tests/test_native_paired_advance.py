"""Two unequal stock gaps can constrain an unbound slot without measuring a phase anchor."""

from dataclasses import replace
import unittest

from tools.tests.template_test_support import calibrated_nominal_grid_prior, phase_template
from x5crop.domain import EvidenceState, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.native_paired_advance import PairedAdvance, advance_difference
from x5crop.detection.photo_geometry.template_model import SeparatorRelation, SeparatorRelationKind as Kind
from x5crop.detection.photo_geometry.template_native_grid_association import (
    NativeGridBoundaryBasis as Basis, NativeGridBoundarySource as Source, NativeGridGapFact, StockGridProjection,
)
from x5crop.detection.photo_geometry.template_nominal_grid_authority import (
    NominalGridInfeasibleError, NominalGridRoleConstraint as Anchor, solve_calibrated_nominal_grid_envelope,
)


class PairedAdvanceTest(unittest.TestCase):
    def setUp(self):
        self.pair = PairedAdvance(Id("entry"), Id("aggregate"), tuple(Id(f"band:{i}") for i in range(4)),
            tuple(Id(f"side:{i}") for i in range(4)),
            (Span(139., 141.), Span(149., 151.), Span(249., 251.), Span(279., 281.)),
            Span(8., 12.), Span(28., 32.), Span(16., 24.), (10, 50, 90), 50.)
        self.relations = (*(SeparatorRelation(i, Kind.NOMINAL, Span.exact(0.), 0.) for i in (1, 2)),
            SeparatorRelation(3, Kind.WIDE, Span.exact(5.), 5., Id("third"), Id("end:3"), Id("start:4"),
                              Span.exact(25.), 25.))
        template = phase_template(4)
        self.params = dict(prior=calibrated_nominal_grid_prior(template), template=template,
            integer_slot_offset=0, phase_authority_px=None, retained_direct_constraint_rank=3,
            relations=self.relations, role_constraints=(
                Anchor(0, self.pair.entry_id, 40., Span(38., 42.)),
                Anchor(4, self.pair.face_ids[3], 280., self.pair.positions[3]),
                Anchor(5, Id("end:3"), 380., Span(379., 381.))))

    def test_subtract_before_hull_and_veto_a_single_reversed_or_unbracketed_ray(self):
        first = {10: Span(1., 10.), 50: Span(11., 14.), 90: Span(20., 25.)}
        second = {10: Span(12., 18.), 50: Span(23., 27.), 90: Span(28., 32.)}
        self.assertEqual(advance_difference(first, second, 50), (Span(2., 17.), (10, 50, 90)))
        self.assertIsNone(advance_difference(first, second, 90))
        self.assertIsNone(advance_difference(first, {**second, 50: Span(14., 17.)}, 50))
        with self.assertRaises(ValueError):
            replace(self.pair, first=Span(0., 12.))
        with self.assertRaises(ValueError):
            replace(self.pair, face_ids=tuple(reversed(self.pair.band_ids)))

    def test_only_the_unbound_slot_moves_and_no_new_anchor_appears(self):
        baseline, _ = solve_calibrated_nominal_grid_envelope(**self.params)
        fitted, state = solve_calibrated_nominal_grid_envelope(**self.params, paired_advance=self.pair)
        self.assertEqual(state.phase_anchor_role_indices, (0, 4, 5))
        self.assertEqual(fitted.role_positions_px[4:], baseline.role_positions_px[4:])
        self.assertEqual(fitted.role_intervals_px[4:], baseline.role_intervals_px[4:])
        self.assertTrue(self.pair.permits(fitted.role_positions_px, 100., 120.))
        self.assertFalse(self.pair.permits(baseline.role_positions_px, 100., 120.))
        self.assertEqual(fitted.canonical_local_deltas_px[0], -fitted.canonical_local_deltas_px[1])
        self.assertTrue(all(not r.is_measured for r in self.relations[:2]))
        self.assertFalse(self.pair.admits_projection(3, (0, 1, 4, 5)))
        self.assertFalse(self.pair.admits_projection(2, (0, 4)))
        self.assertFalse(self.pair.admits_projection(3, (0, 5, 6)))

    def test_incompatible_gaps_and_changed_parent_never_select_another_layout(self):
        with self.assertRaises(NominalGridInfeasibleError):
            solve_calibrated_nominal_grid_envelope(**self.params,
                paired_advance=replace(self.pair, positions=(Span(118., 119.), *self.pair.positions[1:])))
        with self.assertRaises(ValueError):
            solve_calibrated_nominal_grid_envelope(**self.params,
                paired_advance=replace(self.pair, entry_id=Id("other")))

    def test_entrance_coverage_requires_the_whole_response_not_just_overlap(self):
        end = Source(1, Basis.ANCHOR_GRID_WIDTH, 0, self.pair.entry_id, Span(20., 60.), True, True)
        start = Source(2, Basis.GRID, None, None, None, True, False)
        projection = StockGridProjection(self.pair.first, 10., Span(36., 44.), self.pair, Span(36., 46.))
        fact = NativeGridGapFact(1, end, start, self.pair.first, 10., True, projection)
        self.assertEqual(fact.state, EvidenceState.SUPPORTED)
        incomplete = replace(projection, paired_anchor_px=Span(36., 43.99))
        self.assertEqual(replace(fact, stock_projection=incomplete).state, EvidenceState.UNAVAILABLE)
        with self.assertRaises(ValueError):
            replace(fact, end=replace(end, observation_id=Id("other")))
        # Without the two registered source gaps retain the entire independent residual.
        unpaired = StockGridProjection(self.pair.first, 10., Span(36., 44.))
        self.assertEqual(unpaired.envelope(end, start), Span(-16., 36.))
