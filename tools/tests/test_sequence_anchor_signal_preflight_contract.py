"""Original anchor signal preflight preserves the complete Sequence ledger."""

from dataclasses import replace
import math
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from tools.tests.photo_geometry_support import make_native_test_field
from tools.tests.test_sequence_connections_contract import _case, _prepare, _validate
from x5crop.domain import FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementQuery
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis,
    BoundaryRole,
    PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    QueryPurpose,
)
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis,
    BoundaryEdgeObservation,
)
from x5crop.detection.photo_geometry.registered_measurement import measure_registered_queries
from x5crop.detection.photo_geometry.robust_line_fit import physical_line_region
from x5crop.detection.photo_geometry.sequence_connections import (
    apply_sequence_connections,
    sequence_connection_requests,
)
from x5crop.detection.photo_geometry import native_trace_bridge_measurement as bridge


def _registered_case(*, low_trace: int | None = None):
    """Build the existing typed registered-query fixture with one optional weak row."""
    gray = np.full((180, 201), 30, dtype=np.uint8)
    for trace in range(180):
        edge = 60 + round(3 * math.sin(2 * math.pi * (trace - 20) / 40))
        gray[trace] = (30 + 170 * np.clip((np.arange(201) - edge) / 8.0, 0.0, 1.0)).astype(
            np.uint8
        )
    if low_trace is not None:
        # A real registered transition: its one-pixel impulse has a strong
        # gradient z-score but no registered tone/texture support.
        gray[low_trace] = 100
        gray[low_trace, 60] = 255

    field = make_native_test_field(gray, "horizontal")
    traces = (40, 60, 80, 100, 120, 140)
    scale = PositiveInterval.exact(20.0)
    baseline = PhotoBoundaryMeasurementQuery(
        "sequence:baseline",
        0,
        "lane:connection",
        QueryPurpose.SEQUENCE_BASELINE,
        BoundaryAxis.X,
        traces,
        (FiniteInterval(0.0, 200.0),) * len(traces),
        (FiniteInterval(0.0, 200.0),) * len(traces),
        120.0,
        scale,
        scale,
        SPEC.measurement_halo_px(20),
        ("registered:connection",),
    )
    window = replace(
        baseline,
        query_id="sequence:window",
        registration_index=1,
        purpose=QueryPurpose.SEQUENCE_ANCHOR_WINDOW,
        search_intervals_px=(FiniteInterval(40.0, 100.0),) * len(traces),
        transition_ownership_intervals_px=(FiniteInterval(40.0, 100.0),) * len(traces),
    )
    measurements = measure_registered_queries(field, (baseline, window))
    original = tuple(
        point
        for point in measurements[1].transitions
        if point.trace_coordinate_px in (60, 80, 100, 120)
    )
    assert len(original) == 4 and all(point.peak_source is not None for point in original)
    region = physical_line_region(
        tuple((point.trace_coordinate_px, point.physical_position_interval_px) for point in original),
        math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)),
        0.0,
    )
    center = original[0].canonical_coordinate_px
    protected = FiniteInterval(center - 2.0, center + 2.0)
    projected = region.project(0.0)
    parent = BoundaryEdgeObservation(
        ObservationId("native:parent"),
        "native:run",
        projected,
        0.0,
        center,
        FiniteInterval(center - 0.5, center + 0.5),
        FiniteInterval(
            min(protected.minimum, projected.minimum),
            max(protected.maximum, projected.maximum),
        ),
        tuple(point.transition_id for point in original),
        tuple(point.trace_coordinate_px for point in original),
        1,
        4 / 6,
        1.0,
        0.0,
        0.0,
        FiniteInterval.exact(0.0),
        FiniteInterval(-4.0, 4.0),
        BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE,
        ObservationId("aggregate:support"),
        (BoundaryRole.START,),
        physical_line_region=region,
        position_protection_interval_px=protected,
    )
    return field, parent, measurements


