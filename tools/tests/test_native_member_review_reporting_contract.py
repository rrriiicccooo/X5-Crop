"""Review references retain native windows without borrowing Common budgets."""

from copy import deepcopy
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.regression.gold_analysis import (
    COMPARATOR_SOURCE_PATHS, RETAINED_PLACEMENT_SCOPE,
    _retained_placement_gold_labels, _retained_placement_summary,
)
from tools.regression.native_member_review_validation import (
    validate_native_member_review, validate_native_member_review_context,
)
from tools.regression.placement_ranking import _examples
from tools.regression.report_validation import _read_common_proof
from tools.tests.output_fixture_support import (
    _authority, _case, _lane, _placement, translated_h,
)
from tools.tests.template_runtime_test_support import retained_proposal_fixture
from tools.tests.test_debug_analysis_contract import _fixture as _report_fixture
from tools.tests.test_gold_accuracy_contract import _directional_geometry
from tools.tests.test_photo_frame_output_replay_contract import _fixture as _prepared_fixture
from tools.tests.test_source_native_size_gold_labels_contract import _source_review
from tools.tests.test_source_native_size_reporting_contract import _ReadView
from x5crop.domain import EvidenceState
from x5crop.detection.photo_geometry.native_member_review import (
    NativeMemberReviewFailure, NativeMemberReviewPortfolio, build_native_member_review,
    build_native_member_review_from_parents,
    evaluate_native_member_reviews, native_member_review_outputs, native_member_review_plan,
)
from x5crop.detection.photo_geometry.template_common_output import CommonHOutput, materialize_common_h_output
from x5crop.detection.photo_geometry.template_placement import FormatPlacement
from x5crop.report.development import development_report_facts
from x5crop.report.read_models import typed_read_model
from x5crop.report.summary import _photo_geometry_facts, photo_geometry_summary
from x5crop.run_local_identity import source_identity_scope


def _upstream_authority(common):
    # Common membership/physical authority is verified by its existing owner.
    # These tests exercise only the downstream retention consumer, supplying
    # a strict typed upstream authority with the unchanged member identities.
    original = _authority(_case())
    count = len(common.placements)
    return replace(original, placement_id=common.placement_id,
        member_placement_ids=tuple(item.placement_id for item in common.placements),
        aperture_aspect_ratio_authorities=(original.aperture_aspect_ratio_authorities[0],) * count,
        direct_role_aperture_domain_authorities=(None,) * count,
        enclosing_support_competitions=(original.enclosing_support_competitions[0],) * count,
        enclosing_support_aperture_authorities=tuple(
            item.enclosing_support_aperture_authority for item in common.placements))


@lru_cache(maxsize=1)
def _ordinary_fixture():
    with source_identity_scope():
        first = _placement()
        second = translated_h(first, 30)
        common = materialize_common_h_output((first, second), ((0, 1), ()),
            lane=_lane(), layout='horizontal')
        authority = _upstream_authority(common)
    if common.failure is not None or all(output.budget_supported for output in common.output_footprints):
        raise AssertionError('synthetic competition did not exceed its shared fixed window')
    proposal = retained_proposal_fixture('native-review:old-primary', generated=False)
    occupied = (proposal.placement_id,)
    plan = native_member_review_plan(common, prior_retained_proposal_count=2,
        prior_source_value_visit_bound=0, prior_peak_temporary_bytes=0,
        occupied_placement_ids=occupied)
    portfolio = evaluate_native_member_reviews(common, plan, occupied_placement_ids=occupied)
    if portfolio.failure is not None or len(portfolio.reviews) != 2:
        raise AssertionError('synthetic whole-request members were not retained together')
    lane = {'lane_id': common.lane_id, 'common_h_output': typed_read_model(common),
        'initial_cross_source_input': None, 'initial_cross_source_input_work_bound': 0,
        'primary_output_qualification': None, 'primary_output_qualification_work': None,
        'common_h_authority': typed_read_model(authority), 'native_member_review': typed_read_model(portfolio),
        'placement_proposal': typed_read_model(proposal), 'alternative_placement_proposals': [],
        'independent_phase_review': None, 'source_native_size_review': None, 'fixed_window_center_review': None,
        'global_common_size_recovery': None, 'photo_frame_cross_attempt': None,
        'photo_frame_output_work': None, 'photo_frame_registration_stage': None,
        'selected_placement_id': None, 'peak_temporary_bytes': portfolio.peak_temporary_bytes}
    return lane, common, portfolio


