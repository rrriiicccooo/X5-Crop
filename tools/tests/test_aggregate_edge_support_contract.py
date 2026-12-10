from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from x5crop.detection.photo_geometry import aggregate_edge_support as aggregate_owner
from x5crop.detection.photo_geometry.aggregate_edge_work import AggregateEdgeWorkFailure
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion

from x5crop.detection.photo_geometry.aggregate_edge_support import (
    placement_sequence_edges_with_material_support,
    resolve_aggregate_edge_support,
    resolve_aggregate_separator_support,
)
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis,
    BoundaryEdgeObservation,
    AggregateEdgeResolutionFailureKind,
    AggregateEdgeResolutionKind,
    SeparatorBandMeasurementBasis,
)
from x5crop.detection.photo_geometry.measurement_model import (
    BroadMaterialTraceObservation,
    CrossHeightTransitionRegionObservation,
    MaterialBackgroundSide,
    PhotoBoundaryTransition,
)
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.robust_line_fit import physical_line_region
from x5crop.detection.photo_geometry.transition_peak_source import TransitionPeakReference
from x5crop.domain import FiniteInterval, ObservationId
from tools.tests.template_test_support import phase_separator


def _edge(
    name: str,
    coordinate: float,
    traces: tuple[int, ...],
    basis: BoundaryEdgeMeasurementBasis,
) -> tuple[
    BoundaryEdgeObservation,
    tuple[PhotoBoundaryTransition, ...],
]:
    transition_values = tuple(
        PhotoBoundaryTransition(
            transition_id=ObservationId(f"transition:{name}:{trace}"),
            query_id="query:shared",
            trace_ordinal=ordinal,
            trace_coordinate_px=trace,
            canonical_coordinate_px=coordinate,
            localization_interval_px=FiniteInterval(
                coordinate - 0.2,
                coordinate + 0.2,
            ),
            physical_position_interval_px=FiniteInterval(
                coordinate - 0.5,
                coordinate + 0.5,
            ),
            gradient_z=4.0,
            tone_z=4.0,
            texture_z=0.0,
            left_tone_mean=10.0,
            right_tone_mean=20.0,
            left_texture_mean=1.0,
            right_texture_mean=5.0,
            polarity=1,
            peak_width_px=1.0,
            prominence=4.0,
            local_noise=0.0,
        )
        for ordinal, trace in enumerate(traces)
    )
    transition_ids = tuple(item.transition_id for item in transition_values)
    interval = FiniteInterval(coordinate - 0.5, coordinate + 0.5)
    run_id = f"run:{name}"
    return (
        BoundaryEdgeObservation(
            observation_id=ObservationId(f"edge:{name}"),
            run_id=run_id,
            discovery_interval_px=interval,
            reference_trace_px=40.0,
            canonical_position_px=coordinate,
            fit_position_interval_px=interval,
            full_position_interval_px=interval,
            transition_ids=transition_ids,
            trace_coordinates_px=traces,
            polarity=1,
            support_fraction=1.0,
            continuous_support_fraction=1.0,
            fit_residual_px=0.0,
            canonical_direction_degrees=0.0,
            fit_direction_interval_degrees=FiniteInterval(-0.2, 0.2),
            full_direction_interval_degrees=FiniteInterval(-0.5, 0.5),
            measurement_basis=basis,
            qualified_anchor_roles=(BoundaryRole.START,),
        ),
        transition_values,
    )


