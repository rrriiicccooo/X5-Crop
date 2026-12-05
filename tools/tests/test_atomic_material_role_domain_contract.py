"""Typed contract tests for atomic material role-domain projection.

These tests exercise only the local role-refinement domain boundary.  They do
not authorize a template, a crop, or an automatic output; the existing
``SequenceFit`` remains the owner of the fixed phase and pitch objects.
"""

from __future__ import annotations

from dataclasses import replace
import unittest

from tools.tests.phase_test_support import _local_line
from tools.tests.template_test_support import (
    phase_separator as separator,
    phase_template as template,
    placement_sequence,
)
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_model import (
    LatticeParameterFitBasis,
    PhaseLatticeAuthority,
    PhaseLatticeFit,
    PitchFit,
    SequenceBindingUse,
    SequenceFit,
    SequenceRoleBinding,
    TemplateSpec,
)
from x5crop.detection.photo_geometry.template_phase_observations import (
    _refine_local_role_bindings,
    prepare_phase_separator_support,
)
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval


def _standard_atomic_case(
    *,
    missing: tuple[int, ...] = (1, 2),
    end_name: str = "atomic:end:97",
    start_name: str = "atomic:start:98",
    end_coordinate: float = 200.0,
    start_coordinate: float = 210.0,
    end_roles: tuple[BoundaryRole, ...] = (
        BoundaryRole.END,
        BoundaryRole.START,
    ),
    start_roles: tuple[BoundaryRole, ...] = (BoundaryRole.START,),
    gap: FiniteInterval = FiniteInterval(9.8, 10.2),
):
    """Return the S097-shaped, fully typed two-slot local fixture."""

    spec = replace(
        template(2),
        frame_width_px=PositiveInterval(98.0, 102.0),
        pitch_px=PositiveInterval.exact(110.0),
        phase_lattice_authority=PhaseLatticeAuthority(
            period_px=110.0,
            cycle_origin_px=0.0,
            minimum_slot_offset=-1,
            maximum_slot_offset=20,
        ),
        nominal_gap_px=FiniteInterval(9.8, 10.2),
    )
    fit = placement_sequence(spec, missing=missing)
    end = replace(
        _local_line(end_name, end_coordinate, BoundaryRole.END),
        qualified_anchor_roles=end_roles,
    )
    start = replace(
        _local_line(start_name, start_coordinate, BoundaryRole.START),
        qualified_anchor_roles=start_roles,
    )
    band = separator(
        f"{end_name}:{start_name}:band",
        end,
        start,
        gap,
    )
    return fit, end, start, band


def _small_ambiguous_fit() -> SequenceFit:
    """Build a valid small-pitch fit whose endpoint domains can overlap.

    The production corridor has a three-pixel floor. With canonical W=2,
    physical W=1..6 and pitch=4, both ends of a positive material band fit
    two adjacent role pairs and either assignment fits the bound opposites.
    This permits a
    real typed fixture for the multiple-joint-adjacency rejection, without
    manufacturing a candidate mask in the test itself.
    """

    small_template = TemplateSpec(
        template_id="atomic-small-pitch",
        frame_width_px=PositiveInterval(1.0, 6.0),
        pitch_px=PositiveInterval.exact(4.0),
        count=3,
        phase_lattice_authority=PhaseLatticeAuthority(
            period_px=4.0,
            cycle_origin_px=0.0,
            minimum_slot_offset=-100,
            maximum_slot_offset=100,
        ),
        nominal_gap_px=FiniteInterval(0.0, 3.0),
    )
    positions = tuple(
        value
        for ordinal in range(small_template.count)
        for value in (
            100.0 + ordinal * 4.0,
            102.0 + ordinal * 4.0,
        )
    )
    phase_fit = PhaseLatticeFit(
        authority=small_template.phase_lattice_authority,
        cycle_phase_interval_px=FiniteInterval.exact(0.0),
        canonical_cycle_phase_px=0.0,
        integer_slot_offset=25,
        canonical_period_px=4.0,
        absolute_phase_interval_px=FiniteInterval.exact(100.0),
        canonical_absolute_phase_px=100.0,
        direction=1,
    )
    pitch_fit = PitchFit(
        frame_width_px=small_template.frame_width_px,
        gap_interval_px=small_template.gap_prior_px,
        pitch_interval_px=small_template.pitch_px,
        canonical_frame_width_px=2.0,
        canonical_pitch_px=4.0,
        observation_ids=(ObservationId("sequence:0"), ObservationId("sequence:5")),
    )
    bindings = tuple(
        None
        if index in {1, 2, 3, 4}
        else SequenceRoleBinding(
            use=SequenceBindingUse.PHASE_ANCHOR,
            observation_id=ObservationId(f"sequence:{index}"),
            evidence_group_id=ObservationId(f"sequence:{index}"),
            canonical_position_px=position,
            fit_position_interval_px=FiniteInterval.exact(position),
            full_position_interval_px=FiniteInterval.exact(position),
            line_evidence=None,
        )
        for index, position in enumerate(positions)
    )
    exact_intervals = tuple(FiniteInterval.exact(position) for position in positions)
    return SequenceFit(
        template=small_template,
        phase_lattice_fit=phase_fit,
        pitch_fit=pitch_fit,
        lattice_parameter_fit_basis=LatticeParameterFitBasis.DIRECT_LEAST_SQUARES,
        model_role_positions_px=positions,
        model_role_intervals_px=exact_intervals,
        model_full_role_intervals_px=exact_intervals,
        role_bindings=bindings,
        phase_support_coverage=2.0,
    )


