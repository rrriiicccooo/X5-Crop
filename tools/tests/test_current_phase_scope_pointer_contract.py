from dataclasses import replace
import unittest

from tools.tests.phase_test_support import _phase_candidate_group
from tools.tests.template_test_support import phase_template
from x5crop.detection.photo_geometry.template_phase import account_prior_phase_fit
from x5crop.detection.photo_geometry.template_phase_competition import (
    fit_template_phase,
)
from x5crop.report.read_models import typed_read_model
from x5crop.domain import FiniteInterval


class CurrentPhaseScopePointerContractTests(unittest.TestCase):
    def _fit(self, holder_span=500.0):
        return fit_template_phase(
            _phase_candidate_group("current-scope-pointer", 0.0),
            phase_template(2),
            holder_span_px=FiniteInterval(0.0, holder_span),
        )

    def test_producer_binds_the_scope_it_actually_created(self):
        result = self._fit()

        self.assertEqual(len(result.competition_scopes), 1)
        self.assertEqual(
            result.current_competition_scope_id,
            result.competition_scopes[0].scope_id,
        )
        self.assertEqual(
            result.current_competition_scope_id,
            result.competition_scope_evaluations[0],
        )
        self.assertEqual(
            typed_read_model(result)["current_competition_scope_id"],
            result.current_competition_scope_id,
        )

    def test_history_aggregation_keeps_current_identity_and_exact_dedup(self):
        current = self._fit(500.0)
        prior = self._fit(600.0)

        aggregated = account_prior_phase_fit(current, prior)
        self.assertEqual(
            aggregated.current_competition_scope_id,
            current.current_competition_scope_id,
        )
        self.assertEqual(
            tuple(scope.scope_id for scope in aggregated.competition_scopes),
            aggregated.competition_scope_evaluations,
        )
        self.assertIn(prior.current_competition_scope_id, aggregated.competition_scope_evaluations)

        reordered = replace(
            aggregated,
            competition_scopes=tuple(reversed(aggregated.competition_scopes)),
        )
        self.assertEqual(
            reordered.current_competition_scope_id,
            current.current_competition_scope_id,
        )
        self.assertEqual(
            reordered.competition_scope_evaluations,
            aggregated.competition_scope_evaluations,
        )

        duplicate = account_prior_phase_fit(current, current)
        self.assertEqual(
            duplicate.current_competition_scope_id,
            current.current_competition_scope_id,
        )
        self.assertEqual(duplicate.competition_scopes, current.competition_scopes)
        self.assertEqual(
            duplicate.competition_scope_evaluations,
            (
                current.current_competition_scope_id,
                current.current_competition_scope_id,
            ),
        )

        reversed_history = account_prior_phase_fit(prior, current)
        self.assertEqual(
            reversed_history.current_competition_scope_id,
            prior.current_competition_scope_id,
        )
        self.assertEqual(
            tuple(scope.scope_id for scope in reversed_history.competition_scopes),
            reversed_history.competition_scope_evaluations,
        )

    def test_pointer_is_optional_but_nonempty_and_registered_when_present(self):
        result = self._fit()

        no_pointer = replace(result, current_competition_scope_id=None)
        self.assertIsNone(no_pointer.current_competition_scope_id)
        self.assertEqual(no_pointer.competition_scopes, result.competition_scopes)
        self.assertEqual(
            no_pointer.competition_scope_evaluations,
            result.competition_scope_evaluations,
        )

        for invalid in ("", "phase-competition-scope:not-registered", 7):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(
                ValueError,
                "current phase competition scope pointer",
            ):
                replace(result, current_competition_scope_id=invalid)


if __name__ == "__main__":
    unittest.main()