class AggregateEdgeSupportContractTest(unittest.TestCase):
    def _attempt(
        self,
        direct_values: tuple[
            tuple[
                BoundaryEdgeObservation,
                tuple[PhotoBoundaryTransition, ...],
            ],
            ...,
        ],
        aggregate_values: tuple[
            tuple[
                BoundaryEdgeObservation,
                tuple[PhotoBoundaryTransition, ...],
            ],
            ...,
        ],
        *,
        aggregate_basis: BoundaryEdgeMeasurementBasis = (
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE
        ),
        bind_direct_edge: bool = True,
        maximum_value_visits: int = 100_000_000,
        maximum_temporary_bytes: int = 64 * 1024 * 1024,
        persistent_input_bytes: int = 4096,
        additional_raw: tuple[BroadMaterialTraceObservation, ...] = (),
        registered_measurements=(),
    ):
        direct_edges = tuple(item[0] for item in direct_values)
        aggregate_edges = tuple(item[0] for item in aggregate_values)
        transitions = {
            str(item.transition_id): item
            for value in (*direct_values, *aggregate_values)
            for item in value[1]
        }
        transitions.update((str(item.transition_id), item) for item in additional_raw)
        return resolve_aggregate_edge_support(
            direct_edges,
            aggregate_edges,
            transitions,
            registered_trace_lattice=tuple(range(0, 81, 10)),
            aggregate_basis=aggregate_basis,
            bind_direct_edge=bind_direct_edge,
            maximum_value_visits=maximum_value_visits,
            maximum_temporary_bytes=maximum_temporary_bytes,
            persistent_input_bytes=persistent_input_bytes,
            registered_measurements=registered_measurements,
        )

    def _resolve(self, *args, **kwargs):
        result = self._attempt(*args, **kwargs)
        return result.edges, result.resolutions

    def test_native_material_requires_each_original_peak_and_preserves_both_protections(self):
        direct, raw = _edge('two-region-sharp', 100.0, (30, 40, 60, 70),
                            BoundaryEdgeMeasurementBasis.DIRECT_TRACE)
        joint = PhysicalLineRegion(40.0, ((99.9, -0.001), (100.1, 0.001)))
        direct = replace(direct, physical_line_region=joint,
                         position_protection_interval_px=direct.full_position_interval_px)
        raw = tuple(replace(item, peak_source=TransitionPeakReference(
            f'native-peak-group:{item.trace_coordinate_px:064x}', 0, 100, 1)) for item in raw)
        traces = (0, 10, 30, 40, 60, 70)
        broad, _ = _edge('three-region-material', 100.0, traces, BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE)
        material_interval = FiniteInterval(98.5, 101.5)
        broad = replace(broad, physical_line_region=joint, full_position_interval_px=material_interval,
                        full_direction_interval_degrees=FiniteInterval(-0.8, 0.7))
        material = tuple(BroadMaterialTraceObservation(identity, 'query:shared', trace // 30, trace // 10, trace,
            100.0, FiniteInterval(99.5, 100.5), material_interval, (0.25, 0.5), (25.0, 30.0), 4.0, 25.0, 1.0,
            10.0, 35.0, 1.0, 5.0, 1, MaterialBackgroundSide.LEFT, 1.0, 4.0, 0.0, native_broad_luma=True)
            for identity, trace in zip(broad.transition_ids, traces, strict=True))
        def attempt(points=raw, extra=(), incomplete=False, edge=direct, candidates=((broad, material),)):
            broad_raw = {item.transition_id: item for _parent, path in candidates for item in path}
            source = SimpleNamespace(query=SimpleNamespace(query_id='query:shared'),
                broad_material_transitions=(*broad_raw.values(), *extra), peak_source_groups=tuple(
                    SimpleNamespace(primitive_id=item.peak_source.group_id, selection_basis='gradient',
                                    complete=not incomplete or item.trace_coordinate_px != 30) for item in raw))
            return self._attempt(((edge, points),), candidates,
                                 aggregate_basis=BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
                                 bind_direct_edge=False, additional_raw=extra, registered_measurements=(source,))

        proved = attempt()
        qualified, = proved.edges
        self.assertEqual(proved.work.native_broad_bound_edge_count, 1)
        self.assertEqual(qualified.raw_evidence_group_id, direct.raw_evidence_group_id)
        self.assertEqual(qualified.transition_ids, direct.transition_ids)
        self.assertEqual(qualified.physical_line_region, direct.physical_line_region)
        self.assertEqual(qualified.position_protection_interval_px, direct.position_protection_interval_px)
        self.assertEqual(qualified.full_position_interval_px, material_interval)
        self.assertEqual(qualified.full_direction_interval_degrees, broad.full_direction_interval_degrees)
        support, = qualified.native_broad_supports
        self.assertEqual(len(support.paired_transition_ids), len(raw))

        missing = (*raw[:-1], replace(raw[-1], peak_source=None))
        duplicate = replace(material[2], transition_id=ObservationId('unassigned-competing-material-peak'))
        for result in (attempt(points=missing), attempt(extra=(duplicate,)), attempt(incomplete=True)):
            self.assertEqual(result.work.native_broad_bound_edge_count, 0)
            self.assertEqual(result.edges, (direct,))
            self.assertEqual(result.resolutions[0].kind, AggregateEdgeResolutionKind.MATCHED_EXISTING_EDGE)
        unoriented = replace(direct, physical_line_region=None)
        without_pair = attempt(edge=unoriented)
        self.assertTrue(without_pair.work.qualification_complete)
        self.assertEqual(without_pair.work.physical_pair_count, 0)
        self.assertEqual(without_pair.work.numerical_value_visit_bound, 0)
        self.assertEqual(without_pair.edges, (unoriented,))

        def material_peak(point, name, position):
            interval = FiniteInterval(position - 0.01, position + 0.01)
            return replace(point, transition_id=ObservationId(name), canonical_coordinate_px=position,
                           localization_interval_px=interval, physical_position_interval_px=interval)

        def candidate(name, path, protection):
            region = physical_line_region(tuple((float(item.trace_coordinate_px),
                item.physical_position_interval_px) for item in path), 0.002, 40.0)
            return (replace(broad, observation_id=ObservationId(name),
                transition_ids=tuple(item.transition_id for item in path),
                physical_line_region=region, full_position_interval_px=protection), path)

        first = (material[0], material_peak(material[1], 'early-trace-peak', 99.95), *material[2:])
        second = (material[0], material_peak(material[1], 'late-trace-peak', 100.05), *material[2:])
        left = candidate('broad-left', first, FiniteInterval(98.0, 101.5))
        right = candidate('broad-right', second, FiniteInterval(98.5, 102.0))
        resolved = attempt(candidates=(right, left))
        qualified, = resolved.edges
        self.assertEqual(resolved.work.native_broad_bound_edge_count, 1)
        self.assertEqual(qualified.aggregate_support_id, left[0].observation_id)
        self.assertEqual(qualified.physical_line_region, joint)
        self.assertEqual(qualified.full_position_interval_px, FiniteInterval(98.0, 102.0))
        left_support, right_support = qualified.native_broad_supports
        self.assertEqual(right_support.support_observation_id, right[0].observation_id)
        self.assertEqual(left_support.paired_transition_ids, right_support.paired_transition_ids)
        self.assertLess(left_support.shared_line_region.project(10.0).maximum,
                        right_support.shared_line_region.project(10.0).minimum)
        self.assertEqual(tuple(item.kind for item in resolved.resolutions),
            (AggregateEdgeResolutionKind.BOUND_DIRECT_EDGE, AggregateEdgeResolutionKind.MATCHED_EXISTING_EDGE))

        distinct = (material_peak(second[0], 'other-trace-peak', 100.05), *second[1:])
        unmatched = candidate('broad-distinct', distinct, FiniteInterval(98.5, 102.0))
        for result in (attempt(candidates=(left, unmatched)), attempt(candidates=(left, right), extra=(duplicate,))):
            self.assertEqual(result.work.native_broad_bound_edge_count, 0)
            self.assertEqual(result.edges, (direct,))

    def _joint_values(self, *, disjoint):
        direct = _edge('joint-short',100.,(0,10),BoundaryEdgeMeasurementBasis.DIRECT_TRACE)
        aggregate = _edge('joint-aggregate',100.,(10,40,70),BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE)
        left = PhysicalLineRegion(40.,((99.8,-.001),(100.2,.001)))
        right = (PhysicalLineRegion(40.,((100.,-.001),(100.4,.001))) if disjoint else left)
        return ((replace(direct[0],physical_line_region=left),direct[1]),
                (replace(aggregate[0],physical_line_region=right),aggregate[1]))

    def test_overlapping_margins_cannot_merge_disjoint_correlated_physical_parents(self):
        direct,aggregate = self._joint_values(disjoint=True)
        result = self._attempt((direct,),(aggregate,))
        self.assertTrue(result.work.qualification_complete)
        self.assertEqual(result.work.physical_pair_count,1)
        self.assertGreater(result.work.numerical_value_visit_bound,0)
        self.assertEqual(result.resolutions[0].kind,AggregateEdgeResolutionKind.STANDALONE_EDGE)
        self.assertEqual(len(result.edges),2)
        self.assertIn(direct[0],result.edges)
        self.assertIn(aggregate[0],result.edges)

    def test_query_origins_are_compiled_once_per_original_parent(self):
        direct = tuple(_edge(f'cached-direct-{i}',100.,(0,10),BoundaryEdgeMeasurementBasis.DIRECT_TRACE)
                       for i in range(4))
        aggregate = tuple(_edge(f'cached-aggregate-{i}',100.,(10,40,70),BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE)
                          for i in range(3))
        with patch.object(aggregate_owner,'_query_ids',wraps=aggregate_owner._query_ids) as query:
            result = self._attempt(direct,aggregate)
        self.assertTrue(result.work.qualification_complete)
        self.assertEqual(query.call_count,len(direct)+len(aggregate))
        self.assertTrue(all(r.kind==AggregateEdgeResolutionKind.AMBIGUOUS_EXISTING_MATCH
                            for r in result.resolutions))

    def test_zero_allowance_does_not_read_origins_or_publish_partial_resolution(self):
        direct,aggregate = self._joint_values(disjoint=False)
        with patch.object(aggregate_owner,'_query_ids',side_effect=AssertionError('unpaid parent access')):
            result = self._attempt((direct,),(aggregate,),maximum_value_visits=0)
        self.assertFalse(result.work.qualification_complete)
        self.assertEqual(result.work.failure_kind,AggregateEdgeWorkFailure.PLANNING_WORK)
        self.assertEqual(result.work.value_visit_bound,0)
        self.assertEqual(result.resolutions,())
        self.assertEqual(result.edges,(direct[0],))

    def test_failed_numerical_preflight_preserves_paid_metadata_and_original_edges(self):
        direct,aggregate = self._joint_values(disjoint=False)
        complete = self._attempt((direct,),(aggregate,))
        allowance = complete.work.planning_value_visit_bound + complete.work.metadata_value_visit_bound
        with patch.object(aggregate_owner,'intersect_physical_line_regions',side_effect=AssertionError('unpaid check')):
            result = self._attempt((direct,),(aggregate,),maximum_value_visits=allowance)
        self.assertEqual(result.work.failure_kind,AggregateEdgeWorkFailure.NUMERICAL_WORK)
        self.assertTrue(result.work.metadata_complete)
        self.assertFalse(result.work.numerical_complete)
        self.assertGreater(result.work.metadata_value_visit_bound,0)
        self.assertEqual(result.work.numerical_value_visit_bound,0)
        self.assertLess(result.work.value_visit_bound,complete.work.value_visit_bound)
        self.assertEqual(result.edges,(direct[0],))
        self.assertEqual(result.resolutions,())

    def test_failed_numerical_storage_reservation_never_runs_a_check(self):
        direct,aggregate = self._joint_values(disjoint=False)
        complete = self._attempt((direct,),(aggregate,))
        cap=complete.work.source_peak_temporary_bytes-1
        with patch.object(aggregate_owner,'intersect_physical_line_regions',side_effect=AssertionError('unpaid scratch')):
            result = self._attempt((direct,),(aggregate,),maximum_temporary_bytes=cap)
        self.assertEqual(result.work.failure_kind,AggregateEdgeWorkFailure.NUMERICAL_STORAGE)
        self.assertTrue(result.work.metadata_complete)
        self.assertEqual(result.work.physical_pair_count,0)
        self.assertLessEqual(result.work.source_peak_temporary_bytes,cap)
        self.assertEqual(result.resolutions,())

    def test_uniform_regional_tone_adds_an_opposite_role_to_the_bound_native_edge(self):
        direct, aggregate = self._joint_values(disjoint=False)
        native = (replace(direct[0], polarity=-1), tuple(
            replace(point, polarity=-1, left_tone_mean=100.0) for point in direct[1]
        ))
        support = replace(aggregate[0], polarity=-1)
        points = tuple(
            CrossHeightTransitionRegionObservation(
                transition_id=point.transition_id,
                query_id=point.query_id,
                spatial_region_index=i,
                trace_ordinal=3 * i + 1,
                trace_coordinate_px=point.trace_coordinate_px,
                contributing_trace_ordinals=(3 * i, 3 * i + 1, 3 * i + 2),
                contributing_trace_coordinates_px=(30 * i, 30 * i + 10, 30 * i + 20),
                canonical_coordinate_px=point.canonical_coordinate_px,
                localization_interval_px=point.localization_interval_px,
                physical_position_interval_px=point.physical_position_interval_px,
                gradient_z=4.0,
                tone_z=4.0,
                texture_z=0.0,
                left_tone_mean=100.0 - 20.0 * i,
                right_tone_mean=20.0 + 0.4 * i,
                left_texture_mean=2.0,
                right_texture_mean=5.0,
                polarity=-1,
                polarity_support_count=3,
                peak_width_px=1.0,
                prominence=4.0,
                local_noise=0.0,
            )
            for i, point in enumerate(aggregate[1])
        )
        edges, resolutions = self._resolve((native,), ((support, points),))
        self.assertEqual(resolutions[0].added_regional_tone_role, BoundaryRole.END)
        self.assertEqual(edges, (replace(native[0],
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE,
            aggregate_support_id=support.observation_id,
            qualified_anchor_roles=(BoundaryRole.START, BoundaryRole.END),
            added_regional_tone_role=BoundaryRole.END,
        ),))

        dispersed = (*points[:-1], replace(points[-1], right_tone_mean=22.0))
        edges, resolutions = self._resolve((native,), ((support, dispersed),))
        self.assertIsNone(resolutions[0].added_regional_tone_role)
        self.assertIsNone(edges[0].added_regional_tone_role)
        self.assertEqual(edges[0].qualified_anchor_roles, (BoundaryRole.START,))

    def test_unique_aggregate_enhances_one_short_direct_edge_once(self) -> None:
        direct = _edge(
            "direct-short",
            100.0,
            (0, 10),
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )
        aggregate = _edge(
            "aggregate",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )

        edges, resolutions = self._resolve(
            (direct,),
            (aggregate,),
        )

        self.assertEqual(len(edges), 1)
        self.assertEqual(
            edges[0].measurement_basis,
            BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE,
        )
        self.assertEqual(
            edges[0].aggregate_support_id,
            aggregate[0].observation_id,
        )
        self.assertEqual(
            resolutions[0].kind,
            AggregateEdgeResolutionKind.BOUND_DIRECT_EDGE,
        )

    def test_standalone_three_region_aggregate_enters_once(self) -> None:
        direct = _edge(
            "direct",
            100.0,
            (0, 10),
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )
        aggregate = _edge(
            "aggregate-standalone",
            150.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )

        edges, resolutions = self._resolve(
            (direct,),
            (aggregate,),
        )

        self.assertEqual(len(edges), 2)
        self.assertIn(aggregate[0], edges)
        self.assertEqual(
            resolutions[0].kind,
            AggregateEdgeResolutionKind.STANDALONE_EDGE,
        )
        self.assertEqual(
            resolutions[0].final_edge_observation_id,
            aggregate[0].observation_id,
        )

    def test_two_region_aggregate_is_typed_unavailable(self) -> None:
        aggregate = _edge(
            "aggregate-two-regions",
            150.0,
            (10, 40),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )

        edges, resolutions = self._resolve((), (aggregate,))

        self.assertEqual(edges, ())
        self.assertEqual(
            resolutions[0].state.value,
            "unavailable",
        )
        self.assertEqual(
            resolutions[0].kind,
            AggregateEdgeResolutionKind.INSUFFICIENT_SPATIAL_SUPPORT,
        )
        self.assertEqual(
            resolutions[0].failure_kind,
            AggregateEdgeResolutionFailureKind
            .INSUFFICIENT_INDEPENDENT_SPATIAL_SUPPORT,
        )

    def test_standalone_edges_enter_placement_only_as_verified_pair(
        self,
    ) -> None:
        left_value = _edge(
            "aggregate-left",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )
        right_value = _edge(
            "aggregate-right",
            120.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )
        left = (
            replace(
                left_value[0],
                polarity=-1,
                qualified_anchor_roles=(BoundaryRole.END,),
            ),
            left_value[1],
        )
        right = right_value

        edges, resolutions = self._resolve((), (left, right))
        self.assertEqual(
            placement_sequence_edges_with_material_support(edges, (), ()),
            (),
        )
        aggregate_band = replace(
            phase_separator(
                "aggregate-band",
                left[0],
                right[0],
                FiniteInterval(19.0, 21.0),
            ),
            measurement_basis=(
                SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE
            ),
        )
        projected = resolve_aggregate_separator_support(
            (aggregate_band,),
            resolutions,
            edges,
            (),
            aggregate_basis=(
                SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE
            ),
        )

        self.assertEqual(len(projected), 1)
        self.assertEqual(
            placement_sequence_edges_with_material_support(
                edges,
                projected,
                (),
            ),
            edges,
        )

    def test_two_region_material_does_not_admit_standalone_edges(self) -> None:
        left_value = _edge(
            "aggregate-left-partial-material",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )
        right = _edge(
            "aggregate-right-partial-material",
            120.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )
        left = (
            replace(
                left_value[0],
                polarity=-1,
                qualified_anchor_roles=(BoundaryRole.END,),
            ),
            left_value[1],
        )
        edges, resolutions = self._resolve((), (left, right))
        partial_band = replace(
            phase_separator(
                "aggregate-partial-material-band",
                left[0],
                right[0],
                FiniteInterval(19.0, 21.0),
                region_count=2,
            ),
            measurement_basis=(
                SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE
            ),
        )

        projected = resolve_aggregate_separator_support(
            (partial_band,),
            resolutions,
            edges,
            (),
            aggregate_basis=(
                SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE
            ),
        )

        self.assertEqual(projected, ())
        self.assertEqual(
            placement_sequence_edges_with_material_support(
                edges,
                projected,
                (),
            ),
            (),
        )

    def test_broad_material_standalone_edges_require_one_verified_pair(
        self,
    ) -> None:
        left_value = _edge(
            "broad-left",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
        )
        right = _edge(
            "broad-right",
            120.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
        )
        left = (
            replace(
                left_value[0],
                polarity=-1,
                qualified_anchor_roles=(BoundaryRole.END,),
            ),
            left_value[1],
        )
        edges, resolutions = self._resolve(
            (),
            (left, right),
            aggregate_basis=(
                BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
            ),
            bind_direct_edge=False,
        )
        self.assertEqual(
            placement_sequence_edges_with_material_support(edges, (), ()),
            (),
        )
        broad_band = replace(
            phase_separator(
                "broad-band",
                left[0],
                right[0],
                FiniteInterval(19.0, 21.0),
            ),
            measurement_basis=(
                SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE
            ),
        )

        projected = resolve_aggregate_separator_support(
            (broad_band,),
            resolutions,
            edges,
            (),
            aggregate_basis=(
                SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE
            ),
        )

        self.assertEqual(len(projected), 1)
        self.assertEqual(
            placement_sequence_edges_with_material_support(
                edges,
                projected,
                (),
            ),
            edges,
        )

    def test_broad_material_cannot_enhance_one_unpaired_direct_edge(
        self,
    ) -> None:
        direct = _edge(
            "direct-short-for-broad",
            100.0,
            (0, 10),
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )
        broad = _edge(
            "broad-matched-direct",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
        )

        edges, resolutions = self._resolve(
            (direct,),
            (broad,),
            aggregate_basis=(
                BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
            ),
            bind_direct_edge=False,
        )

        self.assertEqual(edges, (direct[0],))
        self.assertEqual(
            edges[0].measurement_basis,
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )
        self.assertEqual(
            resolutions[0].kind,
            AggregateEdgeResolutionKind.MATCHED_EXISTING_EDGE,
        )

    def test_broad_material_pair_reuses_direct_edge_without_enhancing_it(
        self,
    ) -> None:
        direct_value = _edge(
            "direct-for-broad-pair",
            100.0,
            (0, 10),
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )
        broad_left_value = _edge(
            "broad-pair-left",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
        )
        broad_right = _edge(
            "broad-pair-right",
            120.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
        )
        direct = (
            replace(
                direct_value[0],
                polarity=-1,
                qualified_anchor_roles=(BoundaryRole.END,),
            ),
            direct_value[1],
        )
        broad_left = (
            replace(
                broad_left_value[0],
                polarity=-1,
                qualified_anchor_roles=(BoundaryRole.END,),
            ),
            broad_left_value[1],
        )
        edges, resolutions = self._resolve(
            (direct,),
            (broad_left, broad_right),
            aggregate_basis=(
                BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
            ),
            bind_direct_edge=False,
        )
        band = replace(
            phase_separator(
                "broad-mixed-band",
                broad_left[0],
                broad_right[0],
                FiniteInterval(19.0, 21.0),
            ),
            measurement_basis=(
                SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE
            ),
        )

        projected = resolve_aggregate_separator_support(
            (band,),
            resolutions,
            edges,
            (),
            aggregate_basis=(
                SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE
            ),
        )

        self.assertEqual(len(projected), 1)
        self.assertEqual(
            projected[0].left_edge_observation_id,
            direct[0].observation_id,
        )
        self.assertEqual(
            edges[0].measurement_basis,
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )
        self.assertEqual(
            placement_sequence_edges_with_material_support(
                edges,
                projected,
                (),
            ),
            edges,
        )

        alternative = replace(
            phase_separator("broad-mixed-band-alternative", broad_left[0], broad_right[0],
                            FiniteInterval(18.0, 22.0)),
            measurement_basis=SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE,
        )
        alternatives = resolve_aggregate_separator_support(
            (band, alternative), resolutions, edges, (),
            aggregate_basis=SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE,
        )
        self.assertEqual(len({item.observation_id for item in alternatives}), 2)
        self.assertEqual({item.transition_ids for item in alternatives},
                         {band.transition_ids, alternative.transition_ids})
        self.assertEqual(len({(item.left_edge_observation_id, item.right_edge_observation_id,
                               item.gap_interval_px) for item in alternatives}), 1)

    def test_broad_pair_cannot_reassign_one_canonical_separator_edge(
        self,
    ) -> None:
        direct_left_value = _edge(
            "canonical-left",
            100.0,
            (0, 40, 80),
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )
        direct_right = _edge(
            "canonical-right",
            120.0,
            (0, 40, 80),
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )
        broad_left_value = _edge(
            "broad-competing-left",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
        )
        broad_right = _edge(
            "broad-competing-right",
            130.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
        )
        direct_left = (
            replace(
                direct_left_value[0],
                polarity=-1,
                qualified_anchor_roles=(BoundaryRole.END,),
            ),
            direct_left_value[1],
        )
        broad_left = (
            replace(
                broad_left_value[0],
                polarity=-1,
                qualified_anchor_roles=(BoundaryRole.END,),
            ),
            broad_left_value[1],
        )
        edges, resolutions = self._resolve(
            (direct_left, direct_right),
            (broad_left, broad_right),
            aggregate_basis=(
                BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
            ),
            bind_direct_edge=False,
        )
        canonical = phase_separator(
            "canonical-band",
            direct_left[0],
            direct_right[0],
            FiniteInterval(19.0, 21.0),
        )
        competing = replace(
            phase_separator(
                "broad-competing-band",
                broad_left[0],
                broad_right[0],
                FiniteInterval(29.0, 31.0),
            ),
            measurement_basis=(
                SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE
            ),
        )

        projected = resolve_aggregate_separator_support(
            (competing,),
            resolutions,
            edges,
            (canonical,),
            aggregate_basis=(
                SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE
            ),
        )

        self.assertEqual(projected, ())

    def test_role_incompatible_pair_does_not_admit_standalone_edges(
        self,
    ) -> None:
        left_value = _edge(
            "aggregate-left-wrong-role",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )
        right = _edge(
            "aggregate-right-role-compatible",
            120.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )
        left = (
            replace(left_value[0], polarity=-1),
            left_value[1],
        )
        edges, resolutions = self._resolve((), (left, right))
        aggregate_band = replace(
            phase_separator(
                "aggregate-role-incompatible-band",
                left[0],
                right[0],
                FiniteInterval(19.0, 21.0),
            ),
            measurement_basis=(
                SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE
            ),
        )

        projected = resolve_aggregate_separator_support(
            (aggregate_band,),
            resolutions,
            edges,
            (),
            aggregate_basis=(
                SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE
            ),
        )

        self.assertEqual(projected, ())
        self.assertEqual(
            placement_sequence_edges_with_material_support(
                edges,
                projected,
                (),
            ),
            (),
        )

    def test_multiple_direct_matches_remain_typed_ambiguous(self) -> None:
        direct_left = _edge(
            "direct-left",
            99.8,
            (0, 10),
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )
        direct_right = _edge(
            "direct-right",
            100.2,
            (0, 10),
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )
        aggregate = _edge(
            "aggregate-ambiguous",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )

        edges, resolutions = self._resolve(
            (direct_left, direct_right),
            (aggregate,),
        )

        self.assertEqual(len(edges), 2)
        self.assertEqual(
            resolutions[0].kind,
            AggregateEdgeResolutionKind.AMBIGUOUS_EXISTING_MATCH,
        )
        self.assertEqual(
            resolutions[0].failure_kind,
            AggregateEdgeResolutionFailureKind.MULTIPLE_COMPATIBLE_EXISTING_EDGES,
        )
        with self.assertRaises(ValueError):
            replace(
                resolutions[0],
                failure_kind=(
                    AggregateEdgeResolutionFailureKind
                    .MULTIPLE_AGGREGATES_FOR_ONE_EXISTING_EDGE
                ),
            )

    def test_source_wide_direct_edge_is_not_counted_twice(self) -> None:
        direct = _edge(
            "direct-wide",
            100.0,
            (0, 40, 80),
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )
        aggregate = _edge(
            "aggregate-redundant",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )

        edges, resolutions = self._resolve(
            (direct,),
            (aggregate,),
        )

        self.assertEqual(edges, (direct[0],))
        self.assertEqual(
            resolutions[0].kind,
            AggregateEdgeResolutionKind.REDUNDANT_EXISTING_EDGE,
        )

    def test_missing_direct_direction_does_not_duplicate_same_edge(
        self,
    ) -> None:
        direct_value = _edge(
            "direct-wide-no-direction",
            100.0,
            (0, 40, 80),
            BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
        )
        direct = (
            replace(
                direct_value[0],
                canonical_direction_degrees=None,
                fit_direction_interval_degrees=None,
                full_direction_interval_degrees=None,
            ),
            direct_value[1],
        )
        aggregate = _edge(
            "aggregate-same-edge",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )

        edges, resolutions = self._resolve((direct,), (aggregate,))

        self.assertEqual(edges, (direct[0],))
        self.assertEqual(
            resolutions[0].kind,
            AggregateEdgeResolutionKind.REDUNDANT_EXISTING_EDGE,
        )

    def test_redundant_aggregate_does_not_admit_unpaired_existing_edge(
        self,
    ) -> None:
        existing = _edge(
            "cross-height-existing",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
        )
        broad = _edge(
            "broad-redundant",
            100.0,
            (10, 40, 70),
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
        )

        edges, resolutions = self._resolve(
            (existing,),
            (broad,),
            aggregate_basis=(
                BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
            ),
            bind_direct_edge=False,
        )

        self.assertEqual(edges, (existing[0],))
        self.assertEqual(
            resolutions[0].kind,
            AggregateEdgeResolutionKind.REDUNDANT_EXISTING_EDGE,
        )
        self.assertEqual(
            placement_sequence_edges_with_material_support(edges, (), ()),
            (),
        )


if __name__ == "__main__":
    unittest.main()
