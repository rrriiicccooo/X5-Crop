from __future__ import annotations

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.tests import (
    test_phase_member_adjacency_propagation_contract as adjacency_fixture,
    test_template_intrinsic_review_refit_contract as intrinsic_fixture,
)
from tools.tests.template_test_support import calibrated_nominal_grid_prior
from x5crop.detection.photo_geometry import (
    template_intrinsic_review_refit as intrinsic_refit,
)
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleInputPreparation,
)
from x5crop.detection.photo_geometry.template_intrinsic_review_refit import (
    IntrinsicPhaseRefitFailureKind,
)
from x5crop.detection.photo_geometry.template_phase_projection import (
    CandidateProjectionWork,
    CandidateProjectionWorkBoundError,
)
from x5crop.detection.photo_geometry.template_phase_refinement import (
    _project_late_local_candidate,
)
from x5crop.domain import ObservationId


def _with_raw_group(phase_input):
    observations = tuple(
        replace(
            observation,
            raw_evidence_group_id=ObservationId("raw-group:shared"),
        )
        for observation in phase_input.observations
    )
    return replace(phase_input, observations=observations)


class SequenceRawGroupFeeContractTests(unittest.TestCase):
    def test_direct_projection_cache_and_template_miss_settle_group_fee_once(self):
        fixture = adjacency_fixture.PhaseMemberAdjacencyPropagationContractTest()
        _fit, phase_input, _analysis, _edges, _bands = fixture._fixture("narrow")
        phase_input = _with_raw_group(phase_input)
        preparation = DirectRoleInputPreparation(
            phase_input.observations,
            phase_input.separator_bands,
            phase_input.sequence_measurement_sets,
            phase_input.outer_material_boundaries,
        )

        self.assertGreater(
            preparation.pending_group_work_bound(phase_input.template),
            0,
        )
        first = preparation.projection_facts_for(phase_input)
        first_work = preparation.group_resolution_work_bound
        self.assertGreater(len(first), 0)
        self.assertGreater(first_work, 0)
        self.assertEqual(preparation.preparation_count, 1)
        self.assertGreater(preparation.group_resolution_peak_temporary_bytes, 0)

        cached = preparation.projection_facts_for(phase_input)
        self.assertEqual(cached, first)
        self.assertEqual(preparation.group_resolution_work_bound, first_work)
        self.assertEqual(
            preparation.pending_group_work_bound(phase_input.template),
            0,
        )
        self.assertEqual(preparation.preparation_count, 1)

        other_template = replace(
            phase_input.template,
            template_id="fee-contract-independent-template",
        )
        other_input = replace(
            phase_input,
            template=other_template,
            calibrated_nominal_grid_prior=calibrated_nominal_grid_prior(
                other_template
            ),
        )
        self.assertGreater(
            preparation.pending_group_work_bound(other_input.template),
            0,
        )
        other = preparation.projection_facts_for(other_input)
        self.assertEqual(other, first)
        self.assertGreater(
            preparation.group_resolution_work_bound,
            first_work,
        )
        self.assertEqual(preparation.preparation_count, 2)

    def test_late_candidate_failure_keeps_one_group_fee_and_no_prefix(self):
        fixture = adjacency_fixture.PhaseMemberAdjacencyPropagationContractTest()
        fit, phase_input, analysis, _edges, _bands = fixture._fixture("narrow")
        phase_input = _with_raw_group(phase_input)
        preparation = DirectRoleInputPreparation(
            phase_input.observations,
            phase_input.separator_bands,
            phase_input.sequence_measurement_sets,
            phase_input.outer_material_boundaries,
        )

        with self.assertRaises(CandidateProjectionWorkBoundError):
            _project_late_local_candidate(
                fit,
                phase_input,
                allow_direct_rank=True,
                adjacency_relations=analysis.relations,
                available_projection_work_units=0,
                direct_role_input_preparation=preparation,
            )
        self.assertEqual(preparation.group_resolution_work_bound, 0)

        first_work = CandidateProjectionWork()
        first_output, first_projection = _project_late_local_candidate(
            fit,
            phase_input,
            allow_direct_rank=True,
            adjacency_relations=analysis.relations,
            projection_work=first_work,
            direct_role_input_preparation=preparation,
        )
        self.assertIsNone(first_output)
        self.assertIsNotNone(first_projection)
        self.assertGreater(first_work.raw_group_resolution_work_bound, 0)
        self.assertEqual(
            first_work.raw_group_resolution_work_bound,
            preparation.group_resolution_work_bound,
        )

        cached_work = CandidateProjectionWork()
        cached_output, cached_projection = _project_late_local_candidate(
            fit,
            phase_input,
            allow_direct_rank=True,
            adjacency_relations=analysis.relations,
            projection_work=cached_work,
            direct_role_input_preparation=preparation,
        )
        self.assertIsNone(cached_output)
        self.assertIsNotNone(cached_projection)
        self.assertEqual(cached_work.raw_group_resolution_work_bound, 0)

    def test_intrinsic_failure_after_facts_keeps_fee_and_preflight_has_no_prefix(self):
        fixture = intrinsic_fixture.IntrinsicPhaseReviewRefitContractTests()
        phase_input, original = fixture._fixture()
        phase_input = _with_raw_group(phase_input)

        with patch.object(
            intrinsic_refit._phase_fitting,
            "_fit_seed",
            return_value=None,
        ) as fitter:
            failed = intrinsic_refit.build_intrinsic_phase_refit(
                phase_input,
                original,
            )
        self.assertEqual(
            failed.failure.kind,
            IntrinsicPhaseRefitFailureKind.FIT_UNAVAILABLE,
        )
        self.assertEqual(failed.work.fit_seed_call_count, 1)
        self.assertGreater(failed.work.raw_group_resolution_work_bound, 0)
        fitter.assert_called_once()

        with patch.object(
            intrinsic_refit,
            "phase_fact_metadata_byte_bound",
            return_value=intrinsic_refit.MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES,
        ), patch.object(intrinsic_refit._phase_fitting, "_fit_seed") as fitter:
            overflow = intrinsic_refit.build_intrinsic_phase_refit(
                phase_input,
                original,
            )
        self.assertEqual(
            overflow.failure.kind,
            IntrinsicPhaseRefitFailureKind.INPUT_FACTS_UNAVAILABLE,
        )
        self.assertIn("original phase allowance", overflow.failure.reason)
        self.assertIsNone(overflow.diagnostic)
        self.assertEqual(overflow.work.raw_group_resolution_work_bound, 0)
        fitter.assert_not_called()


if __name__ == "__main__":
    unittest.main()
