from __future__ import annotations

from dataclasses import replace
from copy import deepcopy
from unittest.mock import patch

from tools.regression.report_validation import _validate_separator_material_states
from tools.tests.photo_geometry_support import *
from x5crop.report.read_models import typed_read_model
from x5crop.detection.photo_geometry.sequence_direction_measurement import (
    sequence_run_direction_measurement,
)
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState


class BoundaryMeasurementContractTest(unittest.TestCase):
    def test_role_qualified_continuous_bend_requires_unanimous_role_relation(
        self,
    ) -> None:
        traces = (0, 100, 200, 300, 400)
        coordinates = (100.0, 101.0, 100.0, 101.0, 114.0)

        def transition(index: int) -> PhotoBoundaryTransition:
            coordinate = coordinates[index]
            return PhotoBoundaryTransition(
                transition_id=ObservationId(f"continuous-bend:{index}"),
                query_id="query:continuous-bend",
                trace_ordinal=index,
                trace_coordinate_px=traces[index],
                canonical_coordinate_px=coordinate,
                localization_interval_px=FiniteInterval(
                    coordinate - 0.1,
                    coordinate + 0.1,
                ),
                physical_position_interval_px=FiniteInterval(
                    coordinate - 0.1,
                    coordinate + 0.1,
                ),
                gradient_z=10.0,
                tone_z=10.0,
                texture_z=1.0,
                left_tone_mean=1.0,
                right_tone_mean=20.0,
                left_texture_mean=1.0,
                right_texture_mean=4.0,
                polarity=1,
                peak_width_px=1.0,
                prominence=10.0,
                local_noise=0.0,
            )

        values = tuple(transition(index) for index in range(len(traces)))
        run = ProfileRun(
            run_id="continuous-bend",
            coordinate_interval_px=FiniteInterval(99.0, 115.0),
            transition_ids=tuple(item.transition_id for item in values),
            trace_coordinates_px=traces,
            role_hint=None,
            qualified_anchor_roles=(BoundaryRole.START,),
            support_fraction=1.0,
            continuous_support_fraction=1.0,
            fit_residual_px=1.0,
            evidence_strength=20.0,
            pair_qualified=True,
        )
        profile = BasicAxisProfile("sequence", 300, traces, (run,))

        edges = build_sequence_edge_observations(
            profile,
            {str(item.transition_id): item for item in values},
            queried_trace_coordinates_px=profile.trace_coordinates_px,
            reference_trace_px=200.0,
            boundary_axis_scale_px_per_mm=PositiveInterval(10.0, 10.0),
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )

        self.assertEqual(len(edges), 1)
        self.assertEqual(
            edges[0].transition_ids,
            tuple(item.transition_id for item in values[:-1]),
        )
        self.assertEqual(edges[0].trace_coordinates_px, traces[:-1])
        self.assertIsNone(edges[0].canonical_direction_degrees)
        self.assertIsNone(edges[0].fit_direction_interval_degrees)
        self.assertIsNone(edges[0].full_direction_interval_degrees)

        inconsistent = (
            replace(
                values[0],
                left_texture_mean=4.0,
                right_texture_mean=1.0,
            ),
            *values[1:],
        )
        edges = build_sequence_edge_observations(
            profile,
            {str(item.transition_id): item for item in inconsistent},
            queried_trace_coordinates_px=profile.trace_coordinates_px,
            reference_trace_px=200.0,
            boundary_axis_scale_px_per_mm=PositiveInterval(10.0, 10.0),
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )

        self.assertEqual(edges, ())

    def test_unqualified_bend_does_not_create_sequence_authority(self) -> None:
        traces = (0, 100, 200, 300)
        values = tuple(
            PhotoBoundaryTransition(
                transition_id=ObservationId(f"unqualified-bend:{index}"),
                query_id="query:unqualified-bend",
                trace_ordinal=index,
                trace_coordinate_px=trace,
                canonical_coordinate_px=coordinate,
                localization_interval_px=FiniteInterval(
                    coordinate - 0.1,
                    coordinate + 0.1,
                ),
                physical_position_interval_px=FiniteInterval(
                    coordinate - 0.1,
                    coordinate + 0.1,
                ),
                gradient_z=10.0,
                tone_z=10.0,
                texture_z=1.0,
                left_tone_mean=1.0,
                right_tone_mean=20.0,
                left_texture_mean=1.0,
                right_texture_mean=4.0,
                polarity=1,
                peak_width_px=1.0,
                prominence=10.0,
                local_noise=0.0,
            )
            for index, (trace, coordinate) in enumerate(
                zip(traces, (100.0, 101.0, 100.0, 101.0), strict=True)
            )
        )
        run = ProfileRun(
            run_id="unqualified-bend",
            coordinate_interval_px=FiniteInterval(99.0, 102.0),
            transition_ids=tuple(item.transition_id for item in values),
            trace_coordinates_px=traces,
            role_hint=None,
            qualified_anchor_roles=(),
            support_fraction=1.0,
            continuous_support_fraction=1.0,
            fit_residual_px=1.0,
            evidence_strength=20.0,
            pair_qualified=False,
        )

        edges = build_sequence_edge_observations(
            BasicAxisProfile("sequence", 300, traces, (run,)),
            {str(item.transition_id): item for item in values},
            queried_trace_coordinates_px=traces,
            reference_trace_px=150.0,
            boundary_axis_scale_px_per_mm=PositiveInterval(10.0, 10.0),
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )

        self.assertEqual(edges, ())

    def test_impossible_sequence_family_skips_robust_refit(self) -> None:
        def transition(
            identity: str,
            *,
            trace_ordinal: int,
            trace: int,
            coordinate: float,
        ) -> PhotoBoundaryTransition:
            return PhotoBoundaryTransition(
                transition_id=ObservationId(identity),
                query_id="query:impossible-family",
                trace_ordinal=trace_ordinal,
                trace_coordinate_px=trace,
                canonical_coordinate_px=coordinate,
                localization_interval_px=FiniteInterval(
                    coordinate - 0.5,
                    coordinate + 0.5,
                ),
                physical_position_interval_px=FiniteInterval(
                    coordinate - 0.5,
                    coordinate + 0.5,
                ),
                gradient_z=10.0,
                tone_z=1.0,
                texture_z=1.0,
                left_tone_mean=10.0,
                right_tone_mean=20.0,
                left_texture_mean=1.0,
                right_texture_mean=2.0,
                polarity=-1,
                peak_width_px=1.0,
                prominence=10.0,
                local_noise=0.0,
            )

        values = (
            transition("family:left:0", trace_ordinal=0, trace=0, coordinate=100.0),
            transition("family:left:1", trace_ordinal=1, trace=10, coordinate=100.0),
            transition("family:right:0", trace_ordinal=2, trace=20, coordinate=200.0),
            transition("family:right:1", trace_ordinal=3, trace=30, coordinate=200.0),
        )
        transitions = {str(item.transition_id): item for item in values}

        def run(name: str, selected: tuple[int, int]) -> ProfileRun:
            chosen = tuple(values[index] for index in selected)
            return ProfileRun(
                run_id=name,
                coordinate_interval_px=FiniteInterval(
                    min(item.coordinate_px for item in chosen) - 0.5,
                    max(item.coordinate_px for item in chosen) + 0.5,
                ),
                transition_ids=tuple(item.transition_id for item in chosen),
                trace_coordinates_px=tuple(
                    item.trace_coordinate_px for item in chosen
                ),
                role_hint=None,
                qualified_anchor_roles=(BoundaryRole.START,),
                support_fraction=0.5,
                continuous_support_fraction=0.5,
                fit_residual_px=0.0,
                evidence_strength=10.0,
                pair_qualified=True,
            )

        profile = BasicAxisProfile(
            "sequence",
            300,
            (0, 10, 20, 30),
            (run("family:left", (0, 1)), run("family:right", (2, 3))),
        )
        with (
            patch("x5crop.detection.photo_geometry.sequence_edge_families.fit_transition_line") as robust_refit,
            patch("x5crop.detection.photo_geometry.sequence_edge_families.sequence_run_direction_measurement",
                  side_effect=AssertionError("disjoint peaks do not need duplicate directions")),
        ):
            merged = merge_sequence_edge_families(
                profile,
                transitions,
                reference_trace_px=15.0,
                boundary_axis_scale_px_per_mm=PositiveInterval(10.0, 10.0),
            )

        robust_refit.assert_not_called()
        self.assertEqual(merged.runs, profile.runs)

    def test_sequence_direction_full_interval_contains_fit_at_angle_limit(
        self,
    ) -> None:
        def transition(
            identity: str,
            *,
            trace_ordinal: int,
            trace: int,
            coordinate: float,
            physical: FiniteInterval,
        ) -> PhotoBoundaryTransition:
            return PhotoBoundaryTransition(
                transition_id=ObservationId(identity),
                query_id="query:angle-limit",
                trace_ordinal=trace_ordinal,
                trace_coordinate_px=trace,
                canonical_coordinate_px=coordinate,
                localization_interval_px=FiniteInterval(
                    coordinate - 0.5,
                    coordinate + 0.5,
                ),
                physical_position_interval_px=physical,
                gradient_z=10.0,
                tone_z=1.0,
                texture_z=1.0,
                left_tone_mean=10.0,
                right_tone_mean=20.0,
                left_texture_mean=1.0,
                right_texture_mean=2.0,
                polarity=-1,
                peak_width_px=1.0,
                prominence=10.0,
                local_noise=0.0,
            )

        values = (
            transition(
                "angle-limit:left",
                trace_ordinal=0,
                trace=902,
                coordinate=4195.0,
                physical=FiniteInterval(4182.5, 4204.5),
            ),
            transition(
                "angle-limit:right",
                trace_ordinal=1,
                trace=1056,
                coordinate=4184.0,
                physical=FiniteInterval(4183.5, 4205.5),
            ),
        )
        run = ProfileRun(
            run_id="angle-limit",
            coordinate_interval_px=FiniteInterval(4165.0, 4204.0),
            transition_ids=tuple(item.transition_id for item in values),
            trace_coordinates_px=tuple(
                item.trace_coordinate_px for item in values
            ),
            role_hint=None,
            qualified_anchor_roles=(BoundaryRole.END,),
            support_fraction=0.2,
            continuous_support_fraction=0.1,
            fit_residual_px=5.5,
            evidence_strength=1.0,
        )
        result = sequence_run_direction_measurement(
            run,
            {str(item.transition_id): item for item in values},
            queried_trace_coordinates_px=(902, 1056),
            boundary_axis_scale_px_per_mm=70.0,
        )

        self.assertIsNotNone(result)
        _canonical, fit, full = result
        self.assertTrue(full.contains(fit.minimum, epsilon=1.0e-9))
        self.assertTrue(full.contains(fit.maximum, epsilon=1.0e-9))

    def test_duplicate_trace_fits_merge_before_role_generation(self) -> None:
        measurement = make_side_measurement_set(((100.0,),) * 4)
        transitions = {
            str(item.transition_id): item for item in measurement.transitions
        }
        identities = tuple(item.transition_id for item in measurement.transitions)

        def run(name: str, selected: tuple[int, ...]) -> ProfileRun:
            chosen = tuple(identities[index] for index in selected)
            return ProfileRun(
                run_id=name,
                coordinate_interval_px=FiniteInterval(99.75, 100.25),
                transition_ids=chosen,
                trace_coordinates_px=tuple(
                    transitions[str(identity)].trace_coordinate_px
                    for identity in chosen
                ),
                role_hint=None,
                qualified_anchor_roles=(BoundaryRole.START,),
                support_fraction=len(chosen) / 4,
                continuous_support_fraction=1.0,
                fit_residual_px=0.0,
                evidence_strength=10.0,
                pair_qualified=True,
            )

        profile = BasicAxisProfile(
            "sequence",
            200,
            (0, 10, 20, 30),
            (run("overlap:left", (0, 1, 2)), run("overlap:right", (1, 2, 3))),
        )
        merged = merge_sequence_edge_families(
            profile,
            transitions,
            reference_trace_px=15.0,
            boundary_axis_scale_px_per_mm=PositiveInterval(10.0, 10.0),
        )

        self.assertEqual(len(merged.runs), 1)
        self.assertEqual(set(merged.runs[0].transition_ids), set(identities))

    def test_local_cross_segment_is_retained_for_registration(self) -> None:
        transition_id = ObservationId("cross:local")
        region = SideTransitionRegion(
            region_id="region:local",
            position_interval_px=FiniteInterval(99.0, 101.0),
            transition_ids=(transition_id,),
            trace_support_count=1,
            queried_trace_count=3,
            independent_support_region_count=1,
            continuous_support_fraction=0.1,
            fit_residual_px=0.0,
            mean_gradient_z=4.0,
            mean_tone_or_texture_z=4.0,
            left_background_preference_fraction=1.0,
            right_background_preference_fraction=0.0,
        )
        profile = cross_profile_from_regions(
            (region,),
            (),
            coordinate_count=200,
            transition_by_id={
                str(transition_id): SimpleNamespace(trace_coordinate_px=10)
            },
        )
        self.assertEqual(len(profile.runs), 1)
        self.assertTrue(profile.runs[0].pair_qualified)
        self.assertEqual(profile.runs[0].qualified_anchor_roles, ())

    def test_separator_material_requires_repeated_resolved_uniform_regions(
        self,
    ) -> None:
        def region(
            index: int,
            minimum: float,
            maximum: float,
            *,
            core_texture: float = 0.0,
        ):
            contrast = FiniteInterval(minimum, maximum)
            texture = FiniteInterval.exact(core_texture)
            return SeparatorMaterialRegionObservation(
                region_index=index,
                sample_count=2,
                material_contrast_interval=contrast,
                core_texture_interval=texture,
                state=classify_separator_material_region(contrast, texture),
            )

        self.assertTrue(
            repeated_separator_material_supported(
                (region(0, 3.0, 4.0), region(2, 4.0, 5.0))
            )
        )
        self.assertFalse(
            repeated_separator_material_supported(
                (region(0, 3.0, 4.0), region(2, 0.0, 5.0))
            )
        )
        self.assertFalse(
            repeated_separator_material_supported(
                (
                    region(0, 3.0, 4.0, core_texture=3.0),
                    region(2, 4.0, 5.0, core_texture=4.0),
                )
            )
        )

    def test_report_rejects_forged_separator_material_authority(self) -> None:
        bands = self._separator_material_fixture()
        value = typed_read_model(bands)
        _validate_separator_material_states(value)
        # A state label and matching support count must not override the
        # measured tone/texture interval or hide an adverse region in a summary.
        for field, interval in (
            ("material_contrast_interval", {"minimum": 0.0, "maximum": 0.0}),
            ("core_texture_interval", {"minimum": 1000.0, "maximum": 1000.0}),
        ):
            changed = deepcopy(value)
            changed[0]["material_regions"][0][field] = interval
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "material state"):
                _validate_separator_material_states(changed)
        changed = deepcopy(value)
        changed[0]["material_contrast_interval"]["minimum"] -= 1.0
        with self.assertRaisesRegex(ValueError, "regional envelope"):
            _validate_separator_material_states(changed)
        with self.assertRaisesRegex(ValueError, "unique"):
            _validate_separator_material_states([*value, value[0]])
        _validate_separator_material_states(typed_read_model(
            self._separator_material_fixture(non_uniform_traces=(0, 50)),
        ))

    @staticmethod
    def _separator_material_fixture(
        *,
        non_uniform_traces: tuple[int, ...] = (),
        intervening_traces: tuple[int, ...] = (),
        intervening_coordinates: tuple[tuple[int, float], ...] = (),
        intervening_reference_px: float = 110.0,
        extra_left_coordinates: tuple[tuple[int, float], ...] = (),
        left_alias_traces: tuple[int, ...] = (),
        alias_has_shared_group: bool = True,
        uncertain_edges: bool = False,
        measure_uniform_core: bool = False,
        native_color_variation: bool = False,
    ):
        traces = (0, 50, 100)
        pixels = np.full((101, 240), 20, dtype=np.uint8)
        pixels[:, 100:120] = 220
        for trace in non_uniform_traces:
            pixels[trace, 100:120:2] = 20
        outside_tone = 20.0
        if uncertain_edges:
            pixels[:, 100:107:2] = 20
            pixels[:, 113:120:2] = 20
            outside_tone = 130.0

        def transition(side: str, trace_ordinal: int, trace: int):
            left = side == "left"
            return PhotoBoundaryTransition(
                transition_id=ObservationId(f"transition:{side}:{trace}"),
                query_id="query:light-band",
                trace_ordinal=trace_ordinal,
                trace_coordinate_px=trace,
                canonical_coordinate_px=100.0 if left else 119.0,
                localization_interval_px=FiniteInterval.exact(
                    100.0 if left else 119.0
                ),
                physical_position_interval_px=(FiniteInterval(100.0, 106.0) if left else FiniteInterval(113.0, 119.0))
                    if uncertain_edges else FiniteInterval.exact(100.0 if left else 119.0),
                gradient_z=10.0,
                tone_z=10.0,
                texture_z=10.0,
                left_tone_mean=outside_tone if left else 220.0,
                right_tone_mean=220.0 if left else outside_tone,
                left_texture_mean=0.0,
                right_texture_mean=0.0,
                polarity=1 if left else -1,
                peak_width_px=1.0,
                prominence=10.0,
                local_noise=0.0,
            )

        transition_values = tuple(
            transition(side, trace_ordinal, trace)
            for trace_ordinal, trace in enumerate(traces)
            for side in ("left", "right")
        )
        interior_positions = dict.fromkeys(intervening_traces, 110.0)
        interior_positions.update(intervening_coordinates)
        transition_values += tuple(
            replace(
                transition("left", traces.index(trace), trace),
                transition_id=ObservationId(f"transition:interior:{trace}"),
                canonical_coordinate_px=coordinate,
                localization_interval_px=FiniteInterval.exact(coordinate),
                physical_position_interval_px=FiniteInterval.exact(coordinate),
            )
            for trace, coordinate in interior_positions.items()
        )
        transition_values += tuple(
            replace(
                transition("left", traces.index(trace), trace),
                transition_id=ObservationId(f"transition:left-extra:{trace}"),
                canonical_coordinate_px=coordinate,
                localization_interval_px=FiniteInterval.exact(coordinate),
                physical_position_interval_px=FiniteInterval.exact(coordinate),
            )
            for trace, coordinate in extra_left_coordinates
        )
        transition_by_id = {
            str(item.transition_id): item for item in transition_values
        }

        def run(
            side: str,
            coordinate: float,
            support_traces: tuple[int, ...] = traces,
        ):
            identities = tuple(
                ObservationId(f"transition:{side}:{trace}")
                for trace in support_traces
            )
            return ProfileRun(
                run_id=f"run:{side}",
                coordinate_interval_px=FiniteInterval.exact(coordinate),
                transition_ids=identities,
                trace_coordinates_px=support_traces,
                role_hint=None,
                qualified_anchor_roles=(),
                support_fraction=1.0,
                continuous_support_fraction=1.0,
                fit_residual_px=0.0,
                evidence_strength=10.0,
            )

        left_run = run("left", 100.0)
        right_run = run("right", 119.0)
        if extra_left_coordinates:
            left_run = replace(left_run, transition_ids=(
                *left_run.transition_ids,
                *(ObservationId(f"transition:left-extra:{trace}")
                  for trace, _ in extra_left_coordinates),
            ))
        runs = (left_run, right_run)
        if interior_positions:
            # This registered transition has no successfully fitted edge. It
            # must still block the outer pair on the traces where it appears.
            runs = tuple(sorted(
                (*runs, run(
                    "interior", intervening_reference_px,
                    tuple(sorted(interior_positions)),
                )),
                key=lambda item: (item.coordinate_interval_px.center, item.run_id),
            ))
        alias = None
        if left_alias_traces:
            alias = replace(left_run, run_id="run:left-alias", trace_coordinates_px=left_alias_traces,
                            transition_ids=tuple(ObservationId(f"transition:left:{trace}")
                                                 for trace in left_alias_traces))
            runs = tuple(sorted((*runs, alias),
                key=lambda item: (item.coordinate_interval_px.center, item.run_id)))

        def edge(value: ProfileRun, polarity: int):
            interval = value.coordinate_interval_px
            return BoundaryEdgeObservation(
                observation_id=ObservationId(f"edge:{value.run_id}"),
                run_id=value.run_id,
                discovery_interval_px=interval,
                reference_trace_px=50.0,
                canonical_position_px=interval.center,
                fit_position_interval_px=interval,
                full_position_interval_px=interval,
                transition_ids=tuple(
                    identity for identity in value.transition_ids
                    if not str(identity).startswith("transition:left-extra:")
                ),
                trace_coordinates_px=value.trace_coordinates_px,
                polarity=polarity,
                support_fraction=1.0,
                continuous_support_fraction=1.0,
                fit_residual_px=0.0,
                canonical_direction_degrees=None,
                fit_direction_interval_degrees=None,
                full_direction_interval_degrees=None,
                measurement_basis=(
                    BoundaryEdgeMeasurementBasis.DIRECT_TRACE
                ),
                raw_evidence_group_id=(ObservationId("raw-group:left")
                    if alias is not None and value in (left_run, alias) and alias_has_shared_group else None),
            )

        profile = BasicAxisProfile(
            "sequence",
            pixels.shape[1],
            traces,
            runs,
        )
        field = make_native_test_field(pixels, "horizontal")
        if native_color_variation:
            rgb = field.source_rgb.copy()
            rgb[50, 109, 2] += 1
            field = replace(field, source_rgb=rgb)
        edges = (edge(left_run, 1), edge(right_run, -1))
        if alias is not None:
            edges = (*edges, edge(alias, 1))
        bands = build_format_separator_bands(
            profile,
            edges,
            transition_by_id,
            field,
            BoundaryAxis.X,
            PositiveInterval(90.0, 110.0),
            measurement_basis=SeparatorBandMeasurementBasis.DIRECT_TRACE,
            measure_uniform_core=measure_uniform_core,
        )
        return bands

    def test_source_wide_light_separator_has_typed_material_authority(self) -> None:
        (band,) = self._separator_material_fixture()

        self.assertEqual(band.material_polarity, SeparatorMaterialPolarity.LIGHT)
        self.assertEqual(band.material_support_region_count, 3)
        self.assertTrue(
            all(
                item.state == SeparatorMaterialRegionState.SUPPORTED
                for item in band.material_regions
            )
        )

    def test_separator_material_uses_only_traces_with_adjacent_boundaries(
        self,
    ) -> None:
        (band,) = self._separator_material_fixture(intervening_traces=(50,))

        self.assertEqual(band.material_support_region_count, 2)
        self.assertEqual(
            tuple(item.region_index for item in band.material_regions),
            (0, 2),
        )
        self.assertEqual(
            set(map(str, band.transition_ids)),
            {
                "transition:left:0",
                "transition:right:0",
                "transition:left:100",
                "transition:right:100",
            },
        )

    def test_unfitted_intermediate_transition_blocks_separator_authority(
        self,
    ) -> None:
        self.assertEqual(
            self._separator_material_fixture(intervening_traces=(0, 50)),
            (),
        )

    def test_separator_adjacency_uses_native_trace_order(self) -> None:
        (band,) = self._separator_material_fixture(
            intervening_coordinates=((0, 90.0), (50, 130.0), (100, 110.0)),
        )
        self.assertEqual(
            tuple(item.region_index for item in band.material_regions), (0, 1),
        )
        self.assertEqual(band.material_support_region_count, 2)

    def test_native_middle_blocks_even_when_run_reference_is_outside(self) -> None:
        self.assertEqual(
            self._separator_material_fixture(
                intervening_coordinates=((0, 110.0), (50, 110.0), (100, 110.0)),
                intervening_reference_px=80.0,
            ),
            (),
        )

    def test_rejected_point_cannot_replace_the_retained_separator_edge(self) -> None:
        self.assertEqual(
            self._separator_material_fixture(
                extra_left_coordinates=((0, 110.0), (50, 110.0), (100, 110.0)),
            ),
            (),
        )

    def test_coincident_families_do_not_choose_a_separator_by_identity(self) -> None:
        self.assertEqual(
            self._separator_material_fixture(
                intervening_coordinates=((0, 100.0), (50, 100.0), (100, 100.0)),
            ),
            (),
        )

    def test_shared_raw_neighbour_uses_the_complete_registered_edge(self) -> None:
        (band,) = self._separator_material_fixture(left_alias_traces=(0, 50))
        self.assertEqual(band.left_edge_observation_id, ObservationId("edge:run:left"))
        self.assertEqual(band.material_support_region_count, 3)
        self.assertEqual(len(band.transition_ids), 6)
        self.assertEqual(
            self._separator_material_fixture(left_alias_traces=(0, 50), alias_has_shared_group=False),
            (),
        )

    @staticmethod
    def _separator_pairing_transitions(profile):
        return {
            str(identity): SimpleNamespace(
                canonical_coordinate_px=run.coordinate_interval_px.center,
                trace_coordinate_px=trace,
            )
            for run in profile.runs
            for identity, trace in zip(
                run.transition_ids, run.trace_coordinates_px, strict=True,
            )
        }

    def test_non_uniform_photo_interior_light_band_cannot_be_source_wide(
        self,
    ) -> None:
        (band,) = self._separator_material_fixture(
            non_uniform_traces=(50,),
        )

        self.assertEqual(band.material_polarity, SeparatorMaterialPolarity.LIGHT)
        self.assertEqual(band.material_support_region_count, 2)
        self.assertEqual(
            band.evidence_state,
            BoundaryEvidenceState.SUPPORT,
        )
        self.assertEqual(
            band.material_regions[1].state,
            SeparatorMaterialRegionState.MATERIAL_NON_UNIFORM,
        )

    def test_source_wide_material_without_repeated_support_is_conflicted(
        self,
    ) -> None:
        (band,) = self._separator_material_fixture(
            non_uniform_traces=(0, 50),
        )

        self.assertEqual(band.material_support_region_count, 1)
        self.assertEqual(
            band.evidence_state,
            BoundaryEvidenceState.CONTRADICTION,
        )

    def test_separator_excludes_edge_uncertainty_with_uniform_native_core(self) -> None:
        (original,) = self._separator_material_fixture(uncertain_edges=True)
        (qualified,) = self._separator_material_fixture(uncertain_edges=True, measure_uniform_core=True)
        self.assertEqual(original.evidence_state, BoundaryEvidenceState.CONTRADICTION)
        self.assertEqual(qualified.evidence_state, BoundaryEvidenceState.SUPPORT)
        self.assertEqual(qualified.material_support_region_count, 3)
        self.assertEqual(qualified.transition_ids, original.transition_ids)
        self.assertEqual(qualified.gap_interval_px, original.gap_interval_px)
        self.assertEqual(qualified.native_uniform_core.rgb, (56540, 56540, 56540))

    def test_separator_rejects_uniform_gray_when_one_native_kernel_varies(self) -> None:
        (band,) = self._separator_material_fixture(uncertain_edges=True,
            measure_uniform_core=True, native_color_variation=True)
        self.assertEqual(band.evidence_state, BoundaryEvidenceState.CONTRADICTION)
        self.assertIsNone(band.native_uniform_core)

    def test_repeated_material_support_cannot_be_typed_as_contradiction(
        self,
    ) -> None:
        (band,) = self._separator_material_fixture(
            non_uniform_traces=(50,),
        )

        with self.assertRaisesRegex(
            ValueError,
            "separator band observation is invalid",
        ):
            replace(
                band,
                evidence_state=BoundaryEvidenceState.CONTRADICTION,
            )

    @staticmethod
    def _separator_pairing_run(name: str, coordinate: float) -> ProfileRun:
        traces = (0, 50, 100)
        return ProfileRun(
            run_id=name,
            coordinate_interval_px=FiniteInterval.exact(coordinate),
            transition_ids=tuple(ObservationId(f"transition:{name}:{trace}") for trace in traces),
            trace_coordinates_px=traces,
            role_hint=None,
            qualified_anchor_roles=(),
            support_fraction=1.0,
            continuous_support_fraction=1.0,
            fit_residual_px=0.0,
            evidence_strength=1.0,
        )

    @staticmethod
    def _separator_pairing_edge(run: ProfileRun, polarity: int) -> BoundaryEdgeObservation:
        interval = run.coordinate_interval_px
        return BoundaryEdgeObservation(
            observation_id=ObservationId(f"edge:{run.run_id}"),
            run_id=run.run_id,
            discovery_interval_px=interval,
            reference_trace_px=50.0,
            canonical_position_px=interval.center,
            fit_position_interval_px=interval,
            full_position_interval_px=interval,
            transition_ids=run.transition_ids,
            trace_coordinates_px=run.trace_coordinates_px,
            polarity=polarity,
            support_fraction=1.0,
            continuous_support_fraction=1.0,
            fit_residual_px=0.0,
            canonical_direction_degrees=None,
            fit_direction_interval_degrees=None,
            full_direction_interval_degrees=None,
            measurement_basis=(
                BoundaryEdgeMeasurementBasis.DIRECT_TRACE
            ),
        )

    def test_separator_pairing_accepts_direct_wide_material_below_one_frame(
        self,
    ) -> None:
        traces = (0, 50, 100)

        left_run = self._separator_pairing_run("left", 100.0)
        right_run = self._separator_pairing_run("right", 900.0)
        profile = BasicAxisProfile(
            "sequence",
            1000,
            traces,
            (left_run, right_run),
        )

        marker = mock.Mock()
        marker.observation_id = ObservationId("separator:wide")
        with mock.patch(
            "x5crop.detection.photo_geometry.separator_observations._separator_band_from_edges",
            return_value=marker,
        ) as builder:
            result = build_format_separator_bands(
                profile,
                (self._separator_pairing_edge(left_run, -1), self._separator_pairing_edge(right_run, 1)),
                self._separator_pairing_transitions(profile),
                mock.Mock(),
                BoundaryAxis.X,
                PositiveInterval(900.0, 920.0),
                measurement_basis=SeparatorBandMeasurementBasis.DIRECT_TRACE,
            )

        self.assertEqual(result, (marker,))
        builder.assert_called_once()

    def test_separator_pairing_rejects_material_wide_enough_for_a_frame(
        self,
    ) -> None:
        traces = (0, 50, 100)

        left_run = self._separator_pairing_run("left", 100.0)
        right_run = self._separator_pairing_run("right", 900.0)
        profile = BasicAxisProfile(
            "sequence",
            1000,
            traces,
            (left_run, right_run),
        )

        with mock.patch(
            "x5crop.detection.photo_geometry.separator_observations._separator_band_from_edges",
            return_value=mock.Mock(),
        ) as builder:
            result = build_format_separator_bands(
                profile,
                (self._separator_pairing_edge(left_run, -1), self._separator_pairing_edge(right_run, 1)),
                self._separator_pairing_transitions(profile),
                mock.Mock(),
                BoundaryAxis.X,
                PositiveInterval(700.0, 720.0),
                measurement_basis=SeparatorBandMeasurementBasis.DIRECT_TRACE,
            )

        self.assertEqual(result, ())
        builder.assert_not_called()

    def test_polarity_ambiguous_edge_remains_an_observation(self) -> None:
        run = ProfileRun(
            run_id="mixed-polarity-edge",
            coordinate_interval_px=FiniteInterval(80.0, 120.0),
            transition_ids=(ObservationId("negative"), ObservationId("positive")),
            trace_coordinates_px=(0, 100),
            role_hint=None,
            qualified_anchor_roles=(BoundaryRole.START,),
            support_fraction=1.0,
            continuous_support_fraction=1.0,
            fit_residual_px=0.0,
            evidence_strength=10.0,
        )
        profile = BasicAxisProfile("sequence", 200, (0, 100), (run,))
        def transition(
            identity: str,
            *,
            trace_ordinal: int,
            trace_coordinate_px: int,
            polarity: int,
        ) -> PhotoBoundaryTransition:
            return PhotoBoundaryTransition(
                transition_id=ObservationId(identity),
                query_id="query:mixed-polarity",
                trace_ordinal=trace_ordinal,
                trace_coordinate_px=trace_coordinate_px,
                canonical_coordinate_px=100.0,
                localization_interval_px=FiniteInterval(99.0, 101.0),
                physical_position_interval_px=FiniteInterval(99.0, 101.0),
                gradient_z=4.0,
                tone_z=4.0,
                texture_z=4.0,
                left_tone_mean=1.0,
                right_tone_mean=1.0,
                left_texture_mean=1.0,
                right_texture_mean=1.0,
                polarity=polarity,
                peak_width_px=1.0,
                prominence=4.0,
                local_noise=0.0,
            )

        transitions = {
            "negative": transition(
                "negative",
                trace_ordinal=0,
                trace_coordinate_px=0,
                polarity=-1,
            ),
            "positive": transition(
                "positive",
                trace_ordinal=1,
                trace_coordinate_px=100,
                polarity=1,
            ),
        }

        edges = build_sequence_edge_observations(
            profile,
            transitions,
            queried_trace_coordinates_px=profile.trace_coordinates_px,
            reference_trace_px=50.0,
            boundary_axis_scale_px_per_mm=PositiveInterval(10.0, 10.0),
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )

        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0].polarity, 0)
        self.assertEqual(edges[0].discovery_interval_px, FiniteInterval(80.0, 120.0))
        self.assertLess(edges[0].fit_position_interval_px.width, 2.0)
        self.assertLess(
            edges[0].full_position_interval_px.width,
            edges[0].discovery_interval_px.width,
        )
        self.assertTrue(
            edges[0].full_position_interval_px.contains(
                edges[0].fit_position_interval_px.minimum
            )
        )

    def test_separator_material_cannot_skip_an_internal_transition(self) -> None:
        traces = (0, 50, 100)

        runs = (
            self._separator_pairing_run("outer-left", 100.0),
            self._separator_pairing_run("inner-right", 150.0),
            self._separator_pairing_run("inner-left", 160.0),
            self._separator_pairing_run("outer-right", 220.0),
        )
        profile = BasicAxisProfile("sequence", 300, traces, runs)

        edges = (
            self._separator_pairing_edge(runs[0], -1),
            self._separator_pairing_edge(runs[1], 1),
            self._separator_pairing_edge(runs[2], -1),
            self._separator_pairing_edge(runs[3], 1),
        )
        markers = {}

        def material_builder(left, right, **_kwargs):
            is_outer = (
                left.run_id == "outer-left"
                and right.run_id == "outer-right"
            )
            marker = SimpleNamespace(
                observation_id=ObservationId(
                    f"separator:{left.run_id}:{right.run_id}"
                ),
                left_edge_observation_id=left.observation_id,
                right_edge_observation_id=right.observation_id,
                material_support_region_count=3 if is_outer else 2,
                continuous_support_fraction=1.0,
                material_contrast_interval=FiniteInterval.exact(1.0),
                core_texture_interval=FiniteInterval.exact(1.0),
            )
            markers[(left.run_id, right.run_id)] = marker
            return marker

        with mock.patch(
            "x5crop.detection.photo_geometry.separator_observations._separator_band_from_edges",
            side_effect=material_builder,
        ):
            result = build_format_separator_bands(
                profile,
                edges,
                self._separator_pairing_transitions(profile),
                mock.Mock(),
                BoundaryAxis.X,
                PositiveInterval(250.0, 260.0),
                measurement_basis=SeparatorBandMeasurementBasis.DIRECT_TRACE,
            )

        self.assertNotIn(("outer-left", "outer-right"), markers)
        self.assertEqual(
            set(markers),
            {
                ("outer-left", "inner-right"),
                ("inner-right", "inner-left"),
                ("inner-left", "outer-right"),
            },
        )
        self.assertEqual(
            {item.observation_id for item in result},
            {item.observation_id for item in markers.values()},
        )

    def test_canonical_output_boundary_is_source_axis_aligned(self) -> None:
        for long_axis, cross_axis in (
            (BoundaryAxis.X, BoundaryAxis.Y),
            (BoundaryAxis.Y, BoundaryAxis.X),
        ):
            with self.subTest(long_axis=long_axis):
                cross_line = canonical_boundary_line(
                    boundary_axis=cross_axis,
                    source_axis_long=long_axis,
                    position_px=20.0,
                    support_projection_px=FiniteInterval(0.0, 200.0),
                )
                coordinate = (
                    (cross_line.offset_px - cross_line.normal_x * 150.0)
                    / cross_line.normal_y
                    if cross_axis == BoundaryAxis.Y
                    else (
                        cross_line.offset_px - cross_line.normal_y * 150.0
                    )
                    / cross_line.normal_x
                )
                self.assertEqual(coordinate, 20.0)

    def test_vertical_strip_preserves_source_slope_sign(self) -> None:
        measurement_set = make_side_measurement_set(
            tuple((10.0 - index * 0.1,) for index in range(7))
        )

        observation = fit_format_bound_boundary_observation(
            measurement_set,
            transition_ids=tuple(
                item.transition_id for item in measurement_set.transitions
            ),
            role=BoundaryRole.TOP,
            source_axis_long=BoundaryAxis.Y,
            boundary_axis_scale_px_per_mm=PositiveInterval(10.0, 10.0),
        )

        self.assertIsNotNone(observation)
        assert observation is not None
        self.assertLess(observation.angle_interval_degrees.center, 0.0)

    def test_format_role_observation_propagates_only_robust_inliers(
        self,
    ) -> None:
        measurement_set = make_side_measurement_set(
            (
                (10.0,),
                (10.0,),
                (10.0,),
                (40.0,),
                (10.0,),
                (10.0,),
                (10.0,),
            )
        )

        observation = fit_format_bound_boundary_observation(
            measurement_set,
            transition_ids=tuple(
                item.transition_id for item in measurement_set.transitions
            ),
            role=BoundaryRole.TOP,
            source_axis_long=BoundaryAxis.Y,
            boundary_axis_scale_px_per_mm=PositiveInterval(10.0, 10.0),
        )

        self.assertIsNotNone(observation)
        assert observation is not None
        self.assertEqual(observation.trace_support_count, 6)
        self.assertNotIn(
            ObservationId("transition:3:0"),
            observation.transition_ids,
        )

    def test_transition_width_expands_only_full_angle_safety(self) -> None:
        coordinates = tuple((10.0 + index * 0.1,) for index in range(7))
        narrow = fit_format_bound_boundary_observation(
            make_side_measurement_set(
                coordinates,
                transition_half_width_px=0.25,
            ),
            transition_ids=tuple(
                ObservationId(f"transition:{index}:0")
                for index in range(7)
            ),
            role=BoundaryRole.TOP,
            source_axis_long=BoundaryAxis.X,
            boundary_axis_scale_px_per_mm=PositiveInterval(10.0, 10.0),
        )
        wide = fit_format_bound_boundary_observation(
            make_side_measurement_set(
                coordinates,
                transition_half_width_px=4.0,
            ),
            transition_ids=tuple(
                ObservationId(f"transition:{index}:0")
                for index in range(7)
            ),
            role=BoundaryRole.TOP,
            source_axis_long=BoundaryAxis.X,
            boundary_axis_scale_px_per_mm=PositiveInterval(10.0, 10.0),
        )

        self.assertIsNotNone(narrow)
        self.assertIsNotNone(wide)
        assert narrow is not None and wide is not None
        self.assertEqual(
            narrow.fit_angle_interval_degrees,
            wide.fit_angle_interval_degrees,
        )
        self.assertGreater(
            wide.angle_interval_degrees.width,
            narrow.angle_interval_degrees.width,
        )


if __name__ == "__main__":
    unittest.main()
