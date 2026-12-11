from __future__ import annotations

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.tests.template_test_support import (
    calibrated_nominal_grid_prior,
    phase_sequence_measurement,
)
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis,
    BoundaryEdgeObservation,
    SeparatorBandObservation,
    SeparatorBandMeasurementBasis,
    SeparatorMaterialPolarity,
    SeparatorMaterialRegionObservation,
    SeparatorMaterialRegionState,
)
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_model import (
    PhaseLatticeAuthority,
    TemplateSpec,
)
from x5crop.detection.photo_geometry.template_phase_competition import fit_template_phase
from x5crop.detection.photo_geometry.template_phase_observations import _facts, _separator_terminal_phase_seeds
from x5crop.detection.photo_geometry.robust_line_fit import physical_line_region
from x5crop.detection.photo_geometry.template_pitch import (
    calibrate_template_source_pitch,
    close_separator_phase_hypothesis,
    resolve_separator_pitch_hypothesis,
    refine_placement_pitch_interval,
    TemplatePitchCalibration,
    _independent_separator_centers,
    compile_separator_pitch,
)
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseFailureKind,
    PhaseFitStatus,
)
from x5crop.domain import FiniteInterval, ObservationId, PositiveInterval


def edge(name: str, coordinate: float) -> BoundaryEdgeObservation:
    interval = FiniteInterval(coordinate - 1.0, coordinate + 1.0)
    return BoundaryEdgeObservation(
        observation_id=ObservationId(name),
        run_id=f"run:{name}",
        discovery_interval_px=interval,
        reference_trace_px=10.0,
        canonical_position_px=coordinate,
        fit_position_interval_px=interval,
        full_position_interval_px=interval,
        transition_ids=(ObservationId(f"transition:{name}"),),
        trace_coordinates_px=(0, 10, 20),
        polarity=1,
        support_fraction=1.0,
        continuous_support_fraction=1.0,
        fit_residual_px=0.0,
        canonical_direction_degrees=None,
        fit_direction_interval_degrees=None,
        full_direction_interval_degrees=None,
        measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        qualified_anchor_roles=(BoundaryRole.START,),
    )


def template() -> TemplateSpec:
    return TemplateSpec(
        template_id="pitch-template",
        frame_width_px=FiniteInterval(98.0, 102.0),
        pitch_px=FiniteInterval(118.0, 126.0),
        nominal_gap_px=FiniteInterval(18.0, 24.0),
        count=3,
        phase_lattice_authority=PhaseLatticeAuthority(
            period_px=FiniteInterval(118.0, 126.0),
            cycle_origin_px=0.0,
            minimum_slot_offset=-1,
            maximum_slot_offset=20,
        ),
    )


def separator(
    name: str,
    left: BoundaryEdgeObservation,
    right: BoundaryEdgeObservation,
) -> SeparatorBandObservation:
    material = tuple(
        SeparatorMaterialRegionObservation(
            region_index=index,
            sample_count=3,
            material_contrast_interval=FiniteInterval(2.0, 3.0),
            core_texture_interval=FiniteInterval(0.5, 0.75),
            state=SeparatorMaterialRegionState.SUPPORTED,
        )
        for index in range(3)
    )
    return SeparatorBandObservation(
        observation_id=ObservationId(name),
        left_edge_observation_id=left.observation_id,
        right_edge_observation_id=right.observation_id,
        left_run_id=left.run_id,
        right_run_id=right.run_id,
        measurement_basis=SeparatorBandMeasurementBasis.DIRECT_TRACE,
        material_polarity=SeparatorMaterialPolarity.DARK,
        gap_interval_px=FiniteInterval(
            right.fit_position_interval_px.minimum
            - left.fit_position_interval_px.maximum,
            right.fit_position_interval_px.maximum
            - left.fit_position_interval_px.minimum,
        ),
        transition_ids=(
            ObservationId(f"transition:{name}:left"),
            ObservationId(f"transition:{name}:right"),
        ),
        material_support_region_count=3,
        continuous_support_fraction=1.0,
        material_contrast=2.5,
        material_contrast_interval=FiniteInterval(2.0, 3.0),
        core_texture=0.625,
        core_texture_interval=FiniteInterval(0.5, 0.75),
        material_regions=material,
    )


