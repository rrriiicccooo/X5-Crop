"""Contract tests for correlated W from adjacent complete native Frames.

These tests deliberately exercise the typed width/phase objects, not gold or
image data.  The connected route is allowed only when the ordinary complete
single/disjoint-pair and direct-lattice routes have not already closed W.
"""

from __future__ import annotations

from dataclasses import replace
import unittest

from tools.tests.template_test_support import phase_edge, phase_separator, phase_template
from tools.tests.source_scale_fixture_support import shared_source_geometry
from x5crop.detection.photo_geometry.template_frame_width import (
    SourceFrameWidthAuthorityBasis,
    apply_placement_source_frame_width,
    calibrate_source_frame_width,
    complete_frame_width_observations,
    connected_frame_width_chains,
)
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    DirectRoleAuthorityFact,
    DirectRoleBindingAuthority,
)
from x5crop.detection.photo_geometry.template_model import (
    ContactRelation,
    OverlapRelation,
    SeparatorRelation,
    SeparatorRelationKind,
    SequenceBindingUse,
)
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseFailureKind,
    PhaseFitStatus,
)
from x5crop.detection.photo_geometry.template_phase_competition import fit_template_phase
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from x5crop.formats import FramePhysicalSpec


class ConnectedNativeFrameWidthContractTest(unittest.TestCase):
    """A connected chain is a narrow physical proof, not a new donor class."""

    @staticmethod
    def _source() -> SourceScanGeometry:
        return shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

    @classmethod
    def _chain_fixture(
        cls,
        *,
        gap: float = 20.0,
        relation_kind: SeparatorRelationKind = SeparatorRelationKind.NORMAL,
        shared_middle_group: bool = True,
        missing_role_indices: tuple[int, ...] = (),
        partial_role_indices: tuple[int, ...] = (),
        ambiguous: bool = False,
    ):
        positions = (40.0, 140.0, 140.0 + gap, 240.0 + gap)
        edges = tuple(
            phase_edge(f"connected-chain:edge:{index}", coordinate)
            for index, coordinate in enumerate(positions)
        )
        band_gap = FiniteInterval(gap - 0.2, gap + 0.2)
        band = phase_separator(
            "connected-chain:separator:1",
            edges[1],
            edges[2],
            band_gap,
            region_count=2,
        )
        phase = fit_template_phase(
            edges,
            phase_template(2),
            separator_bands=(band,),
        )
        assert phase.best is not None
        # Keep the two observed native widths distinct while retaining the
        # same phase role centers and the same shared separator relation.
        edges = (
            edges[0],
            edges[1],
            replace(
                edges[2],
                full_position_interval_px=FiniteInterval(
                    positions[2] - 0.3,
                    positions[2] + 0.3,
                ),
            ),
            replace(
                edges[3],
                full_position_interval_px=FiniteInterval(
                    positions[3] - 0.2,
                    positions[3] + 0.6,
                ),
            ),
        )
        bindings = list(phase.best.role_bindings)
        groups = (
            ObservationId("connected-chain:outer-left"),
            ObservationId("connected-chain:middle"),
            ObservationId("connected-chain:middle")
            if shared_middle_group
            else ObservationId("connected-chain:inner-right"),
            ObservationId("connected-chain:outer-right"),
        )
        for index, binding in enumerate(bindings):
            assert binding is not None
            bindings[index] = replace(
                binding,
                evidence_group_id=groups[index],
                use=SequenceBindingUse.PHASE_ANCHOR,
            )
        # The fit model is kept on the measured native positions so the
        # SeparatorRelation checks its own positive gap exactly.
        model_intervals = tuple(
            binding.fit_position_interval_px
            for binding in bindings
            if binding is not None
        )
        model_full_intervals = tuple(
            binding.full_position_interval_px
            for binding in bindings
            if binding is not None
        )
        relation_delta = gap - 20.0
        relation = SeparatorRelation(
            relation_ordinal=1,
            kind=relation_kind,
            delta_interval_px=FiniteInterval.exact(relation_delta),
            canonical_delta_px=relation_delta,
            separator_band_observation_id=band.observation_id,
            end_edge_observation_id=edges[1].observation_id,
            next_start_edge_observation_id=edges[2].observation_id,
            signed_gap_interval_px=band_gap,
            canonical_signed_gap_px=gap,
        )
        fit = replace(
            phase.best,
            role_bindings=tuple(bindings),
            model_role_positions_px=positions,
            model_role_intervals_px=model_intervals,
            model_full_role_intervals_px=model_full_intervals,
            adjacency_relations=(relation,),
        )
        facts = []
        for role_index, binding in enumerate(bindings):
            assert binding is not None
            if role_index in missing_role_indices:
                bases = ()
                state = EvidenceState.UNAVAILABLE
                support_regions = 1
                traces = ()
            elif role_index in partial_role_indices:
                bases = (DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR,)
                state = EvidenceState.SUPPORTED
                support_regions = 2
                traces = (0, 10, 20)
            else:
                bases = (DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,)
                state = EvidenceState.SUPPORTED
                support_regions = 3
                traces = ()
            facts.append(
                DirectRoleAuthorityFact(
                    role_index=role_index,
                    lane_ordinal=role_index // 2 + 1,
                    role=(
                        BoundaryRole.START
                        if role_index % 2 == 0
                        else BoundaryRole.END
                    ),
                    observation_id=binding.observation_id,
                    evidence_group_id=binding.evidence_group_id,
                    independent_support_region_count=support_regions,
                    bases=bases,
                    blocking_material_conflict_ids=(),
                    state=state,
                    trace_coordinates_px=traces,
                )
            )
        direct_state = (
            EvidenceState.UNAVAILABLE
            if any(item.state != EvidenceState.SUPPORTED for item in facts)
            else EvidenceState.SUPPORTED
        )
        direct = DirectRoleBindingAuthority(
            state=direct_state,
            facts=tuple(facts),
            unsupported_role_indices=tuple(
                item.role_index
                for item in facts
                if item.state != EvidenceState.SUPPORTED
            ),
            reason=(
                None
                if direct_state == EvidenceState.SUPPORTED
                else "connected-chain fixture has unavailable direct role authority"
            ),
        )
        phase = replace(
            phase,
            best=fit,
            direct_role_binding_authority=direct,
            global_lattice_authority=None,
        )
        runner = None
        if ambiguous:
            runner = replace(fit, residual_sum_px=fit.residual_sum_px + 1.0)
            phase = replace(
                phase,
                status=PhaseFitStatus.AMBIGUOUS,
                failure_kind=PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS,
                ambiguity_reason="connected-chain fixture retains a runner",
                winner_basis=None,
                runner_up=runner,
            )
        source = cls._source()
        measured, incomplete = complete_frame_width_observations(
            phase,
            edges,
            source.width_state.extent_projection_px(),
        )
        return {
            "phase": phase,
            "runner": runner,
            "source": source,
            "edges": edges,
            "band": band,
            "bands": (band,),
            "measured": measured,
            "incomplete": incomplete,
            "relation": relation,
        }

    @staticmethod
    def _assert_no_connected_basis(testcase, authority) -> None:
        testcase.assertNotEqual(
            authority.basis,
            SourceFrameWidthAuthorityBasis.CONNECTED_COMPLETE_FRAMES,
        )
        testcase.assertEqual(authority.native_chain_adjacency_ordinals, ())

    def test_valid_chain_records_ordinal_and_hull_preserves_both_native_widths(self):
        fixture = self._chain_fixture()
        self.assertFalse(fixture["incomplete"])
        self.assertEqual(len(fixture["measured"]), 2)
        self.assertNotEqual(
            fixture["measured"][0][1].width_px,
            fixture["measured"][1][1].width_px,
        )
        self.assertEqual(
            connected_frame_width_chains(
                fixture["phase"].best,
                fixture["measured"],
                fixture["edges"],
                fixture["bands"],
            ),
            (1,),
        )

        calibrated, authority = calibrate_source_frame_width(
            fixture["source"],
            fixture["phase"],
            fixture["edges"],
            separator_bands=fixture["bands"],
        )
        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(authority.basis, SourceFrameWidthAuthorityBasis.CONNECTED_COMPLETE_FRAMES)
        self.assertEqual(authority.native_chain_adjacency_ordinals, (1,))
        evidence = authority.connected_native_evidence
        self.assertIsNotNone(evidence)
        assert evidence is not None
        self.assertEqual(evidence.input_width_state, fixture["source"].width_state)
        self.assertEqual(evidence.role_facts, fixture["phase"].direct_role_binding_authority.facts)
        self.assertEqual(evidence.native_edges, fixture["edges"])
        self.assertEqual(evidence.separator_bands, fixture["bands"])
        self.assertEqual(evidence.measurement.pairs, fixture["measured"])
        self.assertEqual(evidence.measurement.adjacency_ordinals, (1,))
        expected = FiniteInterval(
            min(pair.width_px.minimum for _ordinal, pair in fixture["measured"]),
            max(pair.width_px.maximum for _ordinal, pair in fixture["measured"]),
        )
        self.assertIsNotNone(authority.width_px)
        self.assertAlmostEqual(authority.width_px.minimum, expected.minimum)
        self.assertAlmostEqual(authority.width_px.maximum, expected.maximum)
        calibrated_width = calibrated.width_state.extent_projection_px()
        self.assertAlmostEqual(calibrated_width.minimum, expected.minimum)
        self.assertAlmostEqual(calibrated_width.maximum, expected.maximum)
        self.assertLess(expected.minimum, expected.maximum)

    def test_connected_proof_preserves_ambiguous_phase_and_runner(self):
        fixture = self._chain_fixture(ambiguous=True)
        calibrated, authority = calibrate_source_frame_width(
            fixture["source"],
            fixture["phase"],
            fixture["edges"],
            separator_bands=fixture["bands"],
        )
        self.assertEqual(authority.placement_scope.value, "retained_ambiguous_proposal")
        selected = apply_placement_source_frame_width(fixture["phase"], authority)
        self.assertEqual(selected.status, PhaseFitStatus.AMBIGUOUS)
        self.assertIs(selected.runner_up, fixture["runner"])
        self.assertIsNotNone(authority.width_px)
        calibrated_width = calibrated.width_state.extent_projection_px()
        self.assertAlmostEqual(calibrated_width.minimum, authority.width_px.minimum)
        self.assertAlmostEqual(calibrated_width.maximum, authority.width_px.maximum)

    def test_all_measured_separator_relation_kinds_are_admitted(self):
        for kind, gap in (
            (SeparatorRelationKind.NORMAL, 20.0),
            (SeparatorRelationKind.NARROW, 18.0),
            (SeparatorRelationKind.WIDE, 22.0),
        ):
            with self.subTest(kind=kind):
                fixture = self._chain_fixture(gap=gap, relation_kind=kind)
                self.assertEqual(
                    connected_frame_width_chains(
                        fixture["phase"].best,
                        fixture["measured"],
                        fixture["edges"],
                        fixture["bands"],
                    ),
                    (1,),
                )

    def test_missing_or_mismatched_separator_parent_is_not_a_chain(self):
        fixture = self._chain_fixture()
        fit = fixture["phase"].best
        self.assertEqual(
            connected_frame_width_chains(fit, fixture["measured"], fixture["edges"], ()),
            (),
        )
        mismatched = replace(
            fixture["band"],
            left_edge_observation_id=ObservationId("connected-chain:wrong-parent"),
        )
        self.assertEqual(
            connected_frame_width_chains(
                fit,
                fixture["measured"],
                fixture["edges"],
                (mismatched,),
            ),
            (),
        )

    def test_raw_alias_duplicate_edge_and_outer_group_are_rejected(self):
        fixture = self._chain_fixture()
        fit, measured, edges, bands = (
            fixture["phase"].best,
            fixture["measured"],
            fixture["edges"],
            fixture["bands"],
        )
        aliased_edges = list(edges)
        aliased_edges[2] = replace(
            aliased_edges[2],
            transition_ids=aliased_edges[0].transition_ids,
        )
        self.assertEqual(
            connected_frame_width_chains(fit, measured, tuple(aliased_edges), bands),
            (),
        )
        duplicate = (measured[0], (2, measured[0][1]))
        self.assertEqual(
            connected_frame_width_chains(fit, duplicate, edges, bands),
            (),
        )
        outer_alias = (
            measured[0],
            (
                measured[1][0],
                replace(
                    measured[1][1],
                    end_evidence_group_id=measured[0][1].start_evidence_group_id,
                ),
            ),
        )
        self.assertEqual(
            connected_frame_width_chains(fit, outer_alias, edges, bands),
            (),
        )

    def test_missing_native_role_and_partial_height_basis_do_not_promote(self):
        for label, kwargs in (
            ("missing", {"missing_role_indices": (3,)}),
            ("partial", {"partial_role_indices": (3,)}),
            ("partial_middle", {"partial_role_indices": (1,)}),
        ):
            with self.subTest(label=label):
                fixture = self._chain_fixture(**kwargs)
                _calibrated, authority = calibrate_source_frame_width(
                    fixture["source"],
                    fixture["phase"],
                    fixture["edges"],
                    separator_bands=fixture["bands"],
                )
                self._assert_no_connected_basis(self, authority)

    def test_nominal_contact_overlap_and_nonadjacent_pairs_do_not_promote(self):
        fixture = self._chain_fixture()
        fit = fixture["phase"].best
        measured, edges, bands = fixture["measured"], fixture["edges"], fixture["bands"]
        nominal = SeparatorRelation(
            relation_ordinal=1,
            kind=SeparatorRelationKind.NOMINAL,
            delta_interval_px=FiniteInterval.exact(0.0),
            canonical_delta_px=0.0,
        )
        nominal_fit = replace(fit, adjacency_relations=(nominal,))
        self.assertEqual(connected_frame_width_chains(nominal_fit, measured, edges, bands), ())

        contact_binding = replace(
            fit.role_bindings[1],
            evidence_group_id=fit.role_bindings[1].observation_id,
        )
        contact_bindings = list(fit.role_bindings)
        contact_bindings[1] = contact_binding
        contact_bindings[2] = replace(contact_binding)
        contact = ContactRelation(
            relation_ordinal=1,
            contact_observation_id=ObservationId("connected-chain:contact"),
            physical_edge_id=fit.role_bindings[1].observation_id,
            shared_edge_observation_id=fit.role_bindings[1].observation_id,
            delta_interval_px=FiniteInterval.exact(-20.0),
            canonical_delta_px=-20.0,
            supporting_observation_ids=(fit.role_bindings[1].observation_id,),
        )
        contact_fit = replace(
            fit,
            role_bindings=tuple(contact_bindings),
            model_role_positions_px=(40.0, 140.0, 140.0, 240.0),
            model_role_intervals_px=tuple(FiniteInterval.exact(value) for value in (40.0, 140.0, 140.0, 240.0)),
            model_full_role_intervals_px=tuple(FiniteInterval.exact(value) for value in (40.0, 140.0, 140.0, 240.0)),
            adjacency_relations=(contact,),
        )
        self.assertEqual(connected_frame_width_chains(contact_fit, measured, edges, bands), ())

        overlap = OverlapRelation(
            relation_ordinal=1,
            overlap_observation_id=ObservationId("connected-chain:overlap"),
            end_edge_observation_id=edges[1].observation_id,
            next_start_edge_observation_id=edges[2].observation_id,
            signed_gap_interval_px=FiniteInterval(-10.2, -9.8),
            canonical_signed_gap_px=-10.0,
            delta_interval_px=FiniteInterval(-30.2, -29.8),
            canonical_delta_px=-30.0,
            supporting_observation_ids=(edges[1].observation_id, edges[2].observation_id),
        )
        overlap_bindings = list(fit.role_bindings)
        overlap_bindings[2] = replace(
            overlap_bindings[2],
            evidence_group_id=ObservationId("connected-chain:overlap:next-start"),
        )
        overlap_fit = replace(
            fit,
            role_bindings=tuple(overlap_bindings),
            model_role_positions_px=(40.0, 140.0, 130.0, 230.0),
            model_role_intervals_px=tuple(FiniteInterval.exact(value) for value in (40.0, 140.0, 130.0, 230.0)),
            model_full_role_intervals_px=tuple(FiniteInterval.exact(value) for value in (40.0, 140.0, 130.0, 230.0)),
            adjacency_relations=(overlap,),
        )
        self.assertEqual(connected_frame_width_chains(overlap_fit, measured, edges, bands), ())
        self.assertEqual(
            connected_frame_width_chains(
                fit,
                (measured[0], (3, measured[1][1])),
                edges,
                bands,
            ),
            (),
        )

    def test_old_disjoint_and_single_frame_routes_remain_unchanged(self):
        disjoint = self._chain_fixture(shared_middle_group=False)
        _calibrated, disjoint_authority = calibrate_source_frame_width(
            disjoint["source"],
            disjoint["phase"],
            disjoint["edges"],
            separator_bands=disjoint["bands"],
        )
        self.assertEqual(
            disjoint_authority.basis,
            SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
        )
        self.assertEqual(disjoint_authority.native_chain_adjacency_ordinals, ())

        edges = (phase_edge("connected-chain:single:start", 40.0), phase_edge("connected-chain:single:end", 140.0))
        phase = fit_template_phase(edges, phase_template(1))
        assert phase.best is not None
        facts = tuple(
            DirectRoleAuthorityFact(
                role_index=index,
                lane_ordinal=index // 2 + 1,
                role=(
                    BoundaryRole.START
                    if index % 2 == 0
                    else BoundaryRole.END
                ),
                observation_id=binding.observation_id,
                evidence_group_id=binding.evidence_group_id,
                independent_support_region_count=3,
                bases=(DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,),
                blocking_material_conflict_ids=(),
                state=EvidenceState.SUPPORTED,
            )
            for index, binding in enumerate(phase.best.role_bindings)
            if binding is not None
        )
        single_phase = replace(
            phase,
            direct_role_binding_authority=DirectRoleBindingAuthority(
                state=EvidenceState.SUPPORTED,
                facts=facts,
                unsupported_role_indices=(),
                reason=None,
            ),
        )
        _calibrated, single_authority = calibrate_source_frame_width(
            self._source(), single_phase, edges, separator_bands=(),
        )
        self.assertEqual(single_authority.basis, SourceFrameWidthAuthorityBasis.COMPLETE_SINGLE_FRAME)
        self.assertEqual(single_authority.native_chain_adjacency_ordinals, ())


if __name__ == "__main__":
    unittest.main()
