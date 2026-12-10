from __future__ import annotations
from tools.tests.photo_geometry_support import make_native_test_field

from dataclasses import replace
from copy import deepcopy
import unittest
from unittest.mock import patch
import weakref

import numpy as np

from x5crop.domain import Box, FiniteInterval, PositiveInterval
from x5crop.domain import EvidenceState
from x5crop.detection.photo_geometry.exterior_region_measurement import (
    ExteriorRegionMeasurement, ExteriorRegionQuery, measure_exterior_region,
)
from x5crop.report.read_models import typed_read_model
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementQuery
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis,
    BoundaryRole,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC,
    QueryPurpose,
)
from x5crop.detection.photo_geometry.registered_measurement import measure_registered_queries
from x5crop.detection.photo_geometry import registered_measurement
from x5crop.detection.photo_geometry.registered_transition_measurement import measure_trace
from x5crop.detection.photo_geometry.coarse_enclosing_model import (
    CoarseEnclosingResolution,
    CoarseEnclosingResolutionFailureKind,
)
from x5crop.detection.photo_geometry.coarse_native_association import (
    associate_coarse_native_lines,
)
from x5crop.detection.photo_geometry.coarse_strip_support import (
    CoarseAxisSupport,
    CoarseStripSupport,
    CoarseStripSupportReceipt,
    CoarseSupportAuthority,
)
from x5crop.detection.photo_geometry.boundary_fitting import (
    fit_format_bound_boundary_observation,
)
from x5crop.detection.photo_geometry.observation_types import (
    BasicAxisProfile, BoundaryEdgeMeasurementBasis,
)
from x5crop.detection.photo_geometry.aggregate_edge_work import AggregateEdgeWork
from x5crop.detection.photo_geometry.sequence_connections import (
    sequence_connection_persistent_input_bound,
)
from x5crop.detection.photo_geometry.sequence_polarity_views import (
    prepare_sequence_polarity_views,
)
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossRoleBinding,
    TemplateCrossInput,
)
from x5crop.detection.photo_geometry.template_measurement_plan import _bounds_for_lane
from x5crop.detection.photo_geometry.template_phase_competition import fit_template_phase
from x5crop.detection.photo_geometry.template_registration import (
    _canonical_cross_run,
    RegisteredCrossEvidence,
    apply_coherent_cross_roles,
    cross_membership_storage_bound,
    cross_registration_retained_byte_bound,
)
from x5crop.detection.photo_geometry.template_runtime_model import (
    combined_measurement_peak,
    late_measurement_peak,
)
from tools.tests.template_test_support import phase_template
from x5crop.run_local_identity import source_identity_scope
from x5crop.detection.photo_geometry.transition_peak_validation import validate_peak_source_measurements
from x5crop.report.development import _measurement_set_read_model
from tools.regression.report_validation import (
    _read_common_proof, _validate_registered_normalization,
)


def _empty_aggregate_edge_work():
    common = dict(
        existing_edge_count=0, aggregate_edge_count=0, registered_trace_count=1,
        maximum_value_visits=0, maximum_temporary_bytes=0, persistent_input_bytes=0,
        planning_value_visit_bound=0, metadata_value_visit_bound=0,
        numerical_value_visit_bound=0, metadata_work_preflight_bound=0,
        numerical_work_preflight_bound=0, metadata_complete=True,
        numerical_complete=True, physical_pair_count=0, polygon_clip_count=0,
        polygon_vertex_evaluation_count=0, retained_byte_bound=0,
        peak_temporary_bytes=0, input_fingerprint=None, failure_kind=None,
    )
    return [
        typed_read_model(AggregateEdgeWork(
            aggregate_basis=BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
            bind_direct_edge=True, **common,
        )),
        typed_read_model(AggregateEdgeWork(
            aggregate_basis=BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
            bind_direct_edge=False, **common,
        )),
    ]