def _validate(lane):
    _, common, _ = _ordinary_fixture()
    return validate_native_member_review(lane, source_output_count=1,
        expected_source_extent=common.output_footprints[0].source_extent, read_proof=_read_common_proof)


def _gold(common):
    native = common.output_footprints[0].members[0]
    polygon = typed_read_model(native.required_source_footprint)
    geometry = _directional_geometry(deepcopy(polygon))
    geometry['coordinate_system']['canonical_extent'] = typed_read_model(native.source_extent)
    geometry['boundary_pool'] = [
        {'line_id': 'B001', 'review_basis': 'directly_visible', 'points_raw': [polygon[0], polygon[3]]},
        {'line_id': 'B002', 'review_basis': 'directly_visible', 'points_raw': [polygon[1], polygon[2]]},
    ]
    return {'sample_id': 'synthetic-native-member-review', 'count': 1,
        'format_id': '120-66', 'confirmed_geometry': geometry}


def _analysis(labels):
    return {'sample_id': 'synthetic-native-member-review', 'source_sha256': 'a' * 64,
        'cohort_role': 'nominal', 'count': 1, 'retained_placement_scope': RETAINED_PLACEMENT_SCOPE,
        'retained_placement_gold_labels': labels, 'decision_status': 'needs_review',
        'placement_failure_gap': 'direct_use_budget_exhausted',
        'phase_failure_kind': None, 'cross_failure_kind': None}


@lru_cache(maxsize=1)
def _development_fixture():
    case = _prepared_fixture()
    parent = _source_review(expanded_parent=True).parent_placement
    second = replace(parent, placement_id='native-review:second-complete-parent')
    with source_identity_scope(reserved_ids=(parent.placement_id, second.placement_id,
            parent.source_scan_geometry.geometry_id)):
        common = materialize_common_h_output((parent, second), ((0, 1), ()),
            lane=case.prepared.lane, layout='horizontal')
        authority = _upstream_authority(common)
    original = SimpleNamespace(common_h_output=common,
        placement_competition=SimpleNamespace(common_h_authority=authority, placements=(parent,)), prepared=case.prepared,
        placement_proposal=SimpleNamespace(placement_id=parent.placement_id),
        alternative_placement_proposals=(), independent_phase_review=None, source_native_size_review=None,
        global_common_size_recovery=None, photo_frame_cross=None, photo_frame_output_attempt=None)
    portfolio = build_native_member_review(original, source_output_count=3)
    if portfolio is None:
        raise AssertionError('synthetic failed complete window did not enter the Review consumer')
    lane = {'lane_id': common.lane_id, 'common_h_output': typed_read_model(common),
        'initial_cross_source_input': None, 'initial_cross_source_input_work_bound': 0,
        'primary_output_qualification': None, 'primary_output_qualification_work': None,
        'common_h_authority': typed_read_model(authority), 'native_member_review': typed_read_model(portfolio),
        'placement_proposal': {'placement_id': original.placement_proposal.placement_id},
        'placement_competition': {'placements': typed_read_model((parent,))},
        'alternative_placement_proposals': [], 'independent_phase_review': None,
        'source_native_size_review': None, 'global_common_size_recovery': None, 'fixed_window_center_review': None,
        'photo_frame_cross_attempt': None, 'photo_frame_output_work': None,
        'photo_frame_registration_stage': None, 'selected_placement_id': None,
        'peak_temporary_bytes': portfolio.peak_temporary_bytes}
    return lane, case.prepared


