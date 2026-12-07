"""Chronological same-role fit credit is bound to the native Frame ledger.

The three-Frame fixture uses the production collection builder and fitter.  The
G4/K3 case is used only for a numerical parent-reservation forecast; it is not
turned into a synthetic output or release qualification.
"""

from __future__ import annotations

from dataclasses import replace
import unittest

from tools.regression.report_validation import _read_common_proof
from tools.tests.test_alternative_anchor_provenance_storage_contract import (
    _g4_k3_case,
    _register as _register_g4_k3,
)
from tools.tests.test_photo_frame_cross_collection_contract import (
    _build_collection,
    _build_inputs,
)
from tools.tests.test_photo_frame_registration_order_replay_contract import (
    _case as _order_case,
)
from tools.regression.photo_frame_report_validation import (
    validate_photo_frame_membership_initial_state,
)
from x5crop.detection.photo_geometry import lane_preparation
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_family_membership import (
    MAXIMUM_MEMBERSHIP_VISITS,
    NativeMembershipFitPrefix,
)
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossCollection,
    PhotoFrameCrossFailureKind,
    validate_photo_frame_following_membership,
)
from x5crop.detection.photo_geometry.template_photo_frame_resources import (
    PhotoFrameMembershipAdmission,
    PhotoFrameMembershipResourceFailure,
    photo_frame_membership_resource_bounds,
)
from x5crop.report.read_models import typed_read_model


def _advance_prefix_counts(prefix, receipt):
    """Recompute the next prefix from the actual prior receipt fields."""

    runs = tuple(
        prior + budget.registered_run_count
        for prior, budget in zip(
            prefix.prior_registered_run_counts, receipt.fit_budgets, strict=True
        )
    )
    fits = tuple(
        prior
        + budget.registered_run_count
        + budget.original_family_fit_count
        + budget.additional_union_count
        for prior, budget in zip(
            prefix.prior_fit_attempt_counts, receipt.fit_budgets, strict=True
        )
    )
    constrained = tuple(
        prior + budget.original_constrained_fit_count + budget.additional_union_count
        for prior, budget in zip(
            prefix.prior_constrained_fit_attempt_counts,
            receipt.fit_budgets,
            strict=True,
        )
    )
    return runs, fits, constrained


def _retag_registration(registration, prefix):
    """Keep one registration's nested admission/receipt/budgets self-consistent."""

    receipt = registration.registered.membership_receipt
    if receipt is None or registration.membership_admission is None:
        raise AssertionError("prefix fixture must have an admitted complete receipt")
    receipt = replace(
        receipt,
        native_fit_prefix=prefix,
        fit_budgets=tuple(
            replace(budget, native_fit_prefix=prefix)
            for budget in receipt.fit_budgets
        ),
    )
    registered = replace(registration.registered, membership_receipt=receipt)
    admission = replace(registration.membership_admission, native_fit_prefix=prefix)
    return replace(
        registration,
        registered=registered,
        membership_admission=admission,
    )


