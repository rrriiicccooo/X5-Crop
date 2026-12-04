"""Pure contracts for the resolved calibrated-Grid Frame measurement scope.

The fixtures are synthetic typed ledgers.  They do not read pixels, TIFFs,
goldens, references, or release qualification results, and this scope grants
no Cross or Gate authority.
"""

from __future__ import annotations

from dataclasses import replace
import math
import unittest

from tools.tests.test_lattice_photo_frame_domain_contract import _fixture
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
)
from x5crop.detection.photo_geometry.template_lattice_photo_domain import (
    PhotoFrameSpatialDomainBasis,
    lattice_photo_frame_domains,
    lattice_photo_frame_input_bounds,
    prepare_lattice_photo_frame_domains,
)
from x5crop.detection.photo_geometry.template_model import (
    LatticeParameterFitBasis,
    SequenceBindingUse,
)
from x5crop.detection.photo_geometry.template_nominal_grid_model import (
    CalibratedNominalGridEvidence,
    CalibratedNominalGridFitState,
    NominalGridFailureKind,
)
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus


def _resolved_grid_fixture(**kwargs):
    fixture = _fixture(**kwargs)
    fit = fixture["fit"]
    anchor_indices = tuple(
        index
        for index, binding in enumerate(fit.role_bindings)
        if binding is not None and binding.use == SequenceBindingUse.PHASE_ANCHOR
    )
    anchor_ids = tuple(fit.role_bindings[index].observation_id for index in anchor_indices)
    state = CalibratedNominalGridFitState(
        prior_id="resolved-grid:test-prior",
        scale_px_per_mm=PositiveInterval.exact(10.0),
        frame_width_mm=FiniteInterval.exact(10.0),
        pitch_mm=FiniteInterval.exact(12.0),
        canonical_scale_px_per_mm=10.0,
        phase_anchor_role_indices=anchor_indices,
        phase_anchor_observation_ids=anchor_ids,
        retained_direct_constraint_rank=2,
    )
    fit = replace(
        fit,
        lattice_parameter_fit_basis=LatticeParameterFitBasis.CALIBRATED_NOMINAL_GRID,
        calibrated_nominal_grid_fit_state=state,
    )
    evidence = CalibratedNominalGridEvidence(
        evidence_id="resolved-grid:test-evidence",
        state=EvidenceState.SUPPORTED,
        prior_id=state.prior_id,
        phase_anchor_role_indices=state.phase_anchor_role_indices,
        phase_anchor_observation_ids=state.phase_anchor_observation_ids,
        inferred_adjacency_ordinals=(),
        unobserved_frame_ordinals=fit.completely_unobserved_frame_ordinals,
        covering_query_ids=(),
        failure_kind=None,
        reason=None,
    )
    lattice = replace(
        fixture["lattice"],
        state=EvidenceState.UNAVAILABLE,
        direct_role_constraint_rank=2,
        joint_constraint_rank=2,
        constraints=fixture["lattice"].constraints[:2],
        role_observation_ids=tuple(
            constraint.observation_ids[0]
            for constraint in fixture["lattice"].constraints[:2]
        ),
        basis=None,
        reason="synthetic rank-two Grid has no direct global closure",
    )
    return {
        **fixture,
        "fit": fit,
        "lattice": lattice,
        "nominal": evidence,
    }


def _domains(
    fixture,
    *,
    nominal_grid_evidence=None,
    phase_status=PhaseFitStatus.RESOLVED,
):
    return lattice_photo_frame_domains(
        fixture["fit"],
        fixture["direct"],
        fixture["lattice"],
        fixture["edges"],
        source_extent=fixture["source_extent"],
        width_axis=fixture["width_axis"],
        nominal_grid_evidence=(
            fixture["nominal"]
            if nominal_grid_evidence is None
            else nominal_grid_evidence
        ),
        phase_status=phase_status,
    )


