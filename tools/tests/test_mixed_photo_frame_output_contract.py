"""Typed contracts for mixed aperture/enclosing Frame output ledgers.

These cases use the existing synthetic output and native-photo ledgers.  They
do not read TIFFs or goldens, and the coarse support fit remains coarse-only
(``measurement_scope_id is None``) throughout the Frame projection.
"""

from __future__ import annotations

from dataclasses import replace
import unittest

from tools.regression.photo_frame_output_validation import validate_photo_frame_output_replay
from tools.tests.cross_fixture_support import native_coarse_fixture
from tools.tests.measurement_fixture_support import _broad_point
from tools.tests.output_fixture_support import (
    _enclosing_support_placement,
    _lane,
    _placement,
    native_output,
    registration,
)
from tools.tests.test_photo_frame_output_replay_contract import _fixture, _produce
from x5crop.domain import EvidenceState, FiniteInterval
from x5crop.detection.photo_geometry.coarse_enclosing_model import (
    CoarseEnclosingSideFact,
    CoarseSupportSide,
)
from x5crop.detection.photo_geometry.measurement_model import MaterialBackgroundSide
from x5crop.detection.photo_geometry.model import BoundaryAxis, QueryPurpose
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_common_output import (
    common_h_fit_members,
    common_member_center_authority,
    materialize_common_h_output,
)
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossFailureKind,
    CrossFitStatus,
)
from x5crop.detection.photo_geometry.template_coarse_sides import register_coarse_side_facts
from x5crop.detection.photo_geometry.template_cross import fit_template_cross
from x5crop.detection.photo_geometry.template_placement import compose_format_placement
from x5crop.detection.photo_geometry.template_output import (
    common_h_output_footprint,
    common_phase_output_footprint,
    template_direct_use_budget_assessment,
)
from x5crop.run_local_identity import source_identity_scope


def _coherent_mixed_frame_case(*,warm=0):
    """Build a mixed batch from one coherent, registered coarse pair.

    The alternate top supplies a real AP competition.  The two coarse side
    facts share one query, raw trace lattice, source provenance, and reference
    trace; the production coarse registrar and Cross fitter derive the EN
    support and all parent eligibility fields.  No Cross DTO is hand-filled.
    """

    case = _fixture(alternate_top=4.0, bridge=(60, 70))
    original = case.prepared.cross_input
    coarse_traces = tuple(range(30, 391, 10))
    ownership = FiniteInterval(0.0, 199.0)
    query = replace(
        case.prepared.measurement_sets[0].query,
        query_id="photo:replay:coarse:pair:query",
        purpose=QueryPurpose.COARSE_STRIP_SHORT,
        trace_positions_px=coarse_traces,
        search_intervals_px=(ownership,) * len(coarse_traces),
        transition_ownership_intervals_px=(ownership,) * len(coarse_traces),
    )
    top_observations = tuple(
        _broad_point(
            coarse_traces,
            index,
            4.0,
            identity=f"coarse:top:{index}",
            query_id=query.query_id,
            background=MaterialBackgroundSide.LEFT,
        ).transition
        for index in range(len(coarse_traces))
    )
    bottom_observations = tuple(
        _broad_point(
            coarse_traces,
            index,
            66.0,
            identity=f"coarse:bottom:{index}",
            query_id=query.query_id,
            background=MaterialBackgroundSide.RIGHT,
        ).transition
        for index in range(len(coarse_traces))
    )
    top_facts = CoarseEnclosingSideFact(
        query, CoarseSupportSide.MINIMUM, top_observations, 70.0
    )
    bottom_facts = CoarseEnclosingSideFact(
        query, CoarseSupportSide.MAXIMUM, bottom_observations, 70.0
    )
    with source_identity_scope():
        top_bindings, bottom_bindings, coarse_work = register_coarse_side_facts(
            (top_facts, bottom_facts), remaining_bound=4096
        )
        if len(top_bindings) != 1 or len(bottom_bindings) != 1:
            raise AssertionError("coherent synthetic coarse pair was not registered")
        cross_input = replace(
            original,
            top_bindings=(*original.top_bindings, *top_bindings),
            bottom_bindings=(*original.bottom_bindings, *bottom_bindings),
            fitted_observation_count=(
                len(original.top_bindings) + len(original.bottom_bindings) + 2
            ),
            coarse_side_registration=coarse_work,
        )
        cross = fit_template_cross(cross_input)
        if cross.best is None:
            raise AssertionError("coherent mixed parent Cross has no canonical best")
        case.outer = compose_format_placement(
            lane_id=case.prepared.lane.domain.lane_id,
            frame_spec=case.source.frame_spec,
            source_scan_geometry=case.source,
            sequence_fit=case.prepared.phase_competition.best,
            global_lattice_authority=None,
            cross_fit=cross.best,
            width_axis=BoundaryAxis.X,
            height_axis=BoundaryAxis.Y,
            width_authority_px=case.prepared.width_authority_px,
            height_authority_px=case.prepared.height_authority_px,
        )
    case.prepared.cross_input = cross_input
    case.prepared.cross_competition = cross
    case.prepared.top_cross_bindings = cross_input.top_bindings
    case.prepared.bottom_cross_bindings = cross_input.bottom_bindings

    batch, attempt = _produce(case, warm=warm)
    if not batch.complete or attempt is None or attempt.common_output is None:
        raise AssertionError(
            (batch.failure_kind, None if attempt is None else attempt.failure)
        )
    return case, batch, batch.assessments[0], attempt