class NativeMemberReviewReportingContractTest(unittest.TestCase):
    def test_completed_parent_handoff_does_not_consume_unfinished_lane_review_fields(self):
        lane, prepared = _development_fixture()
        common = _read_common_proof(lane['common_h_output'], CommonHOutput)
        parent = _read_common_proof(lane['placement_competition']['placements'][0], FormatPlacement)
        context = dict(prepared=prepared, common_h_output=common,
            placement_competition=SimpleNamespace(placements=(parent,),
                common_h_authority=_upstream_authority(common)),
            placement_proposal=SimpleNamespace(placement_id=parent.placement_id),
            alternative_placement_proposals=(), global_common_size_recovery=None,
            photo_frame_cross=None, photo_frame_output_attempt=None)
        unfinished = SimpleNamespace(**context)
        completed = SimpleNamespace(**context, independent_phase_review=None, source_native_size_review=None)
        expected = build_native_member_review(completed, source_output_count=3)
        self.assertEqual(build_native_member_review_from_parents(unfinished, source_output_count=3,
            independent=None, sized=None), expected)
        completed.placement_competition.common_phase_output = object()
        both = build_native_member_review(completed, source_output_count=3)
        self.assertEqual(both.work.plan.prior_retained_proposal_count, 3)
        self.assertEqual(expected.work.plan.prior_retained_proposal_count, 2)

    def test_post_gate_materializes_only_the_initial_and_final_typed_lane(self):
        from x5crop.detection.photo_geometry.template_runtime_model import TemplateLaneReconstruction
        original = TemplateLaneReconstruction.__post_init__
        validated = []
        def validate(lane):
            original(lane)
            validated.append(lane)
        with TemporaryDirectory() as temporary, patch.object(TemplateLaneReconstruction, '__post_init__', validate):
            _, _, _, detection = _report_fixture(Path(temporary))
        lanes = detection.candidate.geometry.lane_reconstructions
        self.assertEqual(len(validated), 2 * len(lanes))
        self.assertTrue(all(any(item is lane for item in validated) for lane in lanes))

    def test_new_replay_owner_is_bound_by_the_comparator_source_manifest(self):
        self.assertIn('tools/regression/native_member_review_validation.py', COMPARATOR_SOURCE_PATHS)

    def test_reader_reuses_original_complete_outputs_and_checks_own_budgets(self):
        lane, common, original = _ordinary_fixture()
        before = deepcopy(lane)
        with patch('x5crop.detection.photo_geometry.template_common_output.project_format_placement') as project:
            decoded = _validate(lane)
        project.assert_not_called()
        self.assertEqual(decoded, original)
        self.assertEqual(lane, before)
        self.assertEqual(decoded.scope, 'review_only')
        for reference in decoded.reviews:
            outputs = native_member_review_outputs(common, reference)
            self.assertEqual(len(outputs), 1)
            self.assertIs(outputs[0], common.output_footprints[0].members[reference.member_index])
            self.assertTrue(all(item.state == EvidenceState.SUPPORTED
                for item in reference.direct_use_budget_assessments))
        self.assertFalse(common.output_footprints[0].budget_supported)

    def test_missing_or_reordered_member_and_wrong_reference_are_rejected(self):
        lane, _, _ = _ordinary_fixture()
        for mutation in ('missing_field', 'omitted_view', 'member', 'order', 'slot', 'geometry'):
            changed = deepcopy(lane)
            raw = changed['native_member_review']
            if mutation == 'missing_field':
                del changed['native_member_review']
            elif mutation == 'omitted_view':
                changed['native_member_review'] = None
            elif mutation == 'member':
                raw['reviews'].pop()
                raw['work']['eligible_member_count'] = 1
                raw['work']['budget_evaluation_count'] = 1
            elif mutation == 'order':
                raw['reviews'].reverse()
            elif mutation == 'slot':
                raw['reviews'][0]['output_member_indices'][0] = 1
            else:
                raw['reviews'][0]['output_geometry_ids'][0] = 'borrowed-native-geometry'
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                _validate(changed)

    def test_own_budget_cannot_be_changed_or_replaced_by_common_window_budget(self):
        lane, _, _ = _ordinary_fixture()
        for mutation in ('number', 'common_budget'):
            changed = deepcopy(lane)
            reference = changed['native_member_review']['reviews'][0]
            own = reference['direct_use_budget_assessments'][0]
            if mutation == 'number':
                own['edge_assessments'][0]['required_extent_px'] += 0.01
            else:
                common_budget = deepcopy(changed['common_h_output']['output_footprints'][0]['member_budgets'][0]['assessment'])
                common_budget['geometry_id'] = own['geometry_id']
                reference['direct_use_budget_assessments'][0] = common_budget
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                _validate(changed)

    def test_scope_scalar_types_original_limits_and_old_occupancy_are_strict(self):
        lane, _, _ = _ordinary_fixture()
        for mutation in ('scope', 'bool', 'maximum', 'occupancy', 'visit_charge', 'retained_charge'):
            changed = deepcopy(lane)
            raw = changed['native_member_review']
            if mutation == 'scope':
                raw['scope'] = 'automatic_output'
            elif mutation == 'bool':
                raw['reviews'][0]['member_index'] = False
            elif mutation == 'maximum':
                raw['work']['plan']['maximum_source_value_visits'] += 1
            elif mutation == 'occupancy':
                raw['work']['plan']['prior_retained_proposal_count'] += 1
            elif mutation == 'visit_charge':
                raw['work']['charged_value_visit_bound'] -= 1
            else:
                raw['work']['plan']['retained_byte_bound'] -= 1
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                _validate(changed)

    def test_common_admission_summaries_are_recomputed_from_original_members(self):
        lane, _, _ = _ordinary_fixture()
        for field in ('budget_supported', 'native_output_retained_byte_bound'):
            changed = deepcopy(lane)
            parent = changed['common_h_output']
            parent[field] = not parent[field] if field == 'budget_supported' else parent[field] + 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                _validate(changed)

    def test_review_cannot_be_selected_or_claim_incomplete_source_count(self):
        lane, common, portfolio = _ordinary_fixture()
        changed = deepcopy(lane)
        changed['selected_placement_id'] = portfolio.reviews[0].placement_id
        with self.assertRaisesRegex(ValueError, 'automatic output authority'):
            _validate(changed)
        with self.assertRaises(ValueError):
            validate_native_member_review(lane, source_output_count=2,
                expected_source_extent=common.output_footprints[0].source_extent, read_proof=_read_common_proof)

    def test_capacity_refusal_keeps_whole_new_view_empty_and_scan_work(self):
        _, common, portfolio = _ordinary_fixture()
        plan = replace(portfolio.work.plan, prior_retained_proposal_count=34)
        refused = evaluate_native_member_reviews(common, plan, occupied_placement_ids=())
        self.assertEqual(refused.failure_kind, NativeMemberReviewFailure.CAPACITY_EXCEEDED)
        self.assertEqual(refused.reviews, ())
        self.assertEqual(refused.work.eligible_member_count, 2)
        self.assertEqual(refused.work.budget_evaluation_count, 0)
        self.assertGreater(refused.work.charged_value_visit_bound, 0)
        self.assertEqual(_read_common_proof(typed_read_model(refused), NativeMemberReviewPortfolio), refused)

    def test_development_replay_binds_original_visits_and_requires_ordinary_equality(self):
        lane, prepared = _development_fixture()
        references = lane['native_member_review']['reviews']
        self.assertTrue(references)
        self.assertTrue(any(assessment['state'] == 'contradicted'
            for reference in references for assessment in reference['direct_use_budget_assessments']))
        validate_native_member_review_context(lane, lane, prepared,
            source_output_count=3, read_proof=_read_common_proof)
        changed_prepared = SimpleNamespace(**{**vars(prepared), 'measurement_work': replace(
            prepared.measurement_work, source_width_chain_value_visit_bound=
                prepared.measurement_work.source_width_chain_value_visit_bound + 1)})
        with self.assertRaises(ValueError):
            validate_native_member_review_context(lane, lane, changed_prepared,
                source_output_count=3, read_proof=_read_common_proof)
        changed = deepcopy(lane)
        changed['native_member_review'] = None
        with self.assertRaises(ValueError):
            validate_native_member_review_context(changed, lane, prepared,
                source_output_count=3, read_proof=_read_common_proof)

    def test_gold_consumes_only_explicit_review_references_and_own_budget_records(self):
        from x5crop.detection.photo_geometry.direct_composition import compose_source
        lane, common, portfolio = _ordinary_fixture()
        gold = _gold(common)
        labels = _retained_placement_gold_labels(gold, lane)
        self.assertEqual([item['role'] for item in labels],
            ['primary', 'native_member_review', 'native_member_review', 'common_output'])
        for reference, label in zip(portfolio.reviews, labels[1:-1], strict=True):
            plan = compose_source(native_member_review_outputs(common, reference))
            self.assertEqual(label['output_footprints'], typed_read_model(plan.windows))
            self.assertEqual(label['direct_use_budget_assessments'], typed_read_model(reference.direct_use_budget_assessments))
            self.assertEqual(label['budget_state'], 'passed')
            self.assertIsNone(label['acceptability_features'])
        self.assertEqual(labels[-1]['budget_state'], 'failed')
        self.assertEqual(_examples((_analysis(labels),)), ())
        _retained_placement_summary((_analysis(labels),))
        omitted = deepcopy(lane)
        omitted['native_member_review'] = None
        self.assertEqual([item['role'] for item in _retained_placement_gold_labels(gold, omitted)],
            ['primary', 'common_output'])

    def test_gold_total_capacity_and_derived_role_order_remain_enforced(self):
        lane, common, _ = _ordinary_fixture()
        labels = _retained_placement_gold_labels(_gold(common), lane)
        reordered = [labels[0], labels[-1], *labels[1:-1]]
        with self.assertRaisesRegex(ValueError, 'identities'):
            _retained_placement_summary((_analysis(reordered),))
        excessive = deepcopy(labels)
        while len(excessive) < 36:
            extra = deepcopy(labels[1])
            extra['placement_id'] = f'native-review:excessive:{len(excessive)}'
            excessive.insert(-1, extra)
        with self.assertRaisesRegex(ValueError, 'identities'):
            _retained_placement_summary((_analysis(excessive),))

    def test_ordinary_and_development_keep_the_same_optional_reference_record(self):
        _, _, portfolio = _ordinary_fixture()
        with TemporaryDirectory() as temporary:
            _configuration, _profile, workspace, detection = _report_fixture(Path(temporary))
        for value in (None, portfolio):
            lane, = detection.candidate.geometry.lane_reconstructions
            geometry = _ReadView(detection.candidate.geometry,
                lane_reconstructions=(_ReadView(lane, native_member_review=value),))
            changed = _ReadView(detection, candidate=_ReadView(detection.candidate, geometry=geometry))
            raw = _photo_geometry_facts(changed)['lanes'][0]
            ordinary = photo_geometry_summary(changed)['lanes'][0]
            development = development_report_facts(changed, workspace)['lanes'][0]
            self.assertIs(raw['native_member_review'], value)
            self.assertEqual(ordinary['native_member_review'], typed_read_model(value))
            self.assertEqual(development['native_member_review'], ordinary['native_member_review'])


if __name__ == '__main__':
    unittest.main()
