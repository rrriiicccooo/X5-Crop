"""Current output reports retain own evidence without creating authority."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from tools.regression.current_output_validation import (
    read_current_output_records, validate_current_output_context, validate_current_output_geometry,
)
from tools.regression.report_validation import _read_common_proof
from tools.tests.test_current_output_qualification_contract import _prepared_lane
from tools.tests.test_output_qualification_contract import _all_native_fixture, _mixed_native_grid_fixture
from x5crop.detection.photo_geometry.source_geometry import SourceGeometryReconciliation
from x5crop.detection.photo_geometry.template_current_output import CurrentOutputQualification, qualify_current_primary
from x5crop.report.read_models import typed_read_model

SOURCE_ID = 'fixture-source'


def _report_lane(prepared, proposal, qualification):
    cross = prepared.cross_competition
    best = cross.best
    phase = prepared.phase_competition
    capture = prepared.initial_cross_source_input
    return {
        'lane_id': prepared.lane.domain.lane_id,
        'source_scan_geometry': typed_read_model(prepared.source_scan_geometry),
        'initial_cross_source_input': typed_read_model(capture),
        'initial_cross_source_input_work_bound': prepared.initial_cross_source_input_work_bound,
        'primary_output_qualification': typed_read_model(qualification),
        'primary_output_qualification_work': typed_read_model(qualification.work),
        'placement_proposal': {
            'placement_id': proposal.placement_id,
            'output_footprints': typed_read_model(proposal.output_footprints),
            'direct_use_budget_assessments': typed_read_model(proposal.direct_use_budget_assessments)},
        'selected_placement_id': proposal.placement_id,
        'common_h_output': None,
        'peak_temporary_bytes': 1_000_000,
        'source_frame_width_authority': typed_read_model(prepared.source_frame_width_authority),
        'retained_adjacency_assessments': typed_read_model(phase.retained_adjacency_assessments),
        'template_alignment': {name: typed_read_model(getattr(phase, name)) for name in (
            'global_lattice_authority', 'calibrated_nominal_grid_evidence',
            'adjacency_observation_coverage', 'adjacency_continuity_observations',
            'direct_role_binding_authority', 'outer_frame_observation_authority')},
        'cross_status': cross.status.value,
        'cross_failure_kind': None if cross.failure_kind is None else cross.failure_kind.value,
        'aperture_aspect_ratio_authority': typed_read_model(cross.aperture_aspect_ratio_authority),
        'cross_longitudinal_projection_authority': typed_read_model(best.longitudinal_projection_authority),
        'cross_line_projection_basis': best.line_projection_basis.value,
        'cross_height_projection_basis': best.height_projection_basis.value,
        'cross_height_inference_basis': None if best.height_inference_basis is None else best.height_inference_basis.value,
        'cross_direct_support_regions': [
            {'observation_id': str(binding.observation_id), 'role': binding.role.value,
             'independent_support_region_count': binding.independent_support_region_count,
             'photo_domain_support': typed_read_model(binding.photo_domain_support)}
            for binding in best.direct_bindings],
    }


class CurrentOutputReportingContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = _all_native_fixture()
        cls.prepared, cls.proposal, placement, cls.reconciliation = _prepared_lane(cls.fixture)
        cls.qualification = qualify_current_primary(cls.prepared, cls.proposal, placement,
            cls.reconciliation, available_temporary_bytes=1_000_000)
        cls.lane = _report_lane(cls.prepared, cls.proposal, cls.qualification)

    def test_frozen_evidence_roundtrip_does_not_run_native_grid_lp(self):
        raw = typed_read_model(self.qualification)
        self.assertNotIn('_prepared_parent', raw)
        with patch('x5crop.detection.photo_geometry.template_native_grid_association.linprog',
                   side_effect=AssertionError('report reading must not solve native/Grid again')):
            self.assertEqual(_read_common_proof(raw, CurrentOutputQualification), self.qualification)
            validate_current_output_geometry(self.lane, reconciliation=self.reconciliation,
                output_authority_supported=True, source_id=SOURCE_ID, read_proof=_read_common_proof)

    def test_derived_qualification_and_work_cannot_be_relabelled(self):
        for path in (('geometry_state',), ('work', 'work_units'),
                     ('evidence', 'check', 'geometry_supported')):
            raw = typed_read_model(self.qualification)
            parent = raw
            for field in path[:-1]:
                parent = parent[field]
            value = parent[path[-1]]
            parent[path[-1]] = ('unavailable' if isinstance(value, str)
                else not value if isinstance(value, bool) else value-1)
            with self.subTest(path=path), self.assertRaises(ValueError):
                _read_common_proof(raw, CurrentOutputQualification)

    def test_same_native_grid_fingerprint_cannot_hide_an_invented_interval(self):
        fixture = _mixed_native_grid_fixture()
        prepared, proposal, placement, reconciliation = _prepared_lane(fixture)
        qualification = qualify_current_primary(prepared, proposal, placement, reconciliation,
            available_temporary_bytes=1_000_000)
        lane = _report_lane(prepared, proposal, qualification)
        validate_current_output_geometry(lane, reconciliation=reconciliation,
            output_authority_supported=True, source_id=SOURCE_ID, read_proof=_read_common_proof)
        proof = lane['primary_output_qualification']['evidence']['native_grid']
        fact = next(item for item in proof['facts'] if item['signed_gap_interval_px'] is not None)
        fact['signed_gap_interval_px'] = {
            'minimum': fact['signed_gap_interval_px']['minimum'],
            'maximum': fact['signed_gap_interval_px']['maximum'] + 1.0}
        # Input fingerprint and the Supported label are unchanged. The
        # mathematical verifier must still reject this invented bound.
        _read_common_proof(lane['primary_output_qualification'], CurrentOutputQualification)
        with self.assertRaisesRegex(ValueError, 'native/Grid bounds'):
            validate_current_output_geometry(lane, reconciliation=reconciliation,
                output_authority_supported=True, source_id=SOURCE_ID, read_proof=_read_common_proof)

    def test_ordinary_report_cannot_borrow_a_different_source_or_output(self):
        other_parent = SourceGeometryReconciliation(('other-lane',),
            self.reconciliation.source_geometries)
        with self.assertRaisesRegex(ValueError, 'produced source'):
            validate_current_output_geometry(self.lane, reconciliation=other_parent,
                output_authority_supported=True, source_id=SOURCE_ID, read_proof=_read_common_proof)
        raw = deepcopy(self.lane)
        raw['placement_proposal']['output_footprints'][0]['geometry_id'] = 'foreign-output'
        with self.assertRaisesRegex(ValueError, 'different proposal'):
            validate_current_output_geometry(raw, reconciliation=self.reconciliation,
                output_authority_supported=True, source_id=SOURCE_ID, read_proof=_read_common_proof)

    def test_own_work_and_development_copy_must_match(self):
        raw = deepcopy(self.lane)
        raw['primary_output_qualification_work']['maximum_work_units'] -= 1
        with self.assertRaisesRegex(ValueError, 'own paid work'):
            read_current_output_records(raw, read_proof=_read_common_proof)
        development = {key: self.lane[key] for key in ('initial_cross_source_input',
            'initial_cross_source_input_work_bound', 'primary_output_qualification')}
        development['work'] = {'primary_output_qualification_work': None}
        with self.assertRaisesRegex(ValueError, 'complete work receipt'):
            validate_current_output_context(development, self.lane, None, layout="horizontal",
                                            read_proof=_read_common_proof, source_id=SOURCE_ID)

    def test_unavailable_provisional_output_remains_review_only(self):
        prepared, proposal, placement, reconciliation = _prepared_lane(self.fixture, initial_input=None)
        qualification = qualify_current_primary(prepared, proposal, placement, reconciliation,
            available_temporary_bytes=1_000_000)
        lane = _report_lane(prepared, proposal, qualification)
        validate_current_output_geometry(lane, reconciliation=reconciliation,
            output_authority_supported=False, source_id=SOURCE_ID, read_proof=_read_common_proof)
        with self.assertRaisesRegex(ValueError, 'independently qualified geometry'):
            validate_current_output_geometry(lane, reconciliation=reconciliation,
                output_authority_supported=True, source_id=SOURCE_ID, read_proof=_read_common_proof)
