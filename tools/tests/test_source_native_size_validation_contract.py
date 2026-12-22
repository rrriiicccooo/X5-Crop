"""Adversarial replay of independently measured Review dimensions and work."""

from copy import deepcopy
from functools import lru_cache
from types import SimpleNamespace
import unittest

from tools.regression.report_validation import _read_common_proof
from tools.regression.source_native_size_validation import (
    validate_source_native_size_context, validate_source_native_size_review,
)
from tools.tests.test_photo_frame_output_replay_contract import _fixture, _produce
from tools.tests.test_source_native_output_size_contract import _unresolved_batch
from tools.tests.test_source_native_size_gold_labels_contract import _source_review
from x5crop.domain import WorkspaceExtent
from x5crop.detection.photo_geometry.source_native_size_review import build_source_native_size_review
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.template_output import output_footprint_from_template_placement
from x5crop.detection.photo_geometry.output_model import fixed_output_coverage
from x5crop.report.read_models import typed_read_model
from x5crop.report.summary import photo_frame_output_work
from x5crop.run_local_identity import source_identity_scope


@lru_cache(maxsize=3)
def _replay_fixture(unresolved=(3,), with_common=False, with_phase=False):
    case=_fixture()
    batch,attempt=_produce(case)
    if unresolved:
        batch=_unresolved_batch(batch,unresolved)
    common=attempt.common_output if with_common else None
    attempt=attempt if with_common else None
    parent=_source_review(expanded_parent=True).parent_placement
    projection=project_format_placement(parent)
    native=tuple(output_footprint_from_template_placement(parent,projection,
        lane=case.prepared.lane,lane_ordinal=ordinal,layout='horizontal') for ordinal in range(1,4))
    budgets=tuple(fixed_output_coverage(output) for output in native)
    measurement=SimpleNamespace(**{**vars(case.prepared.measurement_work),
        'source_width_chain_retained_bytes':0,'peak_source_value_visit_bound':0})
    prepared=SimpleNamespace(**{**vars(case.prepared),
        'measurement_work':measurement,'photo_frame_registration_stage':None})
    proposal=SimpleNamespace(placement_id=parent.placement_id,output_footprints=native,
        direct_use_budget_assessments=budgets)
    original=SimpleNamespace(photo_frame_cross=batch,photo_frame_output_attempt=attempt,
        common_h_output=common,prepared=prepared,placement_proposal=proposal,
        alternative_placement_proposals=(),
        placement_competition=SimpleNamespace(placements=(parent,), common_phase_output='phase' if with_phase else None))
    reserved={parent.source_scan_geometry.geometry_id}
    with source_identity_scope(reserved_ids=reserved):
        review=build_source_native_size_review(original,source_output_count=3)
    if review is None or not review.work.measurement_started:
        raise AssertionError('synthetic failed native budget did not enter measured Review')
    lane={'lane_id':parent.lane_id,'source_native_size_review':typed_read_model(review),
        'initial_cross_source_input':None,'initial_cross_source_input_work_bound':0,
        'primary_output_qualification':None,'primary_output_qualification_work':None,
        'common_h_output':typed_read_model(common),
        'common_phase_selection':'phase' if with_phase else None,
        'common_h_authority':None if attempt is None else typed_read_model(attempt.authority),
        'photo_frame_cross_attempt':typed_read_model(batch) if common is None else None,
        'photo_frame_output_work':typed_read_model(photo_frame_output_work(attempt)),
        'photo_frame_registration_stage':None,'placement_proposal':{
            'placement_id':parent.placement_id,'output_footprints':typed_read_model(native),
            'direct_use_budget_assessments':typed_read_model(budgets)},
        'selected_placement_id':None,'peak_temporary_bytes':review.peak_temporary_bytes,
        'placement_competition':{'placements':typed_read_model((parent,))},
        'independent_phase_review':None,'alternative_placement_proposals':[]}
    return lane,prepared,parent.source_scan_geometry


def _validate(lane,source):
    return validate_source_native_size_review(lane,source_output_count=3,source_geometry=source,
        expected_source_extent=WorkspaceExtent(500,300),read_proof=_read_common_proof)