class ResolvedGridPhotoDomainContractTest(unittest.TestCase):
    def test_rank_two_supported_grid_builds_every_frame_scope(self):
        fixture = _resolved_grid_fixture(bound_indices=(0, 4))
        domains = _domains(fixture)

        self.assertEqual(len(domains), fixture["fit"].template.count)
        self.assertTrue(
            all(
                domain.lattice_input.basis
                == PhotoFrameSpatialDomainBasis.CALIBRATED_NOMINAL_GRID
                for domain in domains
            )
        )
        body, prepared_domains = prepare_lattice_photo_frame_domains(
            fixture["fit"],
            fixture["direct"],
            fixture["lattice"],
            fixture["edges"],
            source_extent=fixture["source_extent"],
            width_axis=BoundaryAxis.X,
            nominal_grid_evidence=fixture["nominal"],
            phase_status=PhaseFitStatus.RESOLVED,
        )
        self.assertEqual(tuple(prepared_domains), domains)
        self.assertEqual(
            body.role_intervals_px,
            fixture["fit"].model_full_role_intervals_px,
        )
        self.assertEqual(body.lattice_authority.state, EvidenceState.UNAVAILABLE)
        bounds = lattice_photo_frame_input_bounds(
            fixture["fit"],
            fixture["lattice"],
            fixture["edges"],
            nominal_grid_evidence=fixture["nominal"],
            phase_status=PhaseFitStatus.RESOLVED,
        )
        self.assertEqual(
            bounds,
            (body.planning_visit_bound, body.retained_byte_bound),
        )

    def test_phase_grid_identity_and_status_are_required(self):
        fixture = _resolved_grid_fixture(bound_indices=(0, 4))
        for status in (
            PhaseFitStatus.AMBIGUOUS,
            PhaseFitStatus.UNRESOLVED,
            PhaseFitStatus.BOUND_EXCEEDED,
        ):
            with self.subTest(status=status):
                self.assertEqual(_domains(fixture, phase_status=status), ())

        failed = replace(
            fixture["nominal"],
            state=EvidenceState.UNAVAILABLE,
            failure_kind=NominalGridFailureKind.CALIBRATED_PRIOR_UNAVAILABLE,
            reason="synthetic unavailable Grid evidence",
        )
        self.assertEqual(
            _domains(fixture, nominal_grid_evidence=failed),
            (),
        )
        stale = replace(fixture["nominal"], prior_id="stale-grid-prior")
        self.assertEqual(
            lattice_photo_frame_domains(
                fixture["fit"],
                fixture["direct"],
                fixture["lattice"],
                fixture["edges"],
                source_extent=fixture["source_extent"],
                width_axis=fixture["width_axis"],
                nominal_grid_evidence=stale,
                phase_status=PhaseFitStatus.RESOLVED,
            ),
            (),
        )

    def test_direct_contradiction_and_bad_anchor_basis_are_rejected(self):
        fixture = _resolved_grid_fixture(bound_indices=(0, 4))
        first = fixture["direct"].facts[0]
        cases = {
            "partial": replace(
                first,
                independent_support_region_count=2,
                bases=(DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR,),
                trace_coordinates_px=(0, 10, 20),
            ),
            "outer-only": replace(
                first,
                bases=(DirectRoleAuthorityBasis.OUTER_MATERIAL_BOUNDARY,),
                supporting_outer_material_observation_ids=(
                    ObservationId("outer:test"),
                ),
            ),
            "shared-contact": replace(
                first,
                bases=(DirectRoleAuthorityBasis.SHARED_CONTACT_EDGE,),
            ),
            "width-filtered": replace(
                first,
                width_excluded_material_conflict_ids=(
                    ObservationId("width-conflict:test"),
                ),
                conflict_exclusion_width_px=FiniteInterval.exact(100.0),
            ),
        }
        for name, fact in cases.items():
            with self.subTest(case=name):
                direct = replace(
                    fixture["direct"],
                    facts=(fact, fixture["direct"].facts[1]),
                )
                self.assertEqual(
                    _domains({**fixture, "direct": direct}),
                    (),
                )

        contradicted_fact = replace(
            first,
            state=EvidenceState.CONTRADICTED,
            bases=(),
            blocking_material_conflict_ids=(ObservationId("block:test"),),
        )
        contradicted = replace(
            fixture["direct"],
            state=EvidenceState.CONTRADICTED,
            facts=(contradicted_fact, fixture["direct"].facts[1]),
            unsupported_role_indices=(0,),
            reason="synthetic contradiction",
        )
        self.assertEqual(_domains({**fixture, "direct": contradicted}), ())

        body, prepared_domains = prepare_lattice_photo_frame_domains(
            fixture["fit"],
            fixture["direct"],
            fixture["lattice"],
            fixture["edges"],
            source_extent=fixture["source_extent"],
            width_axis=fixture["width_axis"],
            nominal_grid_evidence=fixture["nominal"],
            phase_status=PhaseFitStatus.RESOLVED,
        )
        assert body is not None
        first = body.native_inputs[0]
        filtered_fact = replace(
            first.fact,
            width_excluded_material_conflict_ids=(
                ObservationId("typed-width-filter:test"),
            ),
            conflict_exclusion_width_px=FiniteInterval.exact(100.0),
        )
        filtered_direct = replace(
            fixture["direct"],
            facts=(filtered_fact, fixture["direct"].facts[1]),
        )
        filtered_native = replace(first, fact=filtered_fact)
        with self.assertRaisesRegex(ValueError, "original authority"):
            replace(
                body,
                direct_role_authority=filtered_direct,
                native_inputs=(filtered_native, *body.native_inputs[1:]),
            )

    def test_missing_direction_or_overlap_rejects_the_whole_nominal_scope(self):
        fixture = _resolved_grid_fixture(bound_indices=(0, 4))
        missing_direction_scalar = tuple(
            replace(
                edge,
                canonical_direction_degrees=None,
                fit_direction_interval_degrees=None,
                full_direction_interval_degrees=None,
                physical_line_region=None,
            )
            if edge.observation_id == fixture["edges"][0].observation_id
            else edge
            for edge in fixture["edges"]
        )
        self.assertEqual(
            _domains({**fixture, "edges": missing_direction_scalar}),
            (),
        )
        missing_direction = tuple(
            replace(
                edge,
                full_direction_interval_degrees=FiniteInterval(-5.0, 5.0),
            )
            if edge.observation_id == fixture["edges"][0].observation_id
            else edge
            for edge in fixture["edges"]
        )
        self.assertEqual(
            _domains({**fixture, "edges": missing_direction}),
            (),
        )
        overlap = _resolved_grid_fixture(
            bound_indices=(0, 1, 2, 3, 4),
            overlap=True,
        )
        self.assertEqual(_domains(overlap), ())

    def test_an_anchor_fact_without_its_original_physical_line_cannot_locate_a_grid_scope(self):
        fixture = _resolved_grid_fixture(bound_indices=(0, 4))
        edges = (replace(fixture['edges'][0], physical_line_region=None), *fixture['edges'][1:])
        self.assertEqual(_domains({**fixture, 'edges': edges}), ())
        self.assertIsNone(lattice_photo_frame_input_bounds(
            fixture['fit'], fixture['lattice'], edges,
            nominal_grid_evidence=fixture['nominal'], phase_status=PhaseFitStatus.RESOLVED))

    def test_full_height_grid_expansion_and_weak_native_hull_are_preserved(self):
        fixture = _resolved_grid_fixture(
            bound_indices=(0, 4, 5),
            local_indices=(5,),
            weak_indices=(5,),
        )
        domains = _domains(fixture)
        self.assertEqual(len(domains), 3)

        frame_two = domains[1]
        interval = fixture["fit"].model_full_role_intervals_px[2]
        reference = frame_two.lattice_input.reference_trace_px
        length = fixture["source_extent"].height
        distance = max(abs(reference + 0.5), abs(length - 0.5 - reference))
        allowance = distance * math.tan(math.radians(4.0))
        expected_grid = FiniteInterval(
            interval.minimum - allowance,
            interval.maximum + allowance,
        )
        self.assertEqual(frame_two.projected_boundaries_px[0], expected_grid)

        weak = frame_two.lattice_input.native_by_role[5]
        original = weak.project_whole_source(
            fixture["source_extent"], fixture["width_axis"]
        )
        projected_weak = domains[2].projected_boundaries_px[1]
        self.assertLessEqual(projected_weak.minimum, original.minimum)
        self.assertGreaterEqual(projected_weak.maximum, original.maximum)

    def test_existing_rank_three_direct_path_is_unchanged_without_grid_kwargs(self):
        fixture = _fixture()
        domains = lattice_photo_frame_domains(
            fixture["fit"],
            fixture["direct"],
            fixture["lattice"],
            fixture["edges"],
            source_extent=fixture["source_extent"],
            width_axis=fixture["width_axis"],
        )
        self.assertEqual(len(domains), 3)
        self.assertEqual(
            domains[0].lattice_input.basis,
            PhotoFrameSpatialDomainBasis.DIRECT_LATTICE,
        )


if __name__ == "__main__":
    unittest.main()