def _small_ambiguous_pair():
    fit = _small_ambiguous_fit()
    end = _local_line("atomic:ambiguous:end", 104.75, BoundaryRole.END)
    start = _local_line("atomic:ambiguous:start", 105.25, BoundaryRole.START)
    band = separator(
        "atomic:ambiguous:band",
        end,
        start,
        FiniteInterval.exact(0.5),
    )
    return fit, end, start, band


class AtomicMaterialRoleDomainContractTest(unittest.TestCase):
    def test_unique_atomic_pair_binds_multi_role_endpoint_and_preserves_fit_authority(
        self,
    ) -> None:
        fit, end, start, band = _standard_atomic_case()
        corridor = max(3.0, fit.pitch_fit.canonical_pitch_px * 0.11)
        self.assertEqual(
            fit.model_role_positions_px,
            (100.0, 200.0, 210.0, 310.0),
        )
        self.assertEqual(fit.pitch_fit.canonical_pitch_px, 110.0)
        self.assertEqual(fit.pitch_fit.canonical_frame_width_px, 100.0)
        self.assertEqual(corridor, 12.1)
        self.assertLessEqual(
            abs(end.canonical_position_px - fit.model_role_positions_px[1]),
            corridor,
        )
        self.assertLessEqual(
            abs(end.canonical_position_px - fit.model_role_positions_px[2]),
            corridor,
        )
        self.assertEqual(
            end.qualified_anchor_roles,
            (BoundaryRole.END, BoundaryRole.START),
        )
        original_observations = (end, start)
        original_phase = fit.phase_lattice_fit
        original_pitch = fit.pitch_fit
        original_bindings = fit.role_bindings

        refined = _refine_local_role_bindings(
            fit,
            original_observations,
            (band,),
        )

        self.assertEqual(
            refined.fit.binding_observation_ids,
            (
                ObservationId("sequence:0"),
                end.observation_id,
                start.observation_id,
                ObservationId("sequence:3"),
            ),
        )
        self.assertEqual(
            tuple(
                binding.use
                for binding in refined.fit.role_bindings[1:3]
                if binding is not None
            ),
            (SequenceBindingUse.LOCAL_REFINEMENT,) * 2,
        )
        self.assertEqual(refined.fit.phase_lattice_fit, original_phase)
        self.assertEqual(refined.fit.pitch_fit, original_pitch)
        self.assertEqual(refined.fit.role_bindings[0], original_bindings[0])
        self.assertEqual(refined.fit.role_bindings[3], original_bindings[3])
        self.assertEqual(original_observations, (end, start))
        self.assertEqual(
            end.qualified_anchor_roles,
            (BoundaryRole.END, BoundaryRole.START),
        )
        self.assertEqual(start.qualified_anchor_roles, (BoundaryRole.START,))
        self.assertEqual(
            refined.fit.phase_anchor_observation_ids,
            fit.phase_anchor_observation_ids,
        )

    def test_no_band_or_partial_band_does_not_resolve_ambiguous_domains(self) -> None:
        fit, end, start, band = _small_ambiguous_pair()

        no_band = _refine_local_role_bindings(fit, (end, start), ())
        partial_band = _refine_local_role_bindings(
            fit,
            (end, start),
            (
                replace(
                    band,
                    material_support_region_count=2,
                    material_regions=band.material_regions[:2],
                ),
            ),
        )

        for refined in (no_band, partial_band):
            with self.subTest(binding_ids=refined.fit.binding_observation_ids):
                self.assertEqual(
                    refined.fit.binding_observation_ids,
                    fit.binding_observation_ids,
                )

    def test_component_competition_reversed_pair_and_width_conflict_reject_atomic_pair(
        self,
    ) -> None:
        fit, end, start, band = _standard_atomic_case()
        alternative_start = _local_line(
            "atomic:start:98:alternative",
            221.0,
            BoundaryRole.START,
        )
        competing_band = separator(
            "atomic:band:97-98:alternative",
            end,
            alternative_start,
            FiniteInterval(9.8, 10.2),
        )
        competing = _refine_local_role_bindings(
            fit,
            (end, start, alternative_start),
            (band, competing_band),
        )

        reversed_band = separator(
            "atomic:band:reversed",
            start,
            end,
            FiniteInterval(9.8, 10.2),
        )
        reversed_pair = _refine_local_role_bindings(
            fit,
            (end, start),
            (reversed_band,),
        )
        width_conflict = _refine_local_role_bindings(
            fit,
            (end, start),
            (band,),
            frame_width_authority_px=FiniteInterval(110.0, 111.0),
        )

        for refined in (competing, reversed_pair, width_conflict):
            with self.subTest(binding_ids=refined.fit.binding_observation_ids):
                self.assertNotEqual(
                    refined.fit.binding_observation_ids[1:3],
                    (end.observation_id, start.observation_id),
                )

    def test_excluded_exact_assignment_cannot_be_recovered_by_material_pair(
        self,
    ) -> None:
        fit, end, start, band = _standard_atomic_case()

        refined = _refine_local_role_bindings(
            fit,
            (end, start),
            (band,),
            excluded_role_bindings=frozenset(
                {
                    (1, end.observation_id),
                    (2, start.observation_id),
                }
            ),
        )

        self.assertEqual(
            refined.fit.binding_observation_ids,
            fit.binding_observation_ids,
        )

    def test_bound_endpoint_cannot_be_overridden_by_the_other_material_role(
        self,
    ) -> None:
        fit, end, start, band = _standard_atomic_case(missing=(1,))
        old_role_two = fit.role_bindings[2]
        assert old_role_two is not None

        refined = _refine_local_role_bindings(
            fit,
            (end, start),
            (band,),
        )

        self.assertEqual(refined.fit.role_bindings[2], old_role_two)
        self.assertEqual(refined.fit.binding_observation_ids[1], end.observation_id)
        self.assertNotIn(start.observation_id, refined.fit.bound_observation_ids)

    def test_multiple_joint_adjacencies_are_not_split_into_two_bindings(self) -> None:
        fit, end, start, band = _small_ambiguous_pair()

        support = prepare_phase_separator_support((end, start), (band,),
            maximum_material_gap_px=fit.template.gap_prior_px.maximum)
        self.assertEqual(support.resolution.components[0].role_authority_state, EvidenceState.SUPPORTED)
        self.assertEqual(tuple(index for index in (1, 3)
            if abs(end.canonical_position_px-fit.model_role_positions_px[index]) <= 3.0), (1, 3))
        self.assertEqual(tuple(index for index in (2, 4)
            if abs(start.canonical_position_px-fit.model_role_positions_px[index]) <= 3.0), (2, 4))
        width = fit.template.frame_width_px
        self.assertTrue(width.minimum <= end.canonical_position_px-100.0 <= width.maximum)
        self.assertTrue(width.minimum <= 110.0-start.canonical_position_px <= width.maximum)

        refined = _refine_local_role_bindings(fit, (end, start), (band,))

        self.assertEqual(
            refined.fit.binding_observation_ids,
            fit.binding_observation_ids,
        )

    def test_cross_pair_shared_endpoint_conflict_has_no_atomic_winner(self) -> None:
        fit, end, start, band = _standard_atomic_case()
        alternative_end = _local_line(
            "atomic:end:97:alternative",
            199.0,
            BoundaryRole.END,
        )
        competing_band = separator(
            "atomic:band:alternative-end-98",
            alternative_end,
            start,
            FiniteInterval(9.8, 10.2),
        )

        refined = _refine_local_role_bindings(
            fit,
            (end, alternative_end, start),
            (band, competing_band),
        )

        self.assertNotEqual(
            refined.fit.binding_observation_ids[1:3],
            (end.observation_id, start.observation_id),
        )


if __name__ == "__main__":
    unittest.main()
