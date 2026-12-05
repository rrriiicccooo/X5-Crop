"""Projection receipts must be checked independently of reported counters."""

from dataclasses import replace
import unittest

from tools.tests import test_cross_projection_work_contract as fixtures
from tools.regression.peak_source_validation import (
    validate_native_position_projection_work, validate_ordinary_peak_associations,
)
from tools.regression.report_validation import _read_common_proof
from x5crop.domain import WorkspaceExtent
from x5crop.detection.photo_geometry.template_registration import RegisteredCrossEvidence
from x5crop.report.read_models import typed_read_model


def _validate(value):
    validate_native_position_projection_work(value.work_receipt,
        observations=value.observations,bindings=(*value.top_bindings,*value.bottom_bindings),
        local_scopes=value.local_refinement_scopes)


class CrossProjectionReportWorkContractTest(unittest.TestCase):
    def test_ordinary_base_counter_is_checked_without_development_or_complete_proof(self):
        base = fixtures.CrossProjectionWorkContractTest._initial_registration(joint=True)
        def record(value):
            return {'measurement':{'source_id':'source'},'development':None,
                'photo_geometry':{'lanes':[{'lane_id':'lane','coarse_native_associations':[],
                    'native_continuity':{},'base_cross_registration':typed_read_model(value),
                    'coherent_cross_role_work':typed_read_model(value.coherent_role_work)}]}}
        validate_ordinary_peak_associations(record(base),read_proof=_read_common_proof,
            source_extent=WorkspaceExtent(200,200))
        for field in ('native_position_projection_count','native_position_projection_vertex_count'):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError,'projection work omitted'):
                validate_ordinary_peak_associations(record(replace(base,**{field:0})),
                    read_proof=_read_common_proof,source_extent=WorkspaceExtent(200,200))

    def test_failed_local_scope_is_counted_even_without_a_retained_observation(self):
        fixture = fixtures.CrossProjectionWorkContractTest
        measured, scope = fixture._local_scope(conflicting_direction=True)
        base = RegisteredCrossEvidence(top_bindings=(scope.anchor,),bottom_bindings=(),
            observations=(),fit_attempt_count=0)
        value = fixture._run_local(base,measured,scope)
        _validate(value)
        self.assertFalse(value.observations)
        with self.assertRaisesRegex(ValueError,'projection work omitted'):
            _validate(replace(value,native_position_projection_count=0))

    def test_same_id_in_two_local_scopes_still_requires_two_projection_charges(self):
        fixture = fixtures.CrossProjectionWorkContractTest
        measured, scope = fixture._local_scope(conflicting_direction=False)
        base = RegisteredCrossEvidence(top_bindings=(scope.anchor,),bottom_bindings=(),
            observations=(),fit_attempt_count=0)
        first = fixture._run_local(base,measured,scope)
        second = fixture._run_local(first,measured,scope)
        _validate(second)
        self.assertEqual(len(second.observations),1)
        self.assertEqual(len(second.local_refinement_scopes),2)
        with self.assertRaisesRegex(ValueError,'projection work omitted'):
            _validate(replace(second,native_position_projection_count=first.native_position_projection_count,
                native_position_projection_vertex_count=first.native_position_projection_vertex_count))
