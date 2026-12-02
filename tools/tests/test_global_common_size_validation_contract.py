"""Adversarial metrology replay, separate from global member qualification."""

from copy import deepcopy
from dataclasses import replace
from functools import lru_cache
import unittest

from tools.regression.global_common_size_validation import validate_global_common_metrology
from tools.regression.photo_frame_output_validation import validate_photo_frame_output_replay
from tools.regression.report_validation import _read_common_proof
from tools.regression.source_native_size_validation import _identities
from tools.tests import test_global_common_native_size_contract as common_fixture_support
from tools.tests.test_photo_frame_output_replay_contract import _fixture,_produce
from tools.tests.test_source_native_output_size_contract import _unresolved_batch
from x5crop.detection.photo_geometry.template_global_common_size import (
    GlobalCommonSizeRecovery,evaluate_global_common_size,global_common_collection_retained_byte_bound,
    recover_global_common_size,
)
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope


@lru_cache(maxsize=2)
def _metrology(unresolved=(3,)):
    common_fixture_support.GlobalCommonNativeSizeContractTest.setUpClass()
    fixture=common_fixture_support.GlobalCommonNativeSizeContractTest
    original=fixture.original
    batch=_unresolved_batch(fixture.batch,unresolved)
    preserved=_identities(typed_read_model(original),typed_read_model(batch))
    with source_identity_scope(reserved_ids=preserved):
        recovery,common=evaluate_global_common_size(original,batch,
            prior_source_value_visits=0,retained_review_bytes=0)
    return recovery,common


class GlobalCommonSizeValidationContractTest(unittest.TestCase):
    def test_unclosed_collection_replays_dimensions_without_gaining_member_authority(self):
        recovery,common=_metrology()
        self.assertFalse(recovery.collection.complete)
        self.assertEqual(len(recovery.size_assessment.donors),2)
        self.assertEqual(recovery.scope,'output_size_only')
        self.assertEqual(common.placements,recovery.original_common.placements)
        self.assertIsNone(common.photo_frame_cross)
        validate_global_common_metrology(recovery,common)
        self.assertEqual(_read_common_proof(typed_read_model(recovery),GlobalCommonSizeRecovery),recovery)

    def test_missing_donor_failure_retains_all_started_fees_and_original_output(self):
        recovery,common=_metrology((2,3))
        self.assertIsNotNone(recovery.failure)
        self.assertEqual(len(recovery.size_assessment.donors),1)
        self.assertEqual(common,recovery.original_common)
        self.assertGreater(recovery.size_work.charged_value_visit_bound,0)
        validate_global_common_metrology(recovery,common)

    def test_source_limits_and_measurement_or_window_prices_cannot_be_increased_or_erased(self):
        recovery,common=_metrology()
        for field in ('maximum_temporary_bytes','maximum_source_value_visits','measurement_visit_bound','window_visit_bound'):
            plan=replace(recovery.size_work.plan,**{field:getattr(recovery.size_work.plan,field)+1})
            forged=replace(recovery,size_work=replace(recovery.size_work,plan=plan))
            with self.subTest(field=field),self.assertRaises(ValueError):
                validate_global_common_metrology(forged,common)

    def test_old_window_or_missing_original_member_cannot_replace_measured_complete_output(self):
        recovery,common=_metrology()
        with self.assertRaises(ValueError):
            validate_global_common_metrology(recovery,recovery.original_common)
        changed=deepcopy(typed_read_model(common))
        changed['placements'].pop()
        with self.assertRaises(ValueError):
            _read_common_proof(changed,type(common))

    def test_scope_source_identity_and_retained_allocation_tampering_are_rejected(self):
        recovery,common=_metrology()
        for mutation in ('scope','source_alias','retained'):
            raw=deepcopy(typed_read_model(recovery))
            if mutation=='scope':
                raw['scope']='physical_cross_authority'
            elif mutation=='source_alias':
                raw['size_assessment']['proof']['sizing_source_geometry']['geometry_id']=recovery.original_common.source_scan_geometry.geometry_id
            else:
                raw['original_common_retained_bytes']-=1
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                decoded=_read_common_proof(raw,GlobalCommonSizeRecovery)
                validate_global_common_metrology(decoded,common)

    def test_factory_requires_real_global_member_authority_before_any_measurement(self):
        recovery,_=_metrology()
        case=_fixture()
        result,common=recover_global_common_size(case.prepared,recovery.original_common,None,
            source_output_count=3)
        self.assertIsNone(result)
        self.assertEqual(common,recovery.original_common)

    def test_collection_only_replay_accepts_complete_measurements_without_an_output_attempt(self):
        case=_fixture()
        batch,attempt=_produce(case)
        replayed=validate_photo_frame_output_replay(case.prepared,batch,None,source_geometry=case.source,
            source_output_count=3,layout='horizontal',outer_placement=None,collection_only=True)
        self.assertEqual(replayed,batch)
        with self.assertRaises(ValueError):
            validate_photo_frame_output_replay(case.prepared,batch,attempt,source_geometry=case.source,
                source_output_count=3,layout='horizontal',outer_placement=case.outer,collection_only=True)

    def test_collection_replay_cannot_borrow_retained_bytes_or_a_larger_source_budget(self):
        case=_fixture()
        batch,_=_produce(case)
        with self.assertRaises(ValueError):
            validate_photo_frame_output_replay(case.prepared,batch,None,source_geometry=case.source,
                source_output_count=3,layout='horizontal',outer_placement=None,
                additional_retained_temporary_bytes=1,collection_only=True)
        self.assertEqual(global_common_collection_retained_byte_bound(batch),batch.work.retained_byte_bound)


if __name__=='__main__':
    unittest.main()
