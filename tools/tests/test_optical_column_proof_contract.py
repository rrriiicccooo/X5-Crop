"""The native optical literal-column proof stays source-bound and budgeted."""

from dataclasses import replace
import unittest

import numpy as np

from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_optical_column_proof import (
    OpticalColumnProof,
    _ColumnProofUnavailable,
    _verified_prefix_update,
    measure_optical_column_proof,
    validate_optical_column_pixels,
)
from x5crop.detection.photo_geometry.native_optical_exterior import observe_optical_exterior


def _exterior_fixture():
    from tools.tests.test_native_optical_exterior_contract import NativeOpticalExteriorTest

    case = NativeOpticalExteriorTest()
    case.setUp()
    return case


class OpticalColumnProofContractTest(unittest.TestCase):
    def test_wrong_component_is_not_promoted_by_a_matching_rgb_cut(self):
        rgb = np.full((32, 3), 12_000, dtype=np.uint16)
        rgb[16:] = (61_000, 59_000, 57_000)
        component = np.zeros((32, 2), dtype=bool)
        component[15, 0] = True
        with self.assertRaises(_ColumnProofUnavailable):
            _verified_prefix_update(rgb, 16, component, 0, (2, 4, 1), 0)

    def test_unmatched_column_keeps_the_proof_unavailable(self):
        rgb = np.full((32, 3), 12_000, dtype=np.uint16)
        component = np.zeros((32, 1), dtype=bool)
        component[16, 0] = True
        with self.assertRaises(_ColumnProofUnavailable):
            _verified_prefix_update(rgb, 16, component, 0, (2, 4, 1), 0)

    def test_literal_prefix_is_capped_by_the_original_first_cut(self):
        rgb = np.full((32, 3), 12_000, dtype=np.uint16)
        rgb[16:] = (61_000, 59_000, 57_000)
        component = np.zeros((32, 1), dtype=bool)
        component[16, 0] = True
        self.assertEqual(_verified_prefix_update(rgb, 16, component, 0, (2, 4, 1), 0), 15)

    def test_deeper_intersection_keeps_the_first_cut_and_requires_the_same_component(self):
        rgb = np.full((40, 3), 12_000, dtype=np.uint16)
        rgb[16:] = (61_000, 59_000, 57_000)
        component = np.zeros((40, 2), dtype=bool)
        component[12, 0] = component[24, 1] = True
        with self.assertRaises(_ColumnProofUnavailable):
            _verified_prefix_update(rgb, 12, component, 0, (2, 4, 1), 0)
        component[24, 0] = True
        self.assertEqual(_verified_prefix_update(rgb, 12, component, 0, (2, 4, 1), 0), 12)

    def test_budget_is_reserved_before_a_literal_column_is_read(self):
        case = _exterior_fixture()
        observation = observe_optical_exterior(case.source, case.plan)
        self.assertIsNotNone(observation)
        budget = NativeCompartmentBudget(
            "source", "lane", available_value_visits=0,
            persistent_input_bytes=0, maximum_temporary_bytes=0,
        )
        self.assertIsNone(measure_optical_column_proof(case.source, observation, budget))
        self.assertTrue(budget.exhausted)
        self.assertEqual(budget.steps, [])

    def test_original_tiff_tamper_is_rejected_by_golden_replay(self):
        case = _exterior_fixture()
        # Keep the real exterior comparison valid but outside the recorded
        # palette range, forcing one literal source-column read.
        case.source[10, 253] = (51_000, 50_000, 49_000)
        observation = observe_optical_exterior(case.source, case.plan)
        self.assertIsNotNone(observation)
        budget = NativeCompartmentBudget(
            "source", "lane", available_value_visits=10**9,
            persistent_input_bytes=0, maximum_temporary_bytes=10**9,
        )
        proof = measure_optical_column_proof(case.source, observation, budget)
        self.assertIsInstance(proof, OpticalColumnProof)
        self.assertEqual(len(proof.literal_reads), 1)
        replay_budget = NativeCompartmentBudget(
            "source", "lane", available_value_visits=10**9,
            persistent_input_bytes=0, maximum_temporary_bytes=10**9,
        )
        self.assertEqual(measure_optical_column_proof(None, observation, replay_budget, replay=proof), proof)
        self.assertEqual(budget.steps, replay_budget.steps)
        altered = case.source.copy()
        altered[10, 253] = (51_001, 50_000, 49_000)
        with self.assertRaises(ValueError):
            validate_optical_column_pixels(altered, observation, proof)

    def test_replay_rejects_an_altered_proof(self):
        case = _exterior_fixture()
        observation = observe_optical_exterior(case.source, case.plan)
        self.assertIsNotNone(observation)
        budget = NativeCompartmentBudget(
            "source", "lane", available_value_visits=10**9,
            persistent_input_bytes=0, maximum_temporary_bytes=10**9,
        )
        proof = measure_optical_column_proof(case.source, observation, budget)
        self.assertIsInstance(proof, OpticalColumnProof)
        altered = replace(proof, normal_intervals=())
        with self.assertRaises(ValueError):
            measure_optical_column_proof(None, observation, budget, replay=altered)


if __name__ == "__main__":
    unittest.main()
