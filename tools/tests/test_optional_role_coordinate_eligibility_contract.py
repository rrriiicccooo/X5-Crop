from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch
import unittest

from tools.tests.template_test_support import (
    phase_edge as edge,
    phase_separator as separator,
    phase_sequence_measurement,
    phase_template as template,
)
from x5crop.detection.photo_geometry import (
    template_phase_competition as phase_competition,
    template_phase_fitting as phase_fitting,
    template_phase_observations as phase_observations,
)
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis,
    OuterMaterialBoundaryObservation,
    SeparatorBandMeasurementBasis,
    SeparatorMaterialPolarity,
)
from x5crop.detection.photo_geometry.template_contact import (
    ContactEdgeAuthorityBasis,
    ContactEdgeObservation,
)
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    potential_aggregate_coordinate_role_masks,
    potential_coordinate_role_matches,
)
from x5crop.detection.photo_geometry.template_model import (
    MAX_PHASE_LATTICE_FIT_CACHE_ENTRIES,
    phase_lattice_fit_cache_bytes,
)
from x5crop.detection.photo_geometry.template_overlap import (
    OverlapEdgePairObservation,
)
from x5crop.detection.photo_geometry.template_phase_candidate_model import (
    phase_fact_metadata_byte_bound,
)
from x5crop.detection.photo_geometry.template_phase_fitting import (
    _PhaseLinearFitPreparation,
    _PhaseMatchingIndex,
    _match_roles,
)
from x5crop.detection.photo_geometry.template_measurement_plan_model import (
    MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES,
)
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId


class OptionalRoleCoordinateEligibilityContractTest(unittest.TestCase):
    @staticmethod
    def _aggregate(name: str, coordinate: float, role: BoundaryRole):
        return replace(
            edge(name, coordinate),
            qualified_anchor_roles=(role,),
            measurement_basis=BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
            polarity=-1 if role == BoundaryRole.END else 1,
        )

    @staticmethod
    def _native(
        name: str,
        coordinate: float,
        role: BoundaryRole,
        *,
        residual: float = 0.0,
    ):
        return replace(
            edge(name, coordinate),
            qualified_anchor_roles=(role,),
            polarity=-1 if role == BoundaryRole.END else 1,
            fit_residual_px=residual,
        )

    @staticmethod
    def _match(facts, spec):
        return _match_roles(
            facts,
            spec.roles,
            (),
            phase=0.0,
            width=100.0,
            pitch=120.0,
            direction=1,
            prefixes=(0.0,) * spec.count,
            frame_width=spec.frame_width_px,
            fit_residual_limit_px=None,
        )

    @staticmethod
    def _outer(suffix: str, role: BoundaryRole):
        return OuterMaterialBoundaryObservation(
            observation_id=ObservationId(f"outer:{suffix}"),
            evidence_group_id=ObservationId(f"outer-group:{suffix}"),
            role=role,
            boundary_edge_observation_id=ObservationId(f"inner:{suffix}"),
            exterior_edge_observation_id=ObservationId(f"exterior:{suffix}"),
            supporting_band_observation_ids=(ObservationId(f"band:{suffix}"),),
            measurement_bases=(SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,),
            material_polarities=(SeparatorMaterialPolarity.DARK,),
            material_interval_px=FiniteInterval(1.0, 2.0),
            independent_support_region_count=3,
            exterior_edge_has_intrinsic_authority=True,
            state=EvidenceState.SUPPORTED,
        )

    def test_facts_keep_intrinsic_authority_separate_from_aggregate_mask(self):
        native = self._native("facts:native", 100.0, BoundaryRole.END)
        aggregate = self._aggregate("facts:aggregate", 101.0, BoundaryRole.END)
        direct_with_aggregate = replace(
            self._native("facts:direct-with-aggregate", 102.0, BoundaryRole.END),
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE,
            aggregate_support_id=ObservationId("facts:aggregate-support"),
        )
        facts = {
            item.observation_id: item
            for item in phase_observations._facts(
                (native, aggregate, direct_with_aggregate),
                registered_trace_positions_px=(0, 10, 20),
                relational_coordinate_candidate_masks={
                    aggregate.observation_id: 8,
                    direct_with_aggregate.observation_id: 8,
                },
            )
        }

        self.assertTrue(facts[native.observation_id].intrinsic_coordinate_basis)
        self.assertFalse(facts[aggregate.observation_id].intrinsic_coordinate_basis)
        self.assertEqual(facts[aggregate.observation_id].potential_coordinate_role_mask, 8)
        self.assertTrue(
            facts[direct_with_aggregate.observation_id].intrinsic_coordinate_basis
        )
        self.assertIsNone(
            facts[direct_with_aggregate.observation_id].potential_coordinate_role_mask
        )

    def test_internal_end_aggregate_cannot_displace_native_coordinate(self):
        aggregate = self._aggregate("internal:aggregate", 99.0, BoundaryRole.END)
        native = self._native("internal:native", 102.0, BoundaryRole.END)
        facts = phase_observations._facts(
            (aggregate, native),
            registered_trace_positions_px=(0, 10, 20),
            relational_coordinate_candidate_masks={aggregate.observation_id: 8},
        )

        matches = self._match(facts, template(2))

        self.assertEqual(
            tuple((role.role_index, fact.observation_id) for role, fact in matches),
            ((1, native.observation_id),),
        )

    def test_terminal_end_aggregate_remains_a_competing_candidate(self):
        aggregate = self._aggregate("terminal:aggregate", 220.0, BoundaryRole.END)
        native = self._native("terminal:native", 222.0, BoundaryRole.END)
        facts = phase_observations._facts(
            (aggregate, native),
            registered_trace_positions_px=(0, 10, 20),
            relational_coordinate_candidate_masks={aggregate.observation_id: 8},
        )

        matches = self._match(facts, template(2))

        self.assertEqual(
            tuple((role.role_index, fact.observation_id) for role, fact in matches),
            ((3, aggregate.observation_id),),
        )

    def test_material_reverse_and_transfer_relations_remain_in_optional_masks(self):
        left = replace(
            edge("mask:left", 110.0),
            qualified_anchor_roles=(BoundaryRole.END,),
        )
        right = replace(
            edge("mask:right", 130.0),
            qualified_anchor_roles=(BoundaryRole.START,),
        )
        two_region_band = separator(
            "mask:two-region",
            left,
            right,
            FiniteInterval(19.0, 21.0),
            region_count=2,
        )
        contact_id = ObservationId("mask:contact-edge")
        contact = ContactEdgeObservation(
            observation_id=ObservationId("mask:contact-registration"),
            physical_edge_id=contact_id,
            shared_edge_observation_id=contact_id,
            authority_bases=(ContactEdgeAuthorityBasis.SOURCE_WIDE_EDGE,),
            qualified_anchor_roles=(BoundaryRole.START, BoundaryRole.END),
        )
        overlap_end = ObservationId("mask:overlap-end")
        overlap_start = ObservationId("mask:overlap-start")
        overlap = OverlapEdgePairObservation(
            observation_id=ObservationId("mask:overlap-pair"),
            end_edge_observation_id=overlap_end,
            next_start_edge_observation_id=overlap_start,
            signed_gap_interval_px=FiniteInterval(-5.0, -1.0),
            canonical_signed_gap_px=-3.0,
            end_authority_bases=(DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,),
            next_start_authority_bases=(DirectRoleAuthorityBasis.AGGREGATE_UNION,),
        )
        observation_ids = {
            left.observation_id,
            right.observation_id,
            contact_id,
            overlap_end,
            overlap_start,
        }

        forward = potential_aggregate_coordinate_role_masks(
            template(2),
            observation_ids,
            (two_region_band,),
            (),
            (contact,),
            (overlap,),
        )
        reverse = potential_aggregate_coordinate_role_masks(
            replace(template(2), direction=-1),
            {left.observation_id, right.observation_id},
            (two_region_band,),
            (),
        )

        self.assertEqual(forward[left.observation_id], 4)
        self.assertEqual(forward[right.observation_id], 2)
        self.assertEqual(forward[contact_id], 6)
        self.assertEqual(forward[overlap_end], 6)
        self.assertEqual(forward[overlap_start], 6)
        self.assertEqual(reverse[right.observation_id], 4)
        self.assertEqual(reverse[left.observation_id], 2)

    def test_required_aggregate_identity_is_not_filtered_by_role_mask(self):
        aggregate = self._aggregate("required:aggregate", 100.0, BoundaryRole.END)
        native = self._native("required:native", 102.0, BoundaryRole.END)
        facts = phase_observations._facts(
            (aggregate, native),
            registered_trace_positions_px=(0, 10, 20),
            relational_coordinate_candidate_masks={aggregate.observation_id: 8},
        )
        spec = template(2)

        optional_matches = self._match(facts, spec)
        matches = _match_roles(
            facts,
            spec.roles,
            (),
            phase=0.0,
            width=100.0,
            pitch=120.0,
            direction=1,
            prefixes=(0.0, 0.0),
            frame_width=spec.frame_width_px,
            fit_residual_limit_px=None,
            required_bindings=((1, aggregate.observation_id),),
        )

        self.assertEqual(
            tuple((role.role_index, fact.observation_id) for role, fact in matches),
            ((1, aggregate.observation_id),),
        )
        self.assertEqual(
            tuple((role.role_index, fact.observation_id)
                  for role, fact in optional_matches),
            ((1, native.observation_id),),
        )

    def test_without_intrinsic_context_original_aggregate_selection_is_preserved(self):
        for registered_traces, masks in (
            ((0, 10), {ObservationId("context:aggregate"): 8}),
            ((), None),
        ):
            with self.subTest(registered_traces=registered_traces, masks=masks):
                aggregate = self._aggregate("context:aggregate", 99.0, BoundaryRole.END)
                native = self._native("context:native", 102.0, BoundaryRole.END)
                facts = phase_observations._facts(
                    (aggregate, native),
                    registered_trace_positions_px=registered_traces,
                    relational_coordinate_candidate_masks=masks,
                )

                self.assertFalse(any(item.intrinsic_coordinate_basis for item in facts))
                matches = self._match(facts, template(2))

                self.assertEqual(
                    tuple((role.role_index, fact.observation_id) for role, fact in matches),
                    ((1, aggregate.observation_id),),
                )

    def test_native_counterevidence_is_retained_when_native_candidates_are_ambiguous(self):
        aggregate = self._aggregate("counterevidence:aggregate", 99.0, BoundaryRole.END)
        strong_native = self._native(
            "counterevidence:native-strong", 100.0, BoundaryRole.END
        )
        weak_native = replace(
            self._native(
                "counterevidence:native-weak", 100.0, BoundaryRole.END,
                residual=4.0,
            ),
            # A real two-region direct trace is native evidence, but not an
            # observation-intrinsic source-wide coordinate authority.
            trace_coordinates_px=(0, 10),
            support_fraction=2.0 / 3.0,
            continuous_support_fraction=2.0 / 3.0,
        )
        facts = phase_observations._facts(
            (aggregate, strong_native, weak_native),
            registered_trace_positions_px=(0, 10, 20),
            relational_coordinate_candidate_masks={aggregate.observation_id: 8},
        )

        matches = self._match(facts, template(2))

        # The aggregate is impossible for internal END, but the two native
        # identities remain a real unresolved competition rather than allowing
        # the aggregate to erase the weaker native counterevidence.
        self.assertEqual(matches, ())
        by_id = {item.observation_id: item for item in facts}
        self.assertTrue(by_id[strong_native.observation_id].intrinsic_coordinate_basis)
        self.assertFalse(by_id[weak_native.observation_id].intrinsic_coordinate_basis)
        self.assertIsNone(by_id[weak_native.observation_id].potential_coordinate_role_mask)

    def test_outer_mask_uses_boundary_edge_identity_not_exterior_identity(self):
        outer = self._outer("identity", BoundaryRole.END)
        spec = template(2)

        exterior_only = potential_aggregate_coordinate_role_masks(
            spec,
            {outer.exterior_edge_observation_id},
            (),
            (outer,),
        )
        both_edges = potential_aggregate_coordinate_role_masks(
            spec,
            {
                outer.boundary_edge_observation_id,
                outer.exterior_edge_observation_id,
            },
            (),
            (outer,),
        )

        self.assertEqual(exterior_only, {})
        self.assertEqual(
            both_edges,
            {outer.boundary_edge_observation_id: 8},
        )

    def test_single_count_endpoints_and_fixed_four_bit_encoding_are_stable(self):
        start = self._outer("single-start", BoundaryRole.START)
        end = self._outer("single-end", BoundaryRole.END)
        masks = potential_aggregate_coordinate_role_masks(
            template(1),
            {
                start.boundary_edge_observation_id,
                end.boundary_edge_observation_id,
            },
            (),
            (start, end),
        )

        self.assertEqual(
            masks,
            {
                start.boundary_edge_observation_id: 1,
                end.boundary_edge_observation_id: 8,
            },
        )
        self.assertEqual(
            potential_aggregate_coordinate_role_masks(
                template(12),
                {
                    start.boundary_edge_observation_id,
                    end.boundary_edge_observation_id,
                },
                (),
                (start, end),
            ),
            masks,
        )
        self.assertTrue(potential_coordinate_role_matches(1, 0, 2))
        self.assertTrue(potential_coordinate_role_matches(8, 1, 2))
        self.assertFalse(potential_coordinate_role_matches(8, 1, 4))
        self.assertTrue(potential_coordinate_role_matches(8, 3, 4))
        self.assertFalse(potential_coordinate_role_matches(8, 3, 8))

    def test_existing_phase_anchor_ceiling_keeps_optional_mask_unknown(self):
        aggregate = self._aggregate("ceiling:aggregate", 100.0, BoundaryRole.END)
        captured_masks = []
        original_facts = phase_observations._facts

        def capture_facts(*args, **kwargs):
            captured_masks.append(
                kwargs.get("relational_coordinate_candidate_masks")
            )
            return original_facts(*args, **kwargs)

        with patch.object(
            phase_competition._observations,
            "_facts",
            side_effect=capture_facts,
        ):
            result = phase_competition.fit_template_phase(
                (aggregate,),
                template(2),
                sequence_measurement_sets=(
                    phase_sequence_measurement(
                        "ceiling:registered",
                        FiniteInterval(0.0, 300.0),
                    ),
                ),
                phase_anchor_authority_ceiling=((1, aggregate.observation_id),),
            )

        self.assertEqual(captured_masks, [None])
        self.assertEqual(
            result.competition_scopes[0].phase_anchor_authority_ceiling,
            ((1, aggregate.observation_id),),
        )

    def test_metadata_bound_is_admitted_before_fit_and_receipt_retains_cost(self):
        self.assertEqual(phase_fact_metadata_byte_bound(0), 1024)
        self.assertEqual(phase_fact_metadata_byte_bound(3), 1888)
        for invalid in (-1, True, 1.0):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    phase_fact_metadata_byte_bound(invalid)

        index = _PhaseMatchingIndex((), template(2).roles, ())
        cache_bound = phase_lattice_fit_cache_bytes(
            len(index.roles), MAX_PHASE_LATTICE_FIT_CACHE_ENTRIES
        )
        admitted_metadata = MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES - cache_bound
        preparation = _PhaseLinearFitPreparation(index, admitted_metadata)
        self.assertEqual(preparation.additional_temporary_bytes, admitted_metadata)

        with patch.object(
            phase_fitting,
            "_linear_fit",
            side_effect=AssertionError("fit body must not run"),
        ):
            with self.assertRaises(ValueError):
                _PhaseLinearFitPreparation(index, admitted_metadata + 1)

        empty_result = phase_competition.fit_template_phase((), template(2))
        self.assertEqual(
            empty_result.receipt.peak_temporary_bytes,
            phase_fact_metadata_byte_bound(0),
        )

    def test_nonempty_fit_receipt_tracks_metadata_delta_without_geometry_change(self):
        observations = tuple(
            replace(
                edge(f"receipt:{index}", coordinate),
                qualified_anchor_roles=(role,),
                polarity=1 if role == BoundaryRole.START else -1,
            )
            for index, (coordinate, role) in enumerate(
                (
                    (0.0, BoundaryRole.START),
                    (100.0, BoundaryRole.END),
                    (120.0, BoundaryRole.START),
                    (220.0, BoundaryRole.END),
                )
            )
        )
        measurement_sets = (
            phase_sequence_measurement(
                "receipt:registered",
                FiniteInterval(0.0, 300.0),
            ),
        )
        spec = template(2)
        metadata_bound = phase_fact_metadata_byte_bound(len(observations))
        delta = 123

        with patch.object(
            phase_competition._candidate_model,
            "phase_fact_metadata_byte_bound",
            return_value=metadata_bound,
        ):
            baseline = phase_competition.fit_template_phase(
                observations,
                spec,
                sequence_measurement_sets=measurement_sets,
            )
        with patch.object(
            phase_competition._candidate_model,
            "phase_fact_metadata_byte_bound",
            return_value=metadata_bound + delta,
        ):
            shifted = phase_competition.fit_template_phase(
                observations,
                spec,
                sequence_measurement_sets=measurement_sets,
            )

        self.assertEqual(baseline.status, shifted.status)
        self.assertIsNotNone(baseline.best)
        self.assertIsNotNone(shifted.best)
        assert baseline.best is not None
        assert shifted.best is not None
        self.assertEqual(
            baseline.best.binding_observation_ids,
            shifted.best.binding_observation_ids,
        )
        self.assertEqual(
            baseline.best.phase_lattice_fit.canonical_absolute_phase_px,
            shifted.best.phase_lattice_fit.canonical_absolute_phase_px,
        )
        self.assertEqual(
            shifted.receipt.peak_temporary_bytes
            - baseline.receipt.peak_temporary_bytes,
            delta,
        )


if __name__ == "__main__":
    unittest.main()