class SourceNativeSizeValidationContractTest(unittest.TestCase):
    def test_replay_counts_both_retained_common_outputs(self):
        lane,prepared,source=_replay_fixture((),with_common=True,with_phase=True)
        self.assertEqual(_validate(lane,source).work.plan.prior_retained_proposal_count,3)
        validate_source_native_size_context(lane,lane,prepared,source_output_count=3,read_proof=_read_common_proof)
        with self.assertRaises(ValueError):
            validate_source_native_size_context(lane,dict(lane,common_phase_selection=None),prepared,
                source_output_count=3,read_proof=_read_common_proof)

    def test_success_replays_independent_donors_and_every_original_protected_slot(self):
        lane,prepared,source=_replay_fixture()
        review=_validate(lane,source)
        self.assertIsNone(review.failure)
        self.assertEqual(len(review.size_assessment.donors),2)
        self.assertEqual(len(review.output_footprints),3)
        self.assertEqual(lane['photo_frame_cross_attempt']['failure_kind'],'member_authority_unavailable')
        validate_source_native_size_context(lane,lane,prepared,source_output_count=3,read_proof=_read_common_proof)

    def test_insufficient_donor_failure_keeps_measurement_and_started_fees(self):
        lane,prepared,source=_replay_fixture((2,3))
        review=_validate(lane,source)
        self.assertEqual(len(review.size_assessment.donors),1)
        self.assertIsNotNone(review.failure)
        self.assertTrue(review.work.measurement_started)
        self.assertGreater(review.work.charged_value_visit_bound,0)
        validate_source_native_size_context(lane,lane,prepared,source_output_count=3,read_proof=_read_common_proof)

    def test_complete_common_keeps_independent_review_and_prior_metrology_work(self):
        lane,prepared,source=_replay_fixture((),with_common=True)
        review=_validate(lane,source)
        self.assertIsNone(review.failure)
        self.assertEqual(review.work.plan.prior_retained_proposal_count,2)
        self.assertGreater(review.work.plan.retention_visit_bound,0)
        self.assertGreater(review.work.plan.prior_source_value_visit_bound,
                           prepared.measurement_work.peak_source_value_visit_bound)
        self.assertIsNotNone(lane['common_h_output'])
        self.assertIsNone(lane['selected_placement_id'])
        validate_source_native_size_context(lane,lane,prepared,source_output_count=3,read_proof=_read_common_proof)

    def test_missing_field_malformed_common_and_selected_review_are_rejected(self):
        lane,_,source=_replay_fixture()
        for mutation in ('missing','owner','selected'):
            changed=deepcopy(lane)
            if mutation=='missing':
                del changed['source_native_size_review']
            elif mutation=='owner':
                changed['common_h_output']={}
            else:
                changed['selected_placement_id']=changed['source_native_size_review']['placement_id']
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                _validate(changed,source)

    def test_altered_source_limits_and_undercharged_started_work_are_rejected(self):
        lane,_,source=_replay_fixture()
        for field in ('maximum_source_value_visits','maximum_temporary_bytes','measurement_visit_bound',
                      'prior_retained_proposal_count','retention_visit_bound'):
            changed=deepcopy(lane)
            changed['source_native_size_review']['work']['plan'][field]+=100
            with self.subTest(field=field),self.assertRaises(ValueError):
                _validate(changed,source)

    def test_full_native_protection_and_original_source_identity_cannot_be_replaced(self):
        lane,_,source=_replay_fixture()
        for mutation in ('protection','identity','donor'):
            changed=deepcopy(lane)
            raw=changed['source_native_size_review']
            if mutation=='protection':
                raw['output_footprints'][0]['members'][0]['mandatory_source_footprint'][0][1]+=1
            elif mutation=='identity':
                raw['size_assessment']['proof']['sizing_source_geometry']['geometry_id']=source.geometry_id
            else:
                raw['size_assessment']['donors'].pop()
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                _validate(changed,source)

    def test_development_replay_binds_priors_and_detects_omitted_applicable_review(self):
        lane,prepared,_=_replay_fixture()
        altered=SimpleNamespace(**{**vars(prepared),'measurement_work':SimpleNamespace(
            **{**vars(prepared.measurement_work),'peak_source_value_visit_bound':1})})
        with self.assertRaises(ValueError):
            validate_source_native_size_context(lane,lane,altered,source_output_count=3,read_proof=_read_common_proof)
        omitted=deepcopy(lane)
        omitted['source_native_size_review']=None
        with self.assertRaises(ValueError):
            validate_source_native_size_context(omitted,omitted,prepared,source_output_count=3,read_proof=_read_common_proof)


if __name__=='__main__':
    unittest.main()
