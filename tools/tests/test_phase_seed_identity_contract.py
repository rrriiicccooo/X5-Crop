from __future__ import annotations

from dataclasses import replace
from itertools import permutations
import unittest
from unittest.mock import patch

from x5crop.detection.photo_geometry import (
    template_phase_candidate_model as candidate_model,
    template_phase_competition as phase_competition,
    template_phase_fitting as phase_fitting,
    template_phase_observations as phase_observations,
)
from tools.tests.template_test_support import (
    phase_edge,
    phase_separator,
    phase_template,
)
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseFailureKind,
    PhaseFitStatus,
)
from x5crop.domain import FiniteInterval, ObservationId


def anchor(name, coordinate, role):
    return replace(phase_edge(name, coordinate), qualified_anchor_roles=(role,))


class PhaseSeedIdentityContractTest(unittest.TestCase):
    def test_quantized_seed_identity_keeps_original_parameters_and_raw_identity(self):
        first = candidate_model._PhaseSeed(10.12345678912, 120.12345678912,
                                           ((0, ObservationId("first")),))
        same = candidate_model._PhaseSeed(10.12345678918, 120.12345678918,
                                          first.required_bindings)
        self.assertEqual(first, same)
        self.assertEqual(hash(first), hash(same))
        self.assertEqual(len({first, same}), 1)
        self.assertEqual(first.phase_px, 10.12345678912)
        self.assertEqual(same.pitch_px, 120.12345678918)
        self.assertNotEqual(first.phase_px, same.phase_px)
        different = replace(same, required_bindings=((0, ObservationId("different")),))
        self.assertNotEqual(first, different)
        self.assertEqual(first.geometry_key, different.geometry_key)

    def test_fixed_gap_keeps_unrounded_parameters_before_low_rank_fit(self):
        for scale in (20140.0 / 232.0, 9134.0 / 232.0, 28772.0 / 232.0):
            with self.subTest(scale=scale):
                width = FiniteInterval(35.05 * scale, 36.95 * scale)
                gap = FiniteInterval.exact(2.0 * scale)
                pitch = FiniteInterval(width.minimum + gap.minimum,
                                       width.maximum + gap.maximum)
                base = phase_template(1)
                spec = replace(base, frame_width_px=width, pitch_px=pitch, nominal_gap_px=gap,
                    phase_lattice_authority=replace(base.phase_lattice_authority, period_px=pitch))
                observations = (anchor("precise:start", 300.12577654, BoundaryRole.START),
                    anchor("precise:end", 300.12577654 + width.center, BoundaryRole.END))
                self.assertNotEqual(pitch.center, round(pitch.center, 9))
                result = phase_competition.fit_template_phase(observations, spec)
                self.assertIsNotNone(result.best)
                assert result.best is not None
                self.assertEqual(result.best.pitch_fit.canonical_pitch_px, pitch.center)
                self.assertEqual(result.best.binding_observation_ids, ("precise:start", "precise:end"))
                self.assertEqual(result.receipt.phase_hypothesis_count, 1)
                result.receipt.validate_bounds()

    def test_compatible_recipes_still_merge_before_fitting(self):
        observations = (
            anchor("a", 10, BoundaryRole.START),
            anchor("z", 110, BoundaryRole.END),
        )
        with patch.object(phase_fitting, "_fit_seed", wraps=phase_fitting._fit_seed) as fit:
            result = phase_competition.fit_template_phase(observations, phase_template(1))
        self.assertEqual(result.status, PhaseFitStatus.RESOLVED)
        self.assertEqual(fit.call_count, 1)
        self.assertEqual(result.best.binding_observation_ids, ("a", "z"))
        result.receipt.validate_bounds()

    def test_equal_coordinates_do_not_erase_distinct_identities(self):
        observations = (
            anchor("a", 10, BoundaryRole.START),
            anchor("b", 10, BoundaryRole.START),
            anchor("z", 110, BoundaryRole.END),
        )
        for order in permutations(observations):
            with self.subTest(order=tuple(str(item.observation_id) for item in order)):
                with patch.object(phase_fitting, "_fit_seed", wraps=phase_fitting._fit_seed) as fit:
                    result = phase_competition.fit_template_phase(order, phase_template(1))
                self.assertEqual(result.status, PhaseFitStatus.AMBIGUOUS)
                self.assertEqual(
                    {result.best.binding_observation_ids, result.runner_up.binding_observation_ids},
                    {("a", "z"), ("b", "z")},
                )
                # Three generated recipes, no product of conflicting bindings.
                self.assertEqual(fit.call_count, 3)
                self.assertEqual(result.receipt.phase_hypothesis_count, 3)
                result.receipt.validate_bounds()

    def test_same_bucket_recipes_keep_distinct_native_observations_at_full_precision(self):
        observations = (anchor("a", 10.12345678912, BoundaryRole.START),
            anchor("b", 10.12345678918, BoundaryRole.START),
            anchor("z", 110.12345678912, BoundaryRole.END))
        for order in permutations(observations):
            with self.subTest(order=tuple(str(item.observation_id) for item in order)):
                with patch.object(phase_fitting, "_fit_seed", wraps=phase_fitting._fit_seed) as fit:
                    result = phase_competition.fit_template_phase(order, phase_template(1))
                self.assertEqual(result.status, PhaseFitStatus.AMBIGUOUS)
                self.assertEqual({result.best.binding_observation_ids, result.runner_up.binding_observation_ids},
                                 {("a", "z"), ("b", "z")})
                self.assertEqual(fit.call_count, 3)
                self.assertEqual(result.receipt.phase_hypothesis_count, 3)
                result.receipt.validate_bounds()

    def test_second_material_band_preserves_both_native_interpretations(self):
        start, end = BoundaryRole.START, BoundaryRole.END
        observations = (
            anchor("a", 10, start), anchor("e", 110, end),
            anchor("s", 130, start), anchor("t", 132, start),
            anchor("z", 230, end),
        )
        bands = (
            phase_separator("band", observations[1], observations[2], FiniteInterval.exact(20)),
            phase_separator("alternative", observations[1], observations[3], FiniteInterval(20, 22)),
        )
        for order in (bands, tuple(reversed(bands))):
            with self.subTest(bands=order):
                result = phase_competition.fit_template_phase(
                    observations, phase_template(2), separator_bands=order,
                )
                self.assertEqual(result.status, PhaseFitStatus.AMBIGUOUS)
                self.assertEqual(
                    {result.best.binding_observation_ids, result.runner_up.binding_observation_ids},
                    {("a", "e", "s", "z"), ("a", "e", "t", "z")},
                )
                self.assertLessEqual(result.receipt.phase_hypothesis_count, 5 * 6)
                result.receipt.validate_bounds()

    def test_raw_recipe_overflow_cannot_hide_in_one_geometric_bucket(self):
        observations = (
            anchor("a", 10, BoundaryRole.START),
            anchor("z", 110, BoundaryRole.END),
        )
        cap = len(observations) * 6
        recipes = tuple(
            candidate_model._PhaseSeed(10.0, 120.0, ((0, ObservationId(f"choice:{i}")),))
            for i in range(cap + 1)
        )
        with patch.object(phase_observations, "_separator_phase_seeds", return_value=recipes), \
                patch.object(phase_fitting, "_fit_seed", wraps=phase_fitting._fit_seed) as fit:
            result = phase_competition.fit_template_phase(observations, phase_template(1))
        self.assertEqual(result.status, PhaseFitStatus.BOUND_EXCEEDED)
        self.assertEqual(result.failure_kind, PhaseFailureKind.HYPOTHESIS_BOUND_EXCEEDED)
        self.assertIsNone(result.best)
        self.assertIsNone(result.runner_up)
        self.assertEqual(fit.call_count, 0)
        self.assertEqual(result.receipt.phase_hypothesis_count, cap + 1)
        self.assertGreaterEqual(result.receipt.peak_temporary_bytes, cap * 2 * 32)

    def test_closed_bucket_skips_only_recipes_that_cannot_fit_the_holder(self):
        native = tuple(
            anchor(f"native:{i}", coordinate, role)
            for i, (coordinate, role) in enumerate(zip(
                (10, 110, 130, 230, 250, 350),
                (BoundaryRole.START, BoundaryRole.END) * 3,
                strict=True,
            ))
        )
        outside = tuple(anchor(f"outside:{i}", 500, BoundaryRole.START) for i in range(17))
        observations = native + outside
        recipes = tuple(
            candidate_model._PhaseSeed(500, 120, ((0, first.observation_id), (3, second.observation_id)))
            for first, second in permutations(outside, 2)
        )
        compiled = phase_template(3)
        holder = FiniteInterval(0, 350)
        reference = phase_competition.fit_template_phase(observations, compiled, holder_span_px=holder)
        with patch.object(phase_observations, "_separator_phase_seeds", return_value=recipes):
            uncontrolled = phase_competition.fit_template_phase(observations, compiled)
            bounded = phase_competition.fit_template_phase(observations, compiled, holder_span_px=holder)
        self.assertEqual(uncontrolled.failure_kind, PhaseFailureKind.HYPOTHESIS_BOUND_EXCEEDED)
        self.assertEqual(bounded.status, PhaseFitStatus.RESOLVED)
        self.assertEqual(bounded.best, reference.best)
        self.assertEqual(bounded.competition_scopes[0].members, reference.competition_scopes[0].members)
        self.assertGreaterEqual(bounded.receipt.phase_seed_domain_rejected_count, len(recipes))
        bounded.receipt.validate_bounds()

    def test_identical_generated_recipes_are_deduplicated_before_cap(self):
        observations = (
            anchor("a", 10, BoundaryRole.START),
            anchor("z", 110, BoundaryRole.END),
        )
        seed = candidate_model._PhaseSeed(10.0, 120.0, ((0, observations[0].observation_id),))
        with patch.object(phase_observations, "_separator_phase_seeds", return_value=(seed,) * 20):
            result = phase_competition.fit_template_phase(observations, phase_template(1))
        self.assertEqual(result.status, PhaseFitStatus.RESOLVED)
        self.assertEqual(result.receipt.phase_hypothesis_count, 1)
        result.receipt.validate_bounds()

    def test_many_compatible_recipes_do_not_consume_fit_slots(self):
        observations = tuple(
            anchor(str(i), 10 + 120 * (i // 2) + (100 if i % 2 else 0),
                   BoundaryRole.END if i % 2 else BoundaryRole.START)
            for i in range(6)
        )
        bindings = tuple((i, item.observation_id) for i, item in enumerate(observations))
        recipes = tuple(
            candidate_model._PhaseSeed(
                10.0, 120.0,
                tuple(binding for i, binding in enumerate(bindings) if mask & (1 << i)),
            )
            for mask in range(1, 64)
        )
        with patch.object(phase_observations, "_separator_phase_seeds", return_value=recipes):
            result = phase_competition.fit_template_phase(observations, phase_template(3))
        self.assertEqual(result.status, PhaseFitStatus.RESOLVED)
        self.assertEqual(result.best.binding_observation_ids, tuple(str(i) for i in range(6)))
        result.receipt.validate_bounds()

    def test_geometric_bucket_overflow_returns_no_prefix_fit(self):
        observations = (
            anchor("a", 10, BoundaryRole.START),
            anchor("z", 110, BoundaryRole.END),
        )
        cap = len(observations) * 6
        recipes = tuple(candidate_model._PhaseSeed(float(i), 120.0) for i in range(cap + 1))
        with patch.object(phase_observations, "_separator_phase_seeds", return_value=recipes), \
                patch.object(phase_fitting, "_fit_seed", wraps=phase_fitting._fit_seed) as fit:
            result = phase_competition.fit_template_phase(observations, phase_template(1))
        self.assertEqual(result.status, PhaseFitStatus.BOUND_EXCEEDED)
        self.assertIsNone(result.best)
        self.assertEqual(fit.call_count, 0)