class TemplatePitchContractTest(unittest.TestCase):
    def test_two_measured_gaps_keep_one_independent_terminal_and_allow_an_unknown_opposite(self):
        positions = (5, 105, 125, 225, 245, 345)
        traced = (0, 10, 20)
        edges = []
        direction_band = FiniteInterval(-0.5, 0.5)
        for i, position in enumerate(positions):
            original = edge(f"native:{i}", position)
            region = physical_line_region(tuple((trace, original.full_position_interval_px) for trace in traced),
                                          0.01, original.reference_trace_px)
            edges.append(replace(original, canonical_direction_degrees=0.0,
                                 fit_direction_interval_degrees=direction_band,
                                 full_direction_interval_degrees=direction_band,
                                 physical_line_region=region,
                                 qualified_anchor_roles=((BoundaryRole.START, BoundaryRole.END)[i % 2],)))
        bands = (separator("first-gap", edges[1], edges[2]), separator("second-gap", edges[3], edges[4]))
        facts = _facts(edges, registered_trace_positions_px=traced)
        self.assertTrue(all(fact.source_spanning_direct_line for fact in facts))
        args = (template(), FiniteInterval(0, 12), FiniteInterval(118, 126))
        band_ids = tuple(band.observation_id for band in bands)
        seeds = _separator_terminal_phase_seeds(bands, band_ids, facts[:-1], *args)
        self.assertEqual(len(seeds), 1)
        start = tuple((i, item.observation_id) for i, item in enumerate(edges[:-1]))
        self.assertEqual(seeds[0].required_bindings, start)
        correlated_terminal = replace(facts[0], evidence_group_id=facts[1].evidence_group_id)
        self.assertEqual(_separator_terminal_phase_seeds(bands, band_ids, (correlated_terminal, *facts[1:-1]), *args), ())
        end = (*start[1:], (5, edges[-1].observation_id))
        complete = (*start, end[-1])
        paired = _separator_terminal_phase_seeds(bands, band_ids, facts, *args)
        self.assertEqual({item.required_bindings for item in paired}, {start, end, complete})

    def test_two_observations_at_one_ordinal_cannot_create_an_independent_pitch_lattice(self):
        observations = tuple(edge(f"seam:{i}", value)
                             for i, value in enumerate((100, 120, 101, 121, 220, 240)))
        bands = tuple(separator(f"band:{i}", observations[2*i], observations[2*i+1]) for i in range(3))
        compiled = template()
        control = compile_separator_pitch(compiled, compiled, observations, bands[1:],
                                          holder_span_px=FiniteInterval(0, 340), max_lattice_hypotheses=100)
        self.assertIsNotNone(control.phase_hypothesis_px)
        for direction in (1, -1):
            with self.subTest(direction=direction):
                configured = replace(compiled, direction=direction)
                calibration = compile_separator_pitch(configured, configured, observations, bands,
                                                      holder_span_px=FiniteInterval(0, 340), max_lattice_hypotheses=100)
                self.assertIsNone(calibration.phase_authority_px)
                self.assertEqual(calibration.pitch_observation_ids, ())
                self.assertGreaterEqual(calibration.lattice_hypothesis_count, 2)

    def test_three_distinct_separator_ordinals_can_calibrate_absolute_phase(self):
        observations = tuple(edge(f"seam:{i}", value)
                             for i, value in enumerate((100, 120, 220, 240, 340, 360)))
        bands = tuple(separator(f"band:{i}", observations[2*i], observations[2*i+1]) for i in range(3))
        for direction in (1, -1):
            with self.subTest(direction=direction):
                compiled = replace(template(), count=4, direction=direction)
                calibration = compile_separator_pitch(compiled, compiled, observations, bands,
                                                      holder_span_px=FiniteInterval(0, 460), max_lattice_hypotheses=100)
                self.assertIsNotNone(calibration.phase_authority_px)
                self.assertEqual(calibration.direct_separator_ids, tuple(band.observation_id for band in bands))

    def test_correlated_material_positions_cannot_supply_independent_lattice_votes(self):
        observations = tuple(edge(f'edge:{index}',position)
                             for index,position in enumerate((100.0,120.0,220.0,240.0,340.0,360.0)))
        observations = tuple(replace(item,raw_evidence_group_id=ObservationId('shared-source'))
                             if index in (0,2) else item for index,item in enumerate(observations))
        bands = tuple(separator(f'band:{index}',observations[2*index],observations[2*index+1]) for index in range(3))
        centers = _independent_separator_centers(bands,{item.observation_id:item for item in observations},
                                                maximum_normal_gap_px=30.0)
        self.assertEqual(tuple(identity for identity,_ in centers),(bands[2].observation_id,))

    def test_partial_material_link_still_prevents_duplicate_lattice_votes(self):
        observations = tuple(edge(f'edge:{index}',position)
                             for index,position in enumerate((100.0,120.0,220.0,240.0,340.0,360.0,130.0)))
        observations = tuple(replace(item,raw_evidence_group_id=ObservationId('shared-source'))
                             if index in (2,6) else item for index,item in enumerate(observations))
        bands = tuple(separator(f'band:{index}',observations[2*index],observations[2*index+1]) for index in range(3))
        weak = separator('partial-link',observations[1],observations[6])
        weak = replace(weak,material_support_region_count=2,material_regions=weak.material_regions[:2])
        centers = _independent_separator_centers((*bands,weak),{item.observation_id:item for item in observations},
                                                maximum_normal_gap_px=30.0)
        self.assertEqual(tuple(identity for identity,_ in centers),(bands[2].observation_id,))

    def test_lane_preserves_phase_producer_bounds_without_retry(self) -> None:
        from tools.tests.template_runtime_test_support import runtime_lane, three_frame_separator_field
        from x5crop.configuration.registry import get_detection_configuration
        from x5crop.detection.photo_geometry.lane_preparation import prepare_template_lane

        owner = "x5crop.detection.photo_geometry.lane_preparation."
        fits = []

        def measured_fit(observations, compiled, **kwargs):
            phase = fit_template_phase(observations, compiled, **kwargs)
            if len(fits) + 1 == bound_pass:
                phase = replace(
                    phase, status=PhaseFitStatus.BOUND_EXCEEDED,
                    best=None, runner_up=None, winner_basis=None,
                    retained_proposal_basis=None,
                    failure_kind=PhaseFailureKind.HYPOTHESIS_BOUND_EXCEEDED,
                    ambiguity_reason=f"phase pass {bound_pass} producer bound exceeded",
                    best_phase_candidate_authority_projection=None,
                    runner_phase_candidate_authority_projection=None,
                    _terminal_diagnostic=None,
                    _native_phase_retention=None,
                    _source_clipped_phase_retention=None,
                )
            fits.append(phase)
            return phase

        def proposed_pitch(compiled, _phase, _edges, bands, **_kwargs):
            band_ids = tuple(band.observation_id for band in bands
                             if band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE)
            self.assertEqual(len(band_ids), 2)
            return TemplatePitchCalibration(
                compiled, None, FiniteInterval(40.0, 41.0),
                band_ids, (), 1, False,
            )

        for bound_pass in (1, 2, 3):
            with self.subTest(bound_pass=bound_pass):
                fits.clear()
                with (
                    patch(owner + "fit_template_phase", side_effect=measured_fit) as fit,
                    patch(owner + "calibrate_template_source_pitch", side_effect=proposed_pitch) as calibrate,
                    patch(owner + "fit_template_phase_candidate_with_adjacency_relations") as retry,
                ):
                    prepared = prepare_template_lane(
                        three_frame_separator_field(),
                        runtime_lane(), layout="horizontal", output_slot_count=3,
                        measurement_slot_count=6, configuration=get_detection_configuration("135"),
                    )
                self.assertEqual(fit.call_count, bound_pass)
                if bound_pass == 1:
                    calibrate.assert_not_called()
                retry.assert_not_called()
                phase = prepared.phase_competition
                self.assertEqual(phase.status, PhaseFitStatus.BOUND_EXCEEDED)
                self.assertEqual(phase.failure_kind, PhaseFailureKind.HYPOTHESIS_BOUND_EXCEEDED)
                self.assertEqual(phase.ambiguity_reason, fits[-1].ambiguity_reason)
                self.assertIsNone(phase.best)
                self.assertIsNone(phase.runner_up)
                self.assertIsNone(phase.winner_basis)
                self.assertEqual(phase.receipt.phase_hypothesis_count,
                    sum(item.receipt.phase_hypothesis_count for item in fits))
                self.assertEqual(phase.receipt.fit_pass_count,
                    sum(item.receipt.fit_pass_count for item in fits))

    def test_raw_resolved_role_ordinals_cannot_authorize_source_pitch(self) -> None:
        compiled = template()
        observations = (edge("start:1", 40.0), edge("start:2", 160.0), edge("start:3", 280.0))
        phase = fit_template_phase(observations, compiled)
        self.assertEqual(phase.status, PhaseFitStatus.RESOLVED)
        self.assertIsNone(phase.best_phase_candidate_authority_projection)
        calibrated = calibrate_template_source_pitch(
            compiled,
            phase,
            observations,
        )
        self.assertIs(calibrated.template, compiled)
        self.assertIsNone(calibrated.phase_authority_px)
        self.assertEqual(calibrated.pitch_observation_ids, ())

    def test_full_same_role_ranges_refine_only_the_original_placement(self) -> None:
        compiled = template()
        observations = tuple(
            replace(edge(f"full-start:{index}", coordinate),
                full_position_interval_px=FiniteInterval(coordinate - 4.0, coordinate + 4.0))
            for index, coordinate in enumerate((40.0, 160.0, 280.0))
        )
        phase = fit_template_phase(observations, compiled)
        calibrated = calibrate_template_source_pitch(compiled, phase, observations)
        self.assertIs(calibrated.template, compiled)
        refined = refine_placement_pitch_interval(
            tuple((BoundaryRole.START, index, item.effective_full_position_interval_px)
                  for index, item in enumerate(observations)),
            canonical_pitch=120.0, pitch_authority=compiled.pitch_px, direction=1,
            prefixes=(FiniteInterval.exact(0.0),) * 3)
        self.assertEqual(refined, FiniteInterval(118.0, 124.0))
        self.assertEqual(tuple(item.fit_position_interval_px for item in observations),
                         tuple(FiniteInterval(x - 1.0, x + 1.0) for x in (40.0, 160.0, 280.0)))

    def test_separator_pitch_uses_full_physical_centers_without_granting_phase(self) -> None:
        compiled = template()
        phase_edges = tuple(edge(f"phase-full:{index}", x)
                            for index, x in enumerate((40.0, 160.0, 280.0)))
        phase = fit_template_phase(phase_edges, compiled)
        band_edges = tuple(
            replace(edge(f"band-full:{index}", x),
                    full_position_interval_px=FiniteInterval(x - 4.0, x + 4.0))
            for index, x in enumerate((140.0, 160.0, 260.0, 280.0))
        )
        bands = (separator("full-separator:1", *band_edges[:2]),
                 separator("full-separator:2", *band_edges[2:]))
        calibrated = calibrate_template_source_pitch(
            compiled, phase, (*phase_edges, *band_edges), bands)
        self.assertEqual(calibrated.template.pitch_px, PositiveInterval(112.0, 128.0))
        self.assertEqual(calibrated.phase_hypothesis_px, FiniteInterval(31.0, 49.0))
        self.assertIsNone(calibrated.phase_authority_px)
        self.assertEqual(calibrated.lattice_hypothesis_count, 1)
        self.assertEqual(calibrated.direct_separator_ids,
                         tuple(band.observation_id for band in bands))
        self.assertEqual(tuple(item.canonical_position_px for item in band_edges),
                         (140.0, 160.0, 260.0, 280.0))

    def test_one_advance_or_discrete_advances_do_not_rewrite_prior(self) -> None:
        compiled = template()
        two = (edge("two:1", 40.0), edge("two:2", 160.0))
        phase = fit_template_phase(two, compiled)
        self.assertIs(
            calibrate_template_source_pitch(compiled, phase, two).template,
            compiled,
        )

    def test_two_separator_locations_narrow_pitch_without_owning_phase(self) -> None:
        compiled = template()
        phase_edges = (edge("phase:1", 40.0), edge("phase:2", 160.0))
        phase = fit_template_phase(phase_edges, compiled)
        band_edges = (
            edge("band:1:left", 144.0),
            edge("band:1:right", 156.0),
            edge("band:2:left", 260.0),
            edge("band:2:right", 272.0),
        )
        bands = (
            separator("separator:1", band_edges[0], band_edges[1]),
            separator("separator:2", band_edges[2], band_edges[3]),
        )
        calibrated = calibrate_template_source_pitch(
            compiled,
            phase,
            (*phase_edges, *band_edges),
            bands,
        )
        self.assertEqual(calibrated.template.pitch_px.minimum, 114.0)
        self.assertEqual(calibrated.template.pitch_px.maximum, 118.0)
        self.assertEqual(
            calibrated.template.gap_prior_px,
            FiniteInterval(12.0, 20.0),
        )
        self.assertIsNone(calibrated.phase_authority_px)
        self.assertIsNotNone(calibrated.phase_hypothesis_px)
        self.assertEqual(
            calibrated.direct_separator_ids,
            (ObservationId("separator:1"), ObservationId("separator:2")),
        )
        assert calibrated.phase_hypothesis_px is not None
        raw_independent = fit_template_phase(
            (phase_edges[0], *band_edges),
            calibrated.template,
            separator_bands=bands,
            phase_authority_px=calibrated.phase_hypothesis_px,
        )
        self.assertEqual(raw_independent.status, PhaseFitStatus.RESOLVED)
        self.assertIsNone(close_separator_phase_hypothesis(calibrated, raw_independent))
        measurements = (
            phase_sequence_measurement("pitch-closure", FiniteInterval(0.0, 400.0)),
        )
        prior = calibrated_nominal_grid_prior(calibrated.template)
        independently_closed = fit_template_phase(
            (phase_edges[0], *band_edges),
            calibrated.template,
            separator_bands=bands,
            phase_authority_px=calibrated.phase_hypothesis_px,
            sequence_measurement_sets=measurements,
            calibrated_nominal_grid_prior=prior,
        )
        self.assertEqual(
            close_separator_phase_hypothesis(
                calibrated,
                independently_closed,
            ),
            calibrated.phase_hypothesis_px,
        )
        shared = ObservationId('correlated-source')
        weak_alias = replace(bands[0],observation_id=ObservationId('a-weak-material'),
                             material_support_region_count=2,material_regions=bands[0].material_regions[:2])
        correlated = fit_template_phase(
            (replace(phase_edges[0],raw_evidence_group_id=shared),
             replace(band_edges[0],raw_evidence_group_id=shared),*band_edges[1:]),
            calibrated.template,separator_bands=(weak_alias,*bands),
            phase_authority_px=calibrated.phase_hypothesis_px,
            sequence_measurement_sets=measurements,calibrated_nominal_grid_prior=prior)
        self.assertEqual(correlated.status,PhaseFitStatus.RESOLVED)
        self.assertTrue(correlated.best_phase_candidate_authority_projection.eligible)
        self.assertIsNone(close_separator_phase_hypothesis(calibrated,correlated))
        material_alias_only = fit_template_phase(
            band_edges,calibrated.template,separator_bands=(weak_alias,*bands),
            phase_authority_px=calibrated.phase_hypothesis_px,
            sequence_measurement_sets=measurements,calibrated_nominal_grid_prior=prior)
        self.assertEqual(material_alias_only.status,PhaseFitStatus.RESOLVED)
        self.assertTrue(material_alias_only.best_phase_candidate_authority_projection.eligible)
        self.assertIsNone(close_separator_phase_hypothesis(calibrated,material_alias_only))
        weak_independent = fit_template_phase(
            (
                replace(
                    phase_edges[0],
                    trace_coordinates_px=(0, 10),
                    support_fraction=2.0 / 3.0,
                    continuous_support_fraction=2.0 / 3.0,
                ),
                *band_edges,
            ),
            calibrated.template,
            separator_bands=bands,
            phase_authority_px=calibrated.phase_hypothesis_px,
            sequence_measurement_sets=measurements,
            calibrated_nominal_grid_prior=prior,
        )
        self.assertIsNone(close_separator_phase_hypothesis(calibrated, weak_independent))
        weak_withheld = resolve_separator_pitch_hypothesis(
            calibrated, weak_independent, original_template=compiled
        )
        self.assertTrue(weak_withheld.pitch_hypothesis_withheld)
        self.assertIs(weak_withheld.template, compiled)
        lattice_self_fit = fit_template_phase(
            band_edges,
            calibrated.template,
            separator_bands=bands,
            phase_authority_px=calibrated.phase_hypothesis_px,
            sequence_measurement_sets=measurements,
            calibrated_nominal_grid_prior=prior,
        )
        self.assertEqual(lattice_self_fit.status, PhaseFitStatus.RESOLVED)
        self.assertIsNone(
            close_separator_phase_hypothesis(calibrated, lattice_self_fit)
        )
        withheld = resolve_separator_pitch_hypothesis(
            calibrated, lattice_self_fit, original_template=compiled)
        self.assertIs(withheld.template, compiled)
        self.assertTrue(withheld.pitch_hypothesis_withheld)
        self.assertEqual(withheld.pitch_observation_ids, ())
        self.assertEqual(withheld.direct_separator_ids, calibrated.direct_separator_ids)
        self.assertEqual(withheld.phase_hypothesis_px, calibrated.phase_hypothesis_px)
        self.assertIsNone(close_separator_phase_hypothesis(withheld, independently_closed))
        self.assertIs(resolve_separator_pitch_hypothesis(
            calibrated, independently_closed, original_template=compiled), calibrated)
        bounded = replace(lattice_self_fit, status=PhaseFitStatus.BOUND_EXCEEDED,
            best=None, runner_up=None, winner_basis=None,
            failure_kind=PhaseFailureKind.HYPOTHESIS_BOUND_EXCEEDED,
            ambiguity_reason="producer bound exceeded",
            best_phase_candidate_authority_projection=None,
            runner_phase_candidate_authority_projection=None,
            _native_phase_retention=None)
        self.assertIs(resolve_separator_pitch_hypothesis(
            calibrated, bounded, original_template=compiled), calibrated)
        with self.assertRaisesRegex(ValueError, "template identity"):
            resolve_separator_pitch_hypothesis(calibrated, lattice_self_fit,
                original_template=replace(compiled, template_id="another-template"))
        incompatible = replace(
            calibrated,
            phase_hypothesis_px=FiniteInterval(1_000.0, 1_010.0),
        )
        independently_resolved = fit_template_phase(
            (phase_edges[0], *band_edges),
            calibrated.template,
            separator_bands=bands,
        )
        self.assertIsNone(
            close_separator_phase_hypothesis(
                incompatible,
                independently_resolved,
            )
        )

    def test_three_separator_locations_close_absolute_phase(self) -> None:
        compiled = replace(template(), count=4)
        phase_edges = (edge("phase:1", 40.0), edge("phase:2", 160.0))
        phase = fit_template_phase(phase_edges, compiled)
        band_edges = (
            edge("band:1:left", 144.0),
            edge("band:1:right", 156.0),
            edge("band:2:left", 264.0),
            edge("band:2:right", 276.0),
            edge("band:3:left", 384.0),
            edge("band:3:right", 396.0),
        )
        bands = (
            separator("separator:1", band_edges[0], band_edges[1]),
            separator("separator:2", band_edges[2], band_edges[3]),
            separator("separator:3", band_edges[4], band_edges[5]),
        )

        calibrated = calibrate_template_source_pitch(
            compiled,
            phase,
            (*phase_edges, *band_edges),
            bands,
            holder_span_px=FiniteInterval(0.0, 520.0),
        )

        self.assertIsNotNone(calibrated.phase_authority_px)
        self.assertIsNone(calibrated.phase_hypothesis_px)
        self.assertEqual(
            calibrated.direct_separator_ids,
            (
                ObservationId("separator:1"),
                ObservationId("separator:2"),
                ObservationId("separator:3"),
            ),
        )

    def test_two_distant_separators_in_long_strip_do_not_own_absolute_phase(
        self,
    ) -> None:
        compiled = replace(template(), count=6)
        phase_edges = (
            edge("long:phase:start", 40.0),
            edge("long:phase:end", 640.0),
        )
        phase = fit_template_phase(phase_edges, compiled)
        band_edges = (
            edge("long:band:1:left", 144.0),
            edge("long:band:1:right", 156.0),
            edge("long:band:4:left", 510.0),
            edge("long:band:4:right", 522.0),
        )
        bands = (
            separator("long:separator:1", band_edges[0], band_edges[1]),
            separator("long:separator:4", band_edges[2], band_edges[3]),
        )

        calibrated = calibrate_template_source_pitch(
            compiled,
            phase,
            (*phase_edges, *band_edges),
            bands,
            holder_span_px=FiniteInterval(0.0, 800.0),
        )

        self.assertFalse(calibrated.bound_exceeded)
        self.assertIsNone(calibrated.phase_authority_px)
        self.assertIsNone(calibrated.phase_hypothesis_px)
        self.assertEqual(calibrated.direct_separator_ids, ())
        self.assertGreater(calibrated.lattice_hypothesis_count, 0)

    def test_separator_pitch_ignores_off_corridor_material(self) -> None:
        compiled = template()
        phase_edges = (edge("phase:near:1", 40.0), edge("phase:near:2", 160.0))
        phase = fit_template_phase(phase_edges, compiled)
        band_edges = (
            edge("near:1:left", 144.0),
            edge("near:1:right", 156.0),
            edge("near:2:left", 260.0),
            edge("near:2:right", 272.0),
            edge("far:left", 998.0),
            edge("far:right", 1010.0),
        )
        bands = (
            separator("separator:near:1", band_edges[0], band_edges[1]),
            separator("separator:near:2", band_edges[2], band_edges[3]),
            separator("separator:far", band_edges[4], band_edges[5]),
        )
        calibrated = calibrate_template_source_pitch(
            compiled,
            phase,
            (*phase_edges, *band_edges),
            bands,
        )
        self.assertEqual(calibrated.template.pitch_px.minimum, 114.0)
        self.assertEqual(calibrated.template.pitch_px.maximum, 118.0)

    def test_holder_containment_selects_one_unlabelled_separator_lattice(
        self,
    ) -> None:
        compiled = TemplateSpec(
            template_id="holder-lattice",
            frame_width_px=FiniteInterval(98.0, 102.0),
            pitch_px=FiniteInterval(118.0, 132.0),
            nominal_gap_px=FiniteInterval(16.0, 34.0),
            count=3,
            phase_lattice_authority=PhaseLatticeAuthority(
                period_px=FiniteInterval(118.0, 132.0),
                cycle_origin_px=0.0,
                minimum_slot_offset=-1,
                maximum_slot_offset=3,
            ),
        )
        phase_edges = (edge("holder:phase:1", 40.0), edge("holder:phase:2", 160.0))
        phase = fit_template_phase(phase_edges, compiled)
        band_edges = (
            edge("holder:false:left", 15.0),
            edge("holder:false:right", 25.0),
            edge("holder:true:1:left", 144.0),
            edge("holder:true:1:right", 156.0),
            edge("holder:true:2:left", 264.0),
            edge("holder:true:2:right", 276.0),
        )
        bands = (
            separator("separator:holder:false", band_edges[0], band_edges[1]),
            separator("separator:holder:true:1", band_edges[2], band_edges[3]),
            separator("separator:holder:true:2", band_edges[4], band_edges[5]),
        )

        ambiguous = calibrate_template_source_pitch(
            compiled,
            phase,
            (*phase_edges, *band_edges),
            bands,
        )
        self.assertIs(ambiguous.template, compiled)
        self.assertIsNone(ambiguous.phase_authority_px)
        self.assertIsNone(ambiguous.phase_hypothesis_px)

        calibrated = calibrate_template_source_pitch(
            compiled,
            phase,
            (*phase_edges, *band_edges),
            bands,
            holder_span_px=FiniteInterval(0.0, 400.0),
        )
        self.assertEqual(calibrated.template.pitch_px.minimum, 118.0)
        self.assertEqual(calibrated.template.pitch_px.maximum, 122.0)
        self.assertIsNone(calibrated.phase_authority_px)
        self.assertIsNotNone(calibrated.phase_hypothesis_px)
        self.assertEqual(
            calibrated.direct_separator_ids,
            (
                ObservationId("separator:holder:true:1"),
                ObservationId("separator:holder:true:2"),
            ),
        )
        rebound = fit_template_phase(
            (*phase_edges, *band_edges),
            calibrated.template,
            separator_bands=bands,
            holder_span_px=FiniteInterval(0.0, 400.0),
        )
        self.assertIsNotNone(rebound.best)

    def test_one_or_discretely_ambiguous_separator_does_not_calibrate(self) -> None:
        compiled = template()
        phase_edges = (edge("phase:ambiguous:1", 40.0), edge("phase:ambiguous:2", 160.0))
        phase = fit_template_phase(phase_edges, compiled)
        one_edges = (edge("one:left", 144.0), edge("one:right", 156.0))
        one_band = (separator("separator:one", *one_edges),)
        self.assertIs(
            calibrate_template_source_pitch(
                compiled,
                phase,
                (*phase_edges, *one_edges),
                one_band,
            ).template,
            compiled,
        )

        ambiguous_edges = (
            edge("ambiguous:left:1", 139.0),
            edge("ambiguous:right:1", 149.0),
            edge("ambiguous:left:2", 151.0),
            edge("ambiguous:right:2", 161.0),
            edge("ambiguous:second:left", 264.0),
            edge("ambiguous:second:right", 276.0),
        )
        ambiguous_bands = (
            separator("separator:ambiguous:1", ambiguous_edges[0], ambiguous_edges[1]),
            separator("separator:ambiguous:2", ambiguous_edges[2], ambiguous_edges[3]),
            separator("separator:ambiguous:second", ambiguous_edges[4], ambiguous_edges[5]),
        )
        self.assertIs(
            calibrate_template_source_pitch(
                compiled,
                phase,
                (*phase_edges, *ambiguous_edges),
                ambiguous_bands,
            ).template,
            compiled,
        )

    def test_separator_lattice_bound_overflow_is_explicit(self) -> None:
        compiled = replace(template(), count=4)
        phase_edges = (
            edge("bound:phase:1", 40.0),
            edge("bound:phase:2", 160.0),
        )
        phase = fit_template_phase(phase_edges, compiled)
        band_edges = tuple(
            edge(f"bound:band:{index}", coordinate)
            for index, coordinate in enumerate(
                (144.0, 156.0, 264.0, 276.0, 384.0, 396.0)
            )
        )
        bands = tuple(
            separator(
                f"separator:bound:{index}",
                band_edges[2 * index],
                band_edges[2 * index + 1],
            )
            for index in range(3)
        )
        calibration = calibrate_template_source_pitch(
            compiled,
            phase,
            (*phase_edges, *band_edges),
            bands,
            max_lattice_hypotheses=1,
        )
        self.assertTrue(calibration.bound_exceeded)
        self.assertIs(calibration.template, compiled)
        self.assertIsNone(calibration.phase_authority_px)
        self.assertEqual(calibration.direct_separator_ids, ())
        self.assertGreater(calibration.lattice_hypothesis_count, 1)

    def test_impossible_holder_mapping_stays_unresolved_without_bad_interval(self) -> None:
        compiled = template()
        phase_edges = (
            edge("small-holder:phase:1", 40.0),
            edge("small-holder:phase:2", 160.0),
        )
        phase = fit_template_phase(phase_edges, compiled)
        band_edges = (
            edge("small-holder:band:1:left", 144.0),
            edge("small-holder:band:1:right", 156.0),
            edge("small-holder:band:2:left", 264.0),
            edge("small-holder:band:2:right", 276.0),
        )
        bands = (
            separator("small-holder:separator:1", *band_edges[:2]),
            separator("small-holder:separator:2", *band_edges[2:]),
        )
        calibration = calibrate_template_source_pitch(
            compiled,
            phase,
            (*phase_edges, *band_edges),
            bands,
            holder_span_px=FiniteInterval(0.0, 100.0),
        )
        self.assertFalse(calibration.bound_exceeded)
        self.assertIs(calibration.template, compiled)
        self.assertIsNone(calibration.phase_authority_px)


if __name__ == "__main__":
    unittest.main()