class PhotoFrameFitCreditLedgerContractTest(unittest.TestCase):
    def test_three_frame_prefixes_bind_to_prior_receipts_and_roundtrip_strictly(self):
        inputs = _build_inputs()
        collection = _build_collection(inputs)
        self.assertTrue(collection.complete)
        self.assertIsNone(collection.failure_kind)

        # The ordinary global registration remains the old 3R/2R owner and
        # must not carry a native Frame prefix.
        self.assertIsNone(inputs.original_registration_work.membership.native_fit_prefix)

        replayed = _read_common_proof(
            typed_read_model(collection), PhotoFrameCrossCollection
        )
        self.assertEqual(replayed, collection)

        expected_runs = (0, 0)
        expected_fits = (0, 0)
        expected_constrained = (0, 0)
        for registration in collection.registrations:
            admission = registration.membership_admission
            receipt = registration.registered.membership_receipt
            self.assertIsNotNone(admission)
            self.assertIsNotNone(receipt)
            prefix = admission.native_fit_prefix
            self.assertIsNotNone(prefix)
            self.assertEqual(prefix.scope_id, registration.scope.scope_id)
            self.assertEqual(prefix.frame_ordinal, registration.scope.domain.frame_ordinal)
            self.assertEqual(prefix.prior_registered_run_counts, expected_runs)
            self.assertEqual(prefix.prior_fit_attempt_counts, expected_fits)
            self.assertEqual(
                prefix.prior_constrained_fit_attempt_counts,
                expected_constrained,
            )
            self.assertEqual(receipt.native_fit_prefix, prefix)
            self.assertTrue(
                all(budget.native_fit_prefix == prefix for budget in receipt.fit_budgets)
            )
            expected_runs, expected_fits, expected_constrained = _advance_prefix_counts(
                prefix, receipt
            )

        self.assertEqual(expected_runs, (3, 3))
        self.assertEqual(expected_fits, (3, 3))
        self.assertEqual(expected_constrained, (0, 0))

    def test_self_consistent_second_frame_future_credit_is_rejected_by_collection(self):
        collection = _build_collection(_build_inputs())
        second = collection.registrations[1]
        original = second.membership_admission.native_fit_prefix
        self.assertIsNotNone(original)
        # Counts remain valid NativeMembershipFitPrefix values, but claim
        # credit from a future Frame.  Admission, receipt, and both role
        # budgets are changed together so the child DTO is internally valid.
        forged = replace(
            original,
            prior_registered_run_counts=(2, 2),
            prior_fit_attempt_counts=(2, 2),
        )
        forged_second = _retag_registration(second, forged)
        self.assertEqual(
            forged_second.registered.membership_receipt.native_fit_prefix,
            forged_second.membership_admission.native_fit_prefix,
        )
        with self.assertRaisesRegex(
            ValueError, "reset its shared membership allowance"
        ):
            replace(
                collection,
                registrations=(collection.registrations[0], forged_second, collection.registrations[2]),
            )

    def test_reordering_cross_role_credit_and_cleared_history_are_rejected(self):
        collection = _build_collection(_build_inputs())
        with self.subTest(change="reordered frames"), self.assertRaises(ValueError):
            replace(
                collection,
                registrations=(
                    collection.registrations[1],
                    collection.registrations[0],
                    collection.registrations[2],
                ),
            )

        third = collection.registrations[2]
        original = third.membership_admission.native_fit_prefix
        self.assertIsNotNone(original)
        cases = (
            (
                "cross-role prior count",
                replace(
                    original,
                    prior_registered_run_counts=(2, 1),
                    prior_fit_attempt_counts=(2, 1),
                ),
                2,
            ),
            (
                "cleared prior fee",
                replace(
                    collection.registrations[1].membership_admission.native_fit_prefix,
                    prior_registered_run_counts=(0, 0),
                    prior_fit_attempt_counts=(0, 0),
                ),
                1,
            ),
        )
        for label, forged, index in cases:
            with self.subTest(change=label), self.assertRaisesRegex(
                ValueError, "reset its shared membership allowance"
            ):
                forged_registration = _retag_registration(
                    collection.registrations[index], forged
                )
                registrations = list(collection.registrations)
                registrations[index] = forged_registration
                replace(collection, registrations=tuple(registrations))

    def test_resource_refusal_keeps_only_final_none_receipt_without_advancing_credit(self):
        case = _order_case(maximum_bytes=9_000_000)
        stage = case.stage
        self.assertEqual(stage.failure_kind, PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
        self.assertEqual(len(stage.registrations), 2)
        first, refused = stage.registrations
        self.assertIsNotNone(first.registered.membership_receipt)
        self.assertIsNone(refused.registered.membership_receipt)
        prefix = refused.membership_admission.native_fit_prefix
        self.assertIsNotNone(prefix)
        self.assertEqual(prefix.frame_ordinal, refused.scope.domain.frame_ordinal)
        expected = _advance_prefix_counts(
            first.membership_admission.native_fit_prefix,
            first.registered.membership_receipt,
        )
        self.assertEqual(prefix.prior_registered_run_counts, expected[0])
        self.assertEqual(prefix.prior_fit_attempt_counts, expected[1])
        self.assertEqual(prefix.prior_constrained_fit_attempt_counts, expected[2])
        self.assertFalse(refused.membership_admission.admitted)

    def test_g4_k3_parent_forecast_keeps_borrowed_fit_body_separate_from_output(self):
        top, bottom, scope, profile, top_parent, bottom_parent = _g4_k3_case()
        registered = _register_g4_k3(
            (top, bottom, scope, profile, top_parent, bottom_parent)
        )
        self.assertEqual(len(registered.anchor_competitions), 2)
        # This is a pure second-Frame arithmetic prefix.  It is deliberately
        # not attached to the real frame-ordinal-1 scope or any output proof.
        prefix = NativeMembershipFitPrefix(
            "forecast:second-native-frame",
            2,
            (registered.registered_top_run_count, registered.registered_bottom_run_count),
            (registered.registered_top_run_count, registered.registered_bottom_run_count),
            (0, 0),
        )
        bounds = photo_frame_membership_resource_bounds(
            registered,
            len(top.transitions) + len(bottom.transitions),
            len(scope.registered_trace_coordinates_px),
            4096,
            native_fit_prefix=prefix,
        )
        scope_bytes, family_bytes, borrowed_body, metadata = bounds
        self.assertGreater(borrowed_body, 0)
        self.assertGreater(metadata, 0)
        admission = PhotoFrameMembershipAdmission(
            scope_id=prefix.scope_id,
            initial_visit_budget=4096,
            initial_retained_scope_prefix_bytes=0,
            scope_storage_byte_bound=scope_bytes,
            family_storage_byte_bound=family_bytes,
            borrowed_fit_storage_byte_bound=borrowed_body,
            metadata_visit_bound=metadata,
            available_temporary_bytes=10**9,
            available_metadata_visits=10**9,
            native_fit_prefix=prefix,
        )
        self.assertTrue(admission.admitted)
        self.assertGreater(admission.retained_byte_bound, scope_bytes + family_bytes)
        without_borrowed_body = replace(
            admission,
            available_temporary_bytes=2 * (scope_bytes + family_bytes),
        )
        self.assertEqual(
            without_borrowed_body.failure_kind,
            PhotoFrameMembershipResourceFailure.MEMORY,
        )
        self.assertFalse(without_borrowed_body.admitted)
        # This is deliberately forecast-only: zeroing the extra body must be
        # caught by the shared whole-parent recomputation, even though the
        # hypothetical prefix is not attached to the real ordinal-1 Frame.
        with self.assertRaisesRegex(ValueError, "whole-parent forecast"):
            replace(admission, borrowed_fit_storage_byte_bound=0).validate_registration(
                registered,
                len(top.transitions) + len(bottom.transitions),
                len(scope.registered_trace_coordinates_px),
            )
        self.assertIsNone(registered.coherent_role_work)

    def test_global_lane_and_following_report_guards_reject_zero_credit_native_context(self):
        simple = _build_collection(_build_inputs())
        self.assertEqual(simple.registrations[0].registered.membership_receipt.scopes, ())
        global_like = replace(
            simple.registrations[0].registered.membership_receipt,
            initial_visit_budget=MAXIMUM_MEMBERSHIP_VISITS,
            initial_retained_scope_prefix_bytes=0,
        )
        with self.assertRaisesRegex(
            ValueError, "global membership borrowed native Frame fit credit"
        ):
            validate_photo_frame_membership_initial_state(None, global_like)

        case = _order_case()
        native_base = case.stage.registrations[0].registered
        prefix = native_base.membership_receipt.native_fit_prefix
        self.assertIsNotNone(prefix)
        self.assertEqual(prefix.fit_credit(BoundaryRole.TOP), 0)
        self.assertEqual(prefix.fit_credit(BoundaryRole.BOTTOM), 0)

        with self.assertRaisesRegex(ValueError, "global Cross context"):
            lane_preparation.prepare_template_cross_context(
                None,
                native_base,
                template=object(),
                phase=object(),
                source_geometry=object(),
                source_frame_width_authority=None,
            )
        with self.assertRaisesRegex(ValueError, "global membership"):
            validate_photo_frame_following_membership(
                case.stage,
                replace(
                    global_like,
                    initial_visit_budget=MAXIMUM_MEMBERSHIP_VISITS
                    - case.stage.own_membership_visit_count,
                    initial_retained_scope_prefix_bytes=case.stage.started_retained_byte_bound,
                ),
            )
        self.assertIsNone(case.prepared.base_cross_registration.membership_receipt.native_fit_prefix)


if __name__ == "__main__":
    unittest.main()