def _threshold_case(kind: str):
    """DTO boundary case; it intentionally makes no source-SHA claim."""
    field, parent, measurements = _case()
    window = measurements[1]
    thresholded = tuple(
        replace(
            point,
            gradient_z=SPEC.gradient_z_minimum,
            tone_z=SPEC.tone_or_texture_z_minimum if kind == "tone" else 0.0,
            texture_z=SPEC.tone_or_texture_z_minimum if kind == "texture" else 0.0,
        )
        if point.trace_coordinate_px in parent.trace_coordinates_px
        else point
        for point in window.transitions
    )
    return field, parent, (measurements[0], replace(window, transitions=thresholded))


class SequenceAnchorSignalPreflightContractTest(TestCase):
    def test_real_registered_low_secondary_anchor_fails_before_dense_pixels(self):
        case = _registered_case(low_trace=80)
        low = next(
            point
            for point in case[2][1].transitions
            if point.trace_coordinate_px == 80
        )
        self.assertGreaterEqual(low.gradient_z, SPEC.gradient_z_minimum)
        self.assertLess(max(low.tone_z, low.texture_z), SPEC.tone_or_texture_z_minimum)
        self.assertIsNotNone(low.peak_source)

        with patch.object(bridge, "measure_trace_rows", wraps=bridge.measure_trace_rows) as rows:
            evidence = _prepare(case)
        self.assertEqual(rows.call_count, 0)
        self.assertEqual(evidence.requests[0].failure_kind, "original_signal_unavailable")
        self.assertIsNone(evidence.assessments[0].constraint)
        self.assertIsNone(evidence.batch)
        _validate(case, evidence)

    def test_exact_threshold_accepts_gradient_and_either_secondary_channel(self):
        # These are typed transition DTO boundary cases only; they deliberately
        # do not assert that a modified DTO still matches its producer SHA.
        for kind in ("tone", "texture"):
            with self.subTest(kind=kind):
                field, parent, measurements = _threshold_case(kind)
                points = tuple(
                    point
                    for point in measurements[1].transitions
                    if point.trace_coordinate_px in parent.trace_coordinates_px
                )
                self.assertTrue(
                    all(point.gradient_z == SPEC.gradient_z_minimum for point in points)
                )
                requests = sequence_connection_requests(
                    (parent,), measurements, source_extent=field.source_extent
                )
                self.assertIsNone(requests[0].failure_kind)

    def test_aggregate_support_cannot_rewrite_low_secondary_and_raw_ledger_survives(self):
        case = _registered_case(low_trace=80)
        _field, parent, measurements = case
        evidence = _prepare(case)
        _validate(case, evidence)
        self.assertEqual(parent.measurement_basis, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
        self.assertEqual(parent.aggregate_support_id, ObservationId("aggregate:support"))
        self.assertEqual(evidence.parents, (parent,))
        self.assertEqual(evidence.measurements, measurements)
        self.assertEqual(evidence.parents[0].transition_ids, parent.transition_ids)
        self.assertEqual(
            len(evidence.measurements[1].transitions),
            len(measurements[1].transitions),
        )
        self.assertEqual(evidence.requests[0].failure_kind, "original_signal_unavailable")
        self.assertIsNone(evidence.assessments[0].constraint)
        self.assertEqual(apply_sequence_connections((parent,), evidence), (parent,))

    def test_original_anchors_pass_but_intermediate_dense_break_still_fails(self):
        case = _case(broken=True)
        with patch.object(bridge, "measure_trace_rows", wraps=bridge.measure_trace_rows) as rows:
            evidence = _prepare(case)
        self.assertGreater(rows.call_count, 0)
        _validate(case, evidence)
        self.assertNotEqual(evidence.requests[0].failure_kind, "original_signal_unavailable")
        self.assertEqual(evidence.requests[0].failure_kind, "original_connection_unavailable")
        self.assertIsNone(evidence.assessments[0].constraint)
        self.assertEqual(evidence.parents, (case[1],))
        self.assertEqual(evidence.measurements, case[2])

    def test_replay_rejects_tampered_original_signal_failure(self):
        case = _registered_case(low_trace=80)
        evidence = _prepare(case)
        _validate(case, evidence)
        tampered = replace(
            evidence,
            requests=(replace(evidence.requests[0], failure_kind=None),),
        )
        with self.assertRaisesRegex(ValueError, "continuity result"):
            _validate(case, tampered)


if __name__ == "__main__":
    import unittest

    unittest.main()