class CrossNormalizationBaselineContractTest(unittest.TestCase):
    def test_peak_sources_bind_the_original_field_and_complete_query_view(self):
        field = make_native_test_field(self._source(None), "horizontal")
        bottom, baseline = measure_registered_queries(field, self._queries())
        validate = lambda members: validate_peak_source_measurements(
            members, source_id=field.source_id, source_extent=field.source_extent)
        validate((bottom, baseline))
        original = next(group for group in bottom.peak_source_groups if group.complete)
        foreign = replace(original, source=replace(original.source, source_id="foreign-field"))
        forged_transitions = tuple(replace(point, peak_source=replace(point.peak_source, group_id=foreign.primitive_id))
            if point.peak_source is not None and point.peak_source.group_id == original.primitive_id else point
            for point in bottom.transitions)
        forged = replace(bottom, transitions=forged_transitions,
            peak_source_groups=tuple(foreign if group is original else group for group in bottom.peak_source_groups))
        with self.assertRaisesRegex(ValueError, "source/kernel context"):
            validate((forged, baseline))
        changed_view = replace(original, measurement_domain_px=(
            original.measurement_domain_px[0] + 1, original.measurement_domain_px[1]))
        forged = replace(bottom, peak_source_groups=tuple(
            changed_view if group is original else group for group in bottom.peak_source_groups))
        with self.assertRaisesRegex(ValueError, "query view"):
            validate((forged, baseline))
        with self.assertRaisesRegex(ValueError, "normalization source"):
            validate((bottom, replace(baseline, peak_trace_sources=())))
        understated = replace(bottom, coverage=replace(bottom.coverage,
            peak_source_value_visit_bound=bottom.coverage.peak_source_value_visit_bound - 1))
        with self.assertRaisesRegex(ValueError, "value work"):
            validate((understated, baseline))

    @staticmethod
    def _queries():
        traces = (0, 10, 20, 30, 40, 50)
        scale = PositiveInterval.exact(81.5144220962)
        interval = FiniteInterval(1824.3751429638355, 1997.0)
        bottom = PhotoBoundaryMeasurementQuery(
            query_id="bottom", registration_index=0, lane_id="lane:0",
            purpose=QueryPurpose.BOTTOM_CORRIDOR,
            boundary_axis=BoundaryAxis.Y, trace_positions_px=traces,
            search_intervals_px=(interval,) * len(traces),
            transition_ownership_intervals_px=(interval,) * len(traces),
            expected_support_px=50.0, boundary_axis_scale_px_per_mm=scale,
            trace_axis_scale_px_per_mm=scale, measurement_halo_px=26,
            registration_provenance_ids=("bottom-intent",),
        )
        baseline = replace(
            bottom, query_id="cross-baseline", registration_index=1,
            purpose=QueryPurpose.CROSS_BASELINE,
            search_intervals_px=(FiniteInterval(0.0, 1997.0),) * len(traces),
            transition_ownership_intervals_px=(FiniteInterval(0.0, 1997.0),) * len(traces),
        )
        return bottom, baseline

    @staticmethod
    def _source(outer_edge: int | None):
        values = np.zeros(1998, dtype=np.uint8)
        values[:1888] = 100 + 2 * (np.arange(1888) % 2)
        if outer_edge is not None:
            values[outer_edge:] = 255
        return np.repeat(values[:, None], 51, axis=1)

    @classmethod
    def _complete_normalization_record(cls):
        """Build a complete current-source ledger for report replay.

        The validator now requires the candidate-independent Cross role batch
        even for this normalization-focused contract.  Keep the fixture
        synthetic, but construct every new receipt through its production
        owners so the test still exercises the real source/ledger coupling.
        """
        bottom, baseline = cls._queries()
        coarse_long = replace(
            bottom,
            query_id="coarse-long",
            registration_index=0,
            purpose=QueryPurpose.COARSE_STRIP_LONG,
            boundary_axis=BoundaryAxis.X,
            search_intervals_px=(FiniteInterval(0.0, 50.0),) * 6,
            transition_ownership_intervals_px=(FiniteInterval(0.0, 50.0),) * 6,
        )
        coarse_short = replace(
            bottom,
            query_id="coarse-short",
            registration_index=1,
            purpose=QueryPurpose.COARSE_STRIP_SHORT,
            search_intervals_px=(FiniteInterval(0.0, 1997.0),) * 6,
            transition_ownership_intervals_px=(FiniteInterval(0.0, 1997.0),) * 6,
        )
        top = replace(
            bottom,
            query_id="top",
            registration_index=2,
            purpose=QueryPurpose.TOP_CORRIDOR,
        )
        bottom = replace(bottom, query_id="bottom", registration_index=3)
        baseline = replace(baseline, registration_index=4)
        sequence = replace(
            baseline,
            query_id="sequence-baseline",
            registration_index=5,
            purpose=QueryPurpose.SEQUENCE_BASELINE,
            boundary_axis=BoundaryAxis.X,
            boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
            search_intervals_px=(FiniteInterval(0.0, 50.0),) * 6,
            transition_ownership_intervals_px=(FiniteInterval(0.0, 50.0),) * 6,
        )
        window = replace(
            sequence,
            query_id="sequence-window",
            registration_index=6,
            purpose=QueryPurpose.SEQUENCE_ANCHOR_WINDOW,
        )
        field = make_native_test_field(cls._source(1926), "horizontal")
        measured = measure_registered_queries(
            field,
            (coarse_long, coarse_short, top, bottom, baseline, sequence, window),
        )
        exterior = ExteriorRegionMeasurement.not_requested(
            ExteriorRegionQuery(
                "lane:0", "horizontal", Box(0, 0, 51, 1998),
                81.5144220962, "plan:test",
            ),
        )
        phase = fit_template_phase((), phase_template(1))
        bounds, _ = _bounds_for_lane(
            exterior.query.work_box, len(measured) + 1, phase.template.count,
        )
        coverage = tuple(item.coverage for item in measured)
        pixel_queries = sum(
            item.pixel_query_count for item in coverage
        )
        value_visits = sum(item.value_visit_bound for item in coverage)
        sequence_profile = BasicAxisProfile(
            "sequence", len(measured[5].query.trace_positions_px),
            measured[5].query.trace_positions_px, (),
        )
        polarity_persistent = sequence_connection_persistent_input_bound(
            measured, 0, exterior.query.work_box.height,
        )
        with source_identity_scope():
            polarity = prepare_sequence_polarity_views(
                (measured[6],), (), sequence_profile, (),
                reference_trace_px=25.0,
                boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
                maximum_value_visits=max(
                    0, bounds.max_pixel_queries - pixel_queries - value_visits,
                ),
                maximum_temporary_bytes=bounds.max_peak_temporary_bytes,
                persistent_input_bytes=polarity_persistent,
                normalization_baseline=measured[5],
            )

        with source_identity_scope():
            top_observation = fit_format_bound_boundary_observation(
                measured[2],
                transition_ids=tuple(
                    item.transition_id for item in measured[2].transitions
                ),
                role=BoundaryRole.TOP,
                source_axis_long=BoundaryAxis.Y,
                boundary_axis_scale_px_per_mm=PositiveInterval.exact(
                    measured[2].query.boundary_axis_scale_px_per_mm.maximum,
                ),
                minimum_independent_support_regions=1,
            )
            bottom_observation = fit_format_bound_boundary_observation(
                measured[3],
                transition_ids=tuple(
                    item.transition_id for item in measured[3].transitions
                ),
                role=BoundaryRole.BOTTOM,
                source_axis_long=BoundaryAxis.Y,
                boundary_axis_scale_px_per_mm=PositiveInterval.exact(
                    measured[3].query.boundary_axis_scale_px_per_mm.maximum,
                ),
                minimum_independent_support_regions=1,
            )
            assert top_observation is not None
            assert bottom_observation is not None
            top_binding = CrossRoleBinding.from_measurement(
                _canonical_cross_run(top_observation, measured[2]),
                top_observation,
                lane_reference_trace_px=25.0,
                boundary_axis=BoundaryAxis.Y,
            )
            bottom_binding = CrossRoleBinding.from_measurement(
                _canonical_cross_run(bottom_observation, measured[3]),
                bottom_observation,
                lane_reference_trace_px=25.0,
                boundary_axis=BoundaryAxis.Y,
            )
        original_observations = (top_observation, bottom_observation)
        original_regions = tuple(
            item.physical_line_region for item in original_observations
            if item.physical_line_region is not None
        )
        base = RegisteredCrossEvidence(
            (top_binding,),
            (bottom_binding,),
            original_observations,
            2,
            native_position_projection_count=len(original_regions),
            native_position_projection_vertex_count=sum(
                len(item.vertices) for item in original_regions
            ),
        )
        pre_source_visits = sum(
            item.peak_source_value_visit_bound
            + item.native_texture_value_visit_bound
            for item in coverage
        ) + polarity.proof.work.value_visit_bound
        pre_late_peak = late_measurement_peak(
            coverage,
            None,
            sequence=None,
            source_width_chain_retained_bytes=0,
            sequence_polarity=polarity.proof.work,
            coherent_cross_role=None,
        )
        coherent_persistent = (
            pre_late_peak
            + phase.receipt.peak_temporary_bytes
            + cross_registration_retained_byte_bound(base, before_membership=True)
            + cross_membership_storage_bound(base, measured[2], measured[3])
        )
        coherent_max_visits = max(
            0, bounds.max_pixel_queries - pixel_queries - pre_source_visits,
        )
        base = apply_coherent_cross_roles(
            base,
            top_measurement=measured[2],
            bottom_measurement=measured[3],
            maximum_value_visits=coherent_max_visits,
            maximum_temporary_bytes=bounds.max_peak_temporary_bytes,
            persistent_input_bytes=coherent_persistent,
        )
        coherent = base.coherent_role_work

        coarse_receipt = CoarseStripSupportReceipt(
            2,
            len(measured[0].query.trace_positions_px)
            + len(measured[1].query.trace_positions_px),
            measured[0].coverage.registered_coordinate_count
            + measured[1].coverage.registered_coordinate_count,
            measured[0].coverage.pixel_query_count
            + measured[1].coverage.pixel_query_count,
            max(measured[0].coverage.peak_temporary_bytes,
                measured[1].coverage.peak_temporary_bytes),
            2,
            0,
        )
        coarse = CoarseStripSupport(
            "lane:0",
            CoarseAxisSupport(
                FiniteInterval(0.0, 50.0), None,
                CoarseSupportAuthority.HOLDER_CONSERVATIVE, (),
            ),
            CoarseAxisSupport(
                FiniteInterval(0.0, 1997.0), None,
                CoarseSupportAuthority.HOLDER_CONSERVATIVE, (),
            ),
            None,
            None,
            CoarseEnclosingResolution(
                EvidenceState.UNAVAILABLE, (), None,
                CoarseEnclosingResolutionFailureKind.PAIR_UNAVAILABLE,
            ),
            coarse_receipt,
        )
        association, association_work = associate_coarse_native_lines(
            coarse, measured, base,
            maximum_value_visits=max(
                0,
                bounds.max_pixel_queries
                - pixel_queries
                - pre_source_visits
                - coherent.value_visit_bound,
            ),
            maximum_temporary_bytes=max(
                0,
                bounds.max_peak_temporary_bytes
                - late_measurement_peak(
                    coverage,
                    None,
                    sequence=None,
                    source_width_chain_retained_bytes=0,
                    sequence_polarity=polarity.proof.work,
                    coherent_cross_role=coherent,
                ),
            ),
        )
        assert not association
        assert coherent is not None
        cross_input = TemplateCrossInput(
            template=phase.template,
            fixed_height_px=1.0,
            top_bindings=base.top_bindings,
            bottom_bindings=base.bottom_bindings,
            registered_trace_coordinates_px=measured[2].query.trace_positions_px,
            boundary_axis=BoundaryAxis.Y,
            registered_top_run_count=base.registered_top_run_count,
            registered_bottom_run_count=base.registered_bottom_run_count,
            coherent_role_work_bound_exceeded=coherent.bound_exceeded,
        )
        source_id = measured[4].peak_trace_sources[0].source_id
        queries = [_measurement_set_read_model(item) for item in measured]
        record = {
            "measurement": {
                "layout": "horizontal",
                "source_id": source_id,
                "source_extent": {"width": 51, "height": 1998},
            },
            "development": {
                "measurement": {
                    "field": {"source_id": source_id},
                    "source_lanes": [{
                        "domain": {
                            "lane_id": "lane:0",
                            "source_axis_long": "x",
                            "work_box": {
                                "left": 0, "top": 0,
                                "right": 51, "bottom": 1998,
                            },
                        },
                        "axis_scale_intervals": {
                            "height_axis_px_per_mm": {
                                "maximum": 81.5144220962,
                            },
                        },
                    }],
                    "queries": queries,
                    "exterior_regions": [typed_read_model(exterior)],
                },
                "lanes": [{
                    "lane_id": "lane:0",
                    "template_spec": {
                        "template_id": "plan:test:spec",
                        "count": 1,
                    },
                }],
            },
            "photo_geometry": {"lanes": []},
        }
        production_lane = {
            "lane_id": "lane:0",
            "exterior_region_measurement": typed_read_model(exterior),
            "aggregate_edge_work": _empty_aggregate_edge_work(),
            "coarse_native_associations": [],
            "coarse_native_association_work": typed_read_model(association_work),
            "native_continuity": None,
            "native_continuity_work": None,
            "base_cross_registration": typed_read_model(base),
            "coherent_cross_role_work": typed_read_model(coherent),
            "sequence_connections": None,
            "sequence_connection_work": None,
            "sequence_polarity_views": typed_read_model(polarity.proof),
            "sequence_polarity_work": typed_read_model(polarity.proof.work),
            "native_separator_core_work": None,
        }
        record["photo_geometry"]["lanes"] = [production_lane]
        measurement_work = {
            "aggregate_edge_work": _empty_aggregate_edge_work(),
            "native_separator_core_work": None,
            "projection_snapshot_work": None,
            "coverage_receipts": [item["coverage"] for item in queries],
            "exterior_work": None,
            "coarse_native_association_work": typed_read_model(association_work),
            "native_continuity_work": None,
            "sequence_connection_work": None,
            "sequence_polarity_work": typed_read_model(polarity.proof.work),
            "coherent_cross_role_work": typed_read_model(coherent),
            "photo_frame_cross_role_value_visit_bound": 0,
            "source_width_chain_retained_bytes": 0,
            "source_width_chain_value_visit_bound": 0,
            "measurement_query_count": len(measured),
            "completed_query_count": sum(item["coverage"]["complete"] for item in queries),
            "pixel_query_count": sum(item["coverage"]["pixel_query_count"] for item in queries),
            "peak_temporary_bytes": combined_measurement_peak(
                coverage,
                None,
                None,
                association_work,
                None,
                0,
                polarity.proof.work,
                coherent,
            ),
        }
        lane = record["development"]["lanes"][0]
        lane.update({
            "measurement_work": measurement_work,
            "base_cross_registration": typed_read_model(base),
            "cross_input": typed_read_model(cross_input),
            "phase_competition": typed_read_model(phase),
            "search": {"coarse_strip_support": typed_read_model(coarse),
                       "sequence_profile": typed_read_model(polarity.sequence_profile),
                       "broad_material_profile": typed_read_model(BasicAxisProfile(
                           "sequence", field.source_extent.width, (), ()))},
            "observations": {
                "sequence_edges": [],
                "cross_height_edges": [],
                "broad_material_edges": [],
                "raw_material_bands": [],
            },
        })
        return record

    def test_remote_step_does_not_erase_unchanged_local_material(self):
        records = []
        for outer_edge in (None, 1926, 1980):
            source = self._source(outer_edge)
            bottom, baseline = measure_registered_queries(
                make_native_test_field(source, "horizontal"), self._queries(),
            )
            self.assertEqual(baseline.transitions, ())
            self.assertEqual(baseline.cross_height_transitions, ())
            self.assertEqual(baseline.broad_material_transitions, ())
            inner = tuple(t for t in bottom.transitions if 1880.0 <= t.coordinate_px <= 1895.0)
            self.assertEqual(len(inner), 6)
            self.assertTrue(all(t.tone_z >= 3.0 for t in inner))
            records.append(tuple((t.left_tone_mean, t.right_tone_mean,
                                  t.left_texture_mean, t.right_texture_mean) for t in inner))
        self.assertEqual(records[0], records[1])
        self.assertEqual(records[0], records[2])

    def test_fixture_exposes_query_local_normalization_coupling(self):
        secondary = []
        for outer_edge in (None, 1926):
            measured = measure_trace(
                self._source(outer_edge)[:, 0],
                FiniteInterval(1824.3751429638355, 1997.0), 81.5144220962,
                PHOTO_BOUNDARY_MEASUREMENT_SPEC,
            )
            index = int(np.flatnonzero(measured.coordinates == 1888)[0])
            secondary.append(max(measured.tone_z[index], measured.texture_z[index]))
        self.assertGreater(secondary[0], 3.0)
        self.assertLess(secondary[1], 3.0)

    def test_cross_windows_require_exactly_one_matching_baseline(self):
        bottom, baseline = self._queries()
        field = make_native_test_field(self._source(1926), "horizontal")
        with self.assertRaisesRegex(ValueError, "baseline"):
            measure_registered_queries(field, (bottom,))
        with self.assertRaisesRegex(ValueError, "baseline"):
            measure_registered_queries(field, (bottom, baseline, replace(
                baseline, query_id="duplicate-baseline", registration_index=2,
            )))
        for invalid in (
            replace(baseline, boundary_axis=BoundaryAxis.X),
            replace(baseline, lane_id="lane:other"),
            replace(baseline, boundary_axis_scale_px_per_mm=PositiveInterval.exact(80.0)),
            replace(baseline, trace_positions_px=(0, 10, 20, 30, 40, 49)),
            replace(baseline, search_intervals_px=(FiniteInterval(1850.0, 1997.0),) * 6,
                    transition_ownership_intervals_px=(FiniteInterval(1850.0, 1997.0),) * 6),
        ):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "baseline"):
                measure_registered_queries(field, (bottom, invalid))

    def test_baseline_never_emits_an_out_of_window_transition(self):
        source = self._source(None)
        source[1000:1200] = 200
        bottom, baseline = measure_registered_queries(
            make_native_test_field(source, "horizontal"), self._queries(),
        )
        self.assertEqual(baseline.transitions, ())
        self.assertTrue(all(t.coordinate_px >= 1824.0 for t in bottom.transitions))

    def test_common_baseline_keeps_window_and_axis_invariance(self):
        records = []
        for vertical in (False, True):
            source = self._source(1926)
            queries = self._queries()
            if vertical:
                source = source.T.copy()
                queries = tuple(replace(query, boundary_axis=BoundaryAxis.X) for query in queries)
            field = make_native_test_field(source, "vertical" if vertical else "horizontal")
            for lower in (1800.0, 1824.3751429638355, 1840.0):
                bottom, baseline = queries
                window = FiniteInterval(lower, 1997.0)
                bottom = replace(bottom, search_intervals_px=(window,) * 6,
                                 transition_ownership_intervals_px=(window,) * 6)
                measured, _baseline = measure_registered_queries(field, (bottom, baseline))
                inner = tuple(t for t in measured.transitions if 1880.0 <= t.coordinate_px <= 1895.0)
                self.assertEqual(len(inner), 6)
                records.append(tuple((t.gradient_z, t.tone_z, t.texture_z,
                                      t.localization_interval_px) for t in inner))
        self.assertTrue(all(record == records[0] for record in records))

    def test_batch_memory_counts_all_traces_but_not_window_views_twice(self):
        queries = self._queries()
        field = make_native_test_field(self._source(1926), "horizontal")
        bottom, baseline = measure_registered_queries(field, queries)
        # Eight returned float64 arrays plus one int32 coordinate array per
        # baseline trace; 26 pixels at each source end are outside the kernel.
        retained_bytes = 6 * (1998 - 52) * (8 * 8 + 4)
        self.assertGreaterEqual(baseline.coverage.peak_temporary_bytes, retained_bytes)
        radius = PHOTO_BOUNDARY_MEASUREMENT_SPEC.local_measurement_work_radius_px(81.5144220962)
        self.assertEqual(baseline.coverage.pixel_query_count, 6 * 1998 * (2 * radius + 2))
        self.assertEqual(bottom.coverage.pixel_query_count, 6 * (1998 - 1825))
        duplicate_view = replace(queries[0], query_id="second-view", registration_index=2)
        same_bottom, same_baseline, _view = measure_registered_queries(field, (*queries, duplicate_view))
        self.assertEqual(same_baseline.coverage.peak_temporary_bytes, baseline.coverage.peak_temporary_bytes)
        self.assertEqual(same_bottom.transitions, bottom.transitions)

    def test_baseline_groups_release_pixel_arrays_before_measuring_next_axis(self):
        bottom, baseline = self._queries()
        sequence_baseline = replace(
            baseline, query_id="sequence-baseline", registration_index=2,
            purpose=QueryPurpose.SEQUENCE_BASELINE, boundary_axis=BoundaryAxis.X,
            boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
            search_intervals_px=(FiniteInterval(0.0, 50.0),) * 6,
            transition_ownership_intervals_px=(FiniteInterval(0.0, 50.0),) * 6,
        )
        sequence_window = replace(
            sequence_baseline, query_id="sequence-window", registration_index=3,
            purpose=QueryPurpose.SEQUENCE_ANCHOR_WINDOW,
        )
        original = registered_measurement._premeasure_registered_windows
        prior_buffers = []
        calls = []

        def observe(*args, prefix_cache_budget_bytes, native_broad):
            self.assertTrue(all(reference() is None for reference in prior_buffers))
            result = original(*args, prefix_cache_budget_bytes=prefix_cache_budget_bytes,
                              native_broad=native_broad)
            calls.append(args[1].purpose)
            prior_buffers.extend(weakref.ref(item.coordinates) for item in result[0][args[1].query_id])
            return result

        with patch.object(registered_measurement, "_premeasure_registered_windows", side_effect=observe):
            records = measure_registered_queries(
                make_native_test_field(self._source(1926), "horizontal"),
                (bottom, baseline, sequence_baseline, sequence_window),
            )
        self.assertEqual(calls, [QueryPurpose.CROSS_BASELINE, QueryPurpose.SEQUENCE_BASELINE])
        self.assertEqual(tuple(item.query.registration_index for item in records), (0, 1, 2, 3))
        self.assertTrue(all(reference() is None for reference in prior_buffers))

    def test_report_rejects_lost_baseline_evidence_and_forged_work(self):
        record = self._complete_normalization_record()
        exterior = _read_common_proof(
            record["development"]["measurement"]["exterior_regions"][0],
            ExteriorRegionMeasurement,
        )
        _validate_registered_normalization(record)

        def relink_work(value):
            """Keep aggregate receipts self-consistent for each raw fault."""
            lane = value["development"]["lanes"][0]
            work = lane["measurement_work"]
            receipts = [
                item["coverage"]
                for item in value["development"]["measurement"]["queries"]
            ]
            work["coverage_receipts"] = deepcopy(receipts)
            work["measurement_query_count"] = len(receipts)
            work["completed_query_count"] = (
                sum(item["complete"] for item in receipts)
            )
            work["pixel_query_count"] = (
                sum(item["pixel_query_count"] for item in receipts)
            )
            # Keep the already-paid polarity/CoH live owners in the peak
            # while reflecting any raw coverage peak edits.
            work["peak_temporary_bytes"] = max(
                work["peak_temporary_bytes"],
                *(item["peak_temporary_bytes"] for item in receipts),
            )

        for fault in ("missing", "evidence", "axis", "lane_extent", "pixels", "memory", "ledger",
                      "region_missing", "region_duplicate", "region_column", "region_seed", "region_scale",
                      "region_parent", "region_work", "region_completed", "region_registered_work",
                      "region_measured"):
            invalid = deepcopy(record)
            members = invalid["development"]["measurement"]["queries"]
            raw = members[4]
            if fault == "missing":
                members.pop(4)
                for index, item in enumerate(members):
                    item["query"]["registration_index"] = index
            elif fault == "evidence":
                raw["transitions"] = deepcopy(members[2]["transitions"])
                self.assertTrue(raw["transitions"])
                raw["transition_count"] = len(raw["transitions"])
            elif fault == "axis":
                raw["query"]["boundary_axis"] = "x"
            elif fault == "lane_extent":
                invalid["development"]["measurement"]["source_lanes"][0]["domain"]["work_box"]["bottom"] -= 1
            elif fault == "pixels":
                raw["coverage"]["pixel_query_count"] = 0
            elif fault == "memory":
                # Even a self-consistent lane ledger cannot erase retained
                # arrays for the other five traces in the baseline batch.
                raw["coverage"]["peak_temporary_bytes"] = (1998 - 52) * 68
            elif fault.startswith("region_"):
                regions = invalid["development"]["measurement"]["exterior_regions"]
                region = regions[0]
                if fault == "region_missing":
                    regions.clear()
                elif fault == "region_duplicate":
                    regions.append(deepcopy(region))
                elif fault == "region_column":
                    region["sides"] = [{"maximum_side": False}]
                elif fault == "region_seed":
                    region["availability"] = "query_unobservable"
                elif fault == "region_work":
                    region["work"]["pixel_query_count"] = 1
                elif fault in {"region_completed", "region_registered_work"}:
                    pass
                elif fault == "region_measured":
                    regions[0] = typed_read_model(measure_exterior_region(
                        make_native_test_field(self._source(1926), "horizontal"), exterior.query,
                    ))
                else:
                    query = replace(exterior.query, **(
                        {"scale_px_per_mm": 10.} if fault == "region_scale"
                        else {"registration_provenance_id": "different-plan"}
                    ))
                    regions[0] = typed_read_model(ExteriorRegionMeasurement.not_requested(query))
            relink_work(invalid)
            if fault == "region_completed":
                invalid["development"]["lanes"][0]["measurement_work"]["measurement_query_count"] += 1
                invalid["development"]["lanes"][0]["measurement_work"]["completed_query_count"] += 1
            elif fault == "region_registered_work":
                invalid["development"]["lanes"][0]["measurement_work"]["exterior_work"] = typed_read_model(exterior.work)
            if fault == "ledger":
                invalid["development"]["lanes"][0]["measurement_work"]["pixel_query_count"] -= 1
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                _validate_registered_normalization(invalid)


if __name__ == "__main__":
    unittest.main()