class MixedPhotoFrameOutputContractTest(unittest.TestCase):
    def test_complete_mixed_parent_replays_with_unrelated_allocator_work(self):
        for warm in (0,1,7):
            with self.subTest(warm=warm):
                case,batch,_,attempt=_coherent_mixed_frame_case(warm=warm)
                validate_photo_frame_output_replay(case.prepared,batch,attempt,
                    source_geometry=case.source,source_output_count=3,
                    layout='horizontal',outer_placement=case.outer)
                self.assertTrue(batch.complete)
                self.assertEqual(len(attempt.common_output.placements),13)

    def test_common_mixed_window_keeps_member_semantics_and_worst_budget(self):
        aperture = _placement()
        enclosing = _enclosing_support_placement()
        native = (native_output(aperture), native_output(enclosing))

        common = common_h_output_footprint((aperture, enclosing), native)
        self.assertEqual(common.boundary_use, OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR)
        self.assertEqual(
            tuple(member.envelope.boundary_use for member in common.members),
            (OutputBoundaryUse.APERTURE_PAIR, OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR),
        )
        self.assertEqual(
            tuple(budget.assessment.boundary_use for budget in common.member_budgets),
            tuple(member.envelope.boundary_use for member in common.members),
        )
        self.assertFalse(common.budget_supported)
        self.assertEqual(
            template_direct_use_budget_assessment(aperture, native[0]).state,
            EvidenceState.SUPPORTED,
        )
        self.assertEqual(
            template_direct_use_budget_assessment(enclosing, native[1]).state,
            EvidenceState.SUPPORTED,
        )

        reversed_common = common_h_output_footprint(
            (enclosing, aperture),
            tuple(reversed(native)),
        )
        self.assertEqual(reversed_common.boundary_use, common.boundary_use)
        self.assertEqual(reversed_common.requested_source_footprint, common.requested_source_footprint)
        self.assertEqual(reversed_common.mandatory_source_footprint, common.mandatory_source_footprint)
        self.assertEqual(reversed_common.required_source_footprint, common.required_source_footprint)
        self.assertEqual(tuple(reversed(reversed_common.member_budgets)), common.member_budgets)

        with self.assertRaisesRegex(ValueError, "every native member"):
            replace(common, member_budgets=common.member_budgets[:1])
        borrowed_budget = replace(
            common.member_budgets[1],
            assessment=replace(
                common.member_budgets[1].assessment,
                boundary_use=OutputBoundaryUse.APERTURE_PAIR,
            ),
        )
        with self.assertRaisesRegex(ValueError, "budgets do not cover"):
            replace(common, member_budgets=(common.member_budgets[0], borrowed_budget))

    def test_global_common_mode_rejects_mixed_frame_boundary_membership(self):
        aperture = _placement()
        enclosing = _enclosing_support_placement()
        with self.assertRaisesRegex(ValueError,'common phase output cannot mix'):
            common_phase_output_footprint((aperture,enclosing),
                (native_output(aperture),native_output(enclosing)))
        with self.assertRaisesRegex(ValueError, "global common output cannot borrow mixed"):
            materialize_common_h_output(
                (aperture, enclosing),
                ((0, 1), ()),
                lane=_lane(),
                layout="horizontal",
            )
        with self.assertRaisesRegex(ValueError, "global common output cannot borrow mixed"):
            materialize_common_h_output(
                (enclosing, aperture),
                ((0, 1), ()),
                lane=_lane(),
                layout="horizontal",
            )

    def test_frame_output_retains_ap_and_coarse_enclosing_ledger(self):
        case, batch, assessment, attempt = _coherent_mixed_frame_case()
        validate_photo_frame_output_replay(
            case.prepared,
            batch,
            attempt,
            source_geometry=case.source,
            source_output_count=3,
            layout="horizontal",
            outer_placement=case.outer,
        )
        common = attempt.common_output
        authority = attempt.authority
        self.assertIsNotNone(common)
        self.assertIsNotNone(authority)
        assert common is not None and authority is not None

        self.assertEqual(tuple(len(item) for item in common.frame_member_indices), (5, 4, 4))
        self.assertEqual(common.frame_member_indices, (
            (0, 1, 2, 3, 4),
            (5, 6, 7, 8),
            (9, 10, 11, 12),
        ))
        self.assertEqual(common.group_member_indices, ((0, 1, 5, 6, 9, 10), (2, 3, 7, 8, 11, 12)))
        self.assertEqual(common.enclosing_member_indices, (4,))
        self.assertEqual(len(common.placements), 13)
        self.assertIs(common.placements[0].cross_fit, assessment.member_fits[0])
        self.assertIs(common.placements[4].cross_fit, assessment.member_fits[4])
        self.assertIsNotNone(common.placements[0].photo_frame_measurement_scope)
        self.assertIsNone(common.placements[4].photo_frame_measurement_scope)
        self.assertIsNone(common.placements[4].cross_fit.measurement_scope_id)
        actual_center = common.placements[4].enclosing_support_aperture_authority
        expected_center = common_member_center_authority(common.placements[4].cross_fit)
        # A fresh unavailable authority receives its own run-local ID. Its
        # complete physical state must still match the retained member.
        self.assertEqual(
            actual_center,
            replace(expected_center, authority_id=actual_center.authority_id),
        )
        self.assertEqual(common.placements[4].enclosing_support_aperture_authority.state,
                         EvidenceState.UNAVAILABLE)
        self.assertIsNone(common.placements[4].enclosing_support_aperture_authority.calibration_id)

        coarse_bindings = tuple(
            binding
            for binding in (*case.prepared.top_cross_bindings, *case.prepared.bottom_cross_bindings)
            if binding.coarse_side_fact is not None
        )
        self.assertEqual(len(coarse_bindings), 2)
        self.assertEqual(
            {binding.coarse_side_fact.query.query_id for binding in coarse_bindings},
            {"photo:replay:coarse:pair:query"},
        )
        self.assertIs(
            coarse_bindings[0].coarse_side_fact.query,
            coarse_bindings[1].coarse_side_fact.query,
        )
        self.assertTrue(all(binding.measurement_scope_id is None for binding in coarse_bindings))
        self.assertEqual(case.prepared.cross_competition.status, CrossFitStatus.RESOLVED)
        self.assertFalse(case.prepared.cross_competition.support_output_eligible)
        self.assertEqual(len(assessment.competition.enclosing_support_fits), 1)
        support = assessment.member_fits[4]
        self.assertIs(support, assessment.competition.enclosing_support_fits[0])
        self.assertEqual(support.direct_bindings, assessment.competition.support_pair_bindings[0])
        self.assertTrue(all(binding.coarse_side_fact is not None for binding in support.direct_bindings))
        self.assertEqual(
            len(assessment.member_fits),
            len(assessment.competition.fit_groups)
            + len(assessment.competition.conditional_fit_groups)
            + len(assessment.competition.enclosing_support_fits),
        )
        for other in batch.assessments:
            self.assertEqual(
                len(other.member_fits),
                len(other.competition.fit_groups)
                + len(other.competition.conditional_fit_groups)
                + len(other.competition.enclosing_support_fits),
            )

        self.assertEqual(authority.boundary_use, OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR)
        self.assertEqual(
            authority.member_boundary_uses,
            tuple(placement.cross_fit.boundary_use for placement in common.placements),
        )
        first_output = common.output_footprints[0]
        self.assertEqual(first_output.boundary_use, OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR)
        self.assertEqual(
            tuple(member.envelope.boundary_use for member in first_output.members),
            (OutputBoundaryUse.APERTURE_PAIR,) * 4
            + (OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR,),
        )
        self.assertEqual(
            tuple(budget.assessment.boundary_use for budget in first_output.member_budgets),
            tuple(member.envelope.boundary_use for member in first_output.members),
        )
        self.assertFalse(first_output.budget_supported)

    def test_frame_assessment_and_output_reject_ledger_deletion_reorder_or_scope_borrow(self):
        _case, batch, assessment, attempt = _coherent_mixed_frame_case()
        common = attempt.common_output
        assert common is not None

        with self.assertRaisesRegex(ValueError, "complete retained interpretation set"):
            replace(assessment, member_fits=assessment.member_fits[:1])
        with self.assertRaisesRegex(ValueError, "complete retained interpretation set"):
            replace(assessment, enclosing_member_indices=())
        with self.assertRaisesRegex(ValueError, "complete retained interpretation set"):
            replace(assessment, enclosing_member_indices=(0,))
        with self.assertRaisesRegex(ValueError, "complete retained interpretation set"):
            replace(
                assessment,
                member_fits=(assessment.member_fits[1], assessment.member_fits[0]),
            )
        with self.assertRaisesRegex(ValueError, "complete retained interpretation set"):
            replace(
                assessment,
                member_fits=(assessment.member_fits[0], batch.assessments[1].member_fits[0]),
            )
        with self.assertRaisesRegex(ValueError, "complete retained interpretation set|scope|member"):
            replace(
                assessment,
                member_fits=(batch.assessments[1].member_fits[0], *assessment.member_fits[1:]),
            )

        with self.assertRaisesRegex(ValueError, "factorized member mapping"):
            replace(common, frame_member_indices=((1, 0, 2, 3, 4), (5, 6, 7, 8), (9, 10, 11, 12)))
        with self.assertRaisesRegex(ValueError, "complete group mapping|omitted or borrowed an enclosing member"):
            replace(common, enclosing_member_indices=())

        authority = attempt.authority
        assert authority is not None
        with self.assertRaises(ValueError):
            replace(authority, member_boundary_uses=authority.member_boundary_uses[:-1])
        with self.assertRaises(ValueError):
            replace(
                authority,
                member_boundary_uses=(OutputBoundaryUse.APERTURE_PAIR,) * len(authority.member_boundary_uses),
            )

    def test_common_fit_member_owner_still_requires_complete_support_ledger(self):
        _, _, cross, *_ = native_coarse_fixture()
        self.assertEqual(
            tuple(fit.direct_bindings for fit in cross.enclosing_support_fits),
            cross.support_pair_bindings,
        )
        unresolved = replace(
            cross,
            status=CrossFitStatus.UNRESOLVED,
            winner_basis=None,
            failure_kind=CrossFailureKind.DIRECT_ROLE_AUTHORITY_UNAVAILABLE,
            reason="unresolved support set",
            support_output_eligible=True,
        )
        self.assertEqual(
            common_h_fit_members(unresolved, registration())[0],
            unresolved.enclosing_support_fits,
        )
        with self.assertRaisesRegex(ValueError, "complete support ledger"):
            replace(unresolved, enclosing_support_fits=unresolved.enclosing_support_fits[:1])


if __name__ == "__main__":
    unittest.main()
