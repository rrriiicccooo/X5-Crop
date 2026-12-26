from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.tests.cross_fixture_support import native_coarse_fixture
from tools.tests.output_fixture_support import _enclosing_support_placement, _lane, native_output, registration
from tools.regression.common_output_validation import validate_common_h_output
from x5crop.domain import EvidenceState
from x5crop.report.read_models import typed_read_model
from x5crop.detection.photo_geometry.template_common_output import materialize_common_h_output, common_h_fit_members
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.template_output import template_direct_use_budget_assessment


class CommonEnclosingOutputContractTest(unittest.TestCase):
    def common(self, delta):
        placements = tuple(_enclosing_support_placement(support_center_px=152+i*delta) for i in range(2))
        with patch('x5crop.detection.photo_geometry.template_common_output.project_format_placement',
                   wraps=project_format_placement) as project:
            common = materialize_common_h_output(placements, ((0, 1), ()), lane=_lane(), layout='horizontal')
        self.assertIsNone(common.failure)
        self.assertEqual(project.call_count, 2)
        self.assertEqual(common.work.member_budget_evaluation_bound, 2)
        return common

    def test_common_request_keeps_each_support_member_and_replays_its_budget(self):
        common = self.common(1)
        output = common.output_footprints[0]
        self.assertTrue(output.budget_supported)
        validate_common_h_output(typed_read_model(common), expected_source_extent=output.source_extent)
        for index in range(2):
            bad = typed_read_model(common)
            bad['output_footprints'][0]['member_budgets'][index]['assessment']['edge_assessments'][2]['required_extent_px'] = 0
            with self.assertRaises(ValueError):
                validate_common_h_output(bad, expected_source_extent=output.source_extent)

    def test_individually_safe_supports_cannot_lend_native_budgets_to_common_crop(self):
        common = self.common(30)
        output = common.output_footprints[0]
        self.assertFalse(output.budget_supported)
        for p, native in zip(common.placements, output.members, strict=True):
            self.assertEqual(template_direct_use_budget_assessment(p, native).state, EvidenceState.SUPPORTED)
        bad = typed_read_model(common)
        for index, (p, native) in enumerate(zip(common.placements, output.members, strict=True)):
            budget = typed_read_model(template_direct_use_budget_assessment(p, native))
            budget['geometry_id'] = output.geometry_id
            bad['output_footprints'][0]['member_budgets'][index]['assessment'] = budget
        with self.assertRaisesRegex(ValueError, 'member budget|derived field'):
            validate_common_h_output(bad, expected_source_extent=output.source_extent)

    def test_unresolved_extra_must_fit_the_frozen_request_without_moving_it(self):
        from x5crop.detection.photo_geometry.template_guarded_phase_output import GuardedEnclosingPhaseOutput, _veto_passes

        common = self.common(1)
        windows = common.output_footprints
        for delta, expected in ((0, True), (30, False)):
            placement = _enclosing_support_placement(support_center_px=152+delta)
            proposal = native_output(placement)
            self.assertEqual(template_direct_use_budget_assessment(placement, proposal).state, EvidenceState.SUPPORTED)
            check = SimpleNamespace(placement=placement, outputs=(proposal,))
            self.assertEqual(_veto_passes(check, windows), expected)
            enclosing = SimpleNamespace(outputs=windows, groups=(SimpleNamespace(vetoes=(check,)),))
            self.assertEqual(GuardedEnclosingPhaseOutput.accepts_delivery(enclosing, windows), expected)
            self.assertFalse(GuardedEnclosingPhaseOutput.accepts_delivery(enclosing, ()))

    def test_scoped_veto_needs_distinct_unconditional_pairs_and_all_original_traces(self):
        from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
        from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence
        from x5crop.detection.photo_geometry.template_cross_output_membership import scoped_enclosing_veto_indices

        def member(key, conditional=False):
            bindings = tuple(SimpleNamespace(
                measurement_scope_id='frame', evidence=CrossEvidence.DIRECT, role_authorized=True,
                source_spanning_continuous=True, independent_support_region_count=3,
                physical_line_region=object(), trace_position_intervals_px=(1, 2, 3),
            ) for _ in range(2))
            return SimpleNamespace(boundary_use=OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR,
                measurement_scope_id='frame', bound_observation_ids=('top', key), direct_bindings=bindings,
                conditional_family_ids=('family',) if conditional else ())

        first, second, veto = member('a'), member('b'), member('c', True)
        indices = scoped_enclosing_veto_indices
        self.assertEqual(indices((first, veto, second)), (1,))
        self.assertEqual(indices((first, veto, first)), ())
        self.assertEqual(indices((first, veto, member('d', True))), ())
        for field, value in (('measurement_scope_id', 'other'), ('independent_support_region_count', 2),
                             ('role_authorized', False), ('source_spanning_continuous', False),
                             ('physical_line_region', None), ('trace_position_intervals_px', ())):
            for conditional in (False, True):
                bad = member('d', conditional)
                setattr(bad.direct_bindings[0], field, value)
                self.assertEqual(indices((first, second, veto, bad)), ())

    def test_veto_must_fit_the_unconditional_window_and_cannot_recenter_it(self):
        from x5crop.detection.photo_geometry.template_output import _common_output_footprint

        original = self.common(1)
        window = original.output_footprints[0]
        for center, supported in ((154, True), (182, False)):
            extra = _enclosing_support_placement(support_center_px=center)
            placements = (*original.placements, extra)
            output = _common_output_footprint(placements, (*window.members, native_output(extra)),
                identity_prefix="test-veto", veto_indices=(2,),
                projections=tuple(project_format_placement(p) for p in placements))
            for axis in (0, 1):
                def midpoint(row):
                    values = [p[axis] for p in row.requested_source_footprint]
                    return (min(values) + max(values)) / 2
                self.assertAlmostEqual(midpoint(output), midpoint(window))
            ys = [p[1] for p in output.requested_source_footprint]
            self.assertLessEqual(max(ys) - min(ys), output.fixed_size.maximum_height_px)
            self.assertNotEqual(output.mandatory_source_footprint, window.mandatory_source_footprint)
            self.assertEqual(len(output.member_budgets), 3)
            self.assertEqual(output.budget_supported, supported)
            for invalid in ((2, 2), (1, 2), (True,), (-1,), (3,)):
                with self.assertRaises(ValueError):
                    replace(output, enclosing_veto_indices=invalid)

    def test_position_uncertainty_is_not_counted_again_as_alignment_padding(self):
        from x5crop.detection.photo_geometry.template_output import common_h_output_footprint
        p = _enclosing_support_placement(support_position_uncertainty_px=2)
        native = native_output(p)
        common = common_h_output_footprint((p,), (native,), projections=(project_format_placement(p),))
        self.assertEqual(
            common.member_budgets[0].assessment.edge_assessments,
            template_direct_use_budget_assessment(p, native).edge_assessments,
        )

    def test_forged_narrow_center_interval_is_rejected_before_budget_replay(self):
        common = self.common(1)
        bad = typed_read_model(common)
        center = bad['placements'][0]['enclosing_support_aperture_authority']
        self.assertEqual(center['state'], 'unavailable')
        from x5crop.detection.photo_geometry.template_enclosing_support_aperture import derive_enclosing_support_aperture_authority
        bad['placements'][0]['enclosing_support_aperture_authority'] = typed_read_model(
            derive_enclosing_support_aperture_authority(common.placements[0].cross_fit))
        with self.assertRaisesRegex(ValueError, 'center authority'):
            validate_common_h_output(bad, expected_source_extent=common.output_footprints[0].source_extent)

    def test_all_support_members_and_canonical_permission_are_required(self):
        _, _, cross, *_ = native_coarse_fixture()
        self.assertEqual(tuple(f.direct_bindings for f in cross.enclosing_support_fits), cross.support_pair_bindings)
        from x5crop.detection.photo_geometry.template_cross_model import CrossFitStatus, CrossFailureKind
        cross = replace(cross, status=CrossFitStatus.UNRESOLVED, winner_basis=None,
            failure_kind=CrossFailureKind.DIRECT_ROLE_AUTHORITY_UNAVAILABLE, reason='unresolved support set',
            support_output_eligible=True)
        self.assertEqual(common_h_fit_members(cross, registration())[0], cross.enclosing_support_fits)
        with self.assertRaisesRegex(ValueError, 'complete support ledger'):
            replace(cross, enclosing_support_fits=cross.enclosing_support_fits[:1])
        self.assertIsNone(common_h_fit_members(cross, replace(registration(), local_refinement_scope_count=1)))
        self.assertIsNone(common_h_fit_members(replace(cross, support_output_eligible=False), registration()))


if __name__ == '__main__':
    unittest.main()
