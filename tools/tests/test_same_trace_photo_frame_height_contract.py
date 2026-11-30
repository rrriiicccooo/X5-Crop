"""Contracts for common-source-trace native Frame height projection."""

from __future__ import annotations

from dataclasses import replace
import math
from types import SimpleNamespace
import unittest

from tools.tests.test_native_photo_frame_height_contract import (
    _binding,
    _direct_fit,
    _frame_fixture,
)
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_photo_frame_height import (
    frame_pair_height_interval,
    native_frame_height_members,
    native_photo_frame_height_measurement_bounds,
)
from x5crop.detection.photo_geometry.template_cross_model import CrossRoleBinding


REFERENCE_TRACE = 10.0


def _line_binding(
    scope,
    role,
    coordinate,
    slope,
    *,
    physical_slopes=None,
    raw_overrides=None,
    name="same-trace",
):
    """Make a typed binding with a deliberately small analytic line family."""

    base = _binding(scope, role, coordinate, slope=slope, name=name)
    angle = math.degrees(math.atan(slope))
    traces = tuple(scope.registered_trace_coordinates_px)
    raw = tuple(
        FiniteInterval.exact(coordinate + slope * (trace - REFERENCE_TRACE))
        for trace in traces
    )
    if raw_overrides:
        raw = tuple(
            raw_overrides.get(trace, interval)
            for trace, interval in zip(traces, raw, strict=True)
        )
    slopes = (slope,) if physical_slopes is None else physical_slopes
    vertices = tuple((coordinate, item) for item in slopes)
    return replace(
        base,
        coordinate_interval_px=FiniteInterval.exact(coordinate),
        fit_interval_px=FiniteInterval.exact(coordinate),
        full_interval_px=FiniteInterval.exact(coordinate),
        canonical_direction_degrees=angle,
        fit_direction_interval_degrees=FiniteInterval.exact(angle),
        full_direction_interval_degrees=FiniteInterval.exact(angle),
        observed_direction_interval_degrees=FiniteInterval.exact(angle),
        trace_position_intervals_px=raw,
        physical_line_region=PhysicalLineRegion(REFERENCE_TRACE, vertices),
    )


def _pair(
    scope,
    *,
    top_coordinate=100.0,
    bottom_coordinate=160.0,
    top_slope=0.0,
    bottom_slope=0.0,
    top_physical_slopes=None,
    bottom_physical_slopes=None,
    top_raw_overrides=None,
    bottom_raw_overrides=None,
    name="same-trace",
):
    top = _line_binding(
        scope,
        BoundaryRole.TOP,
        top_coordinate,
        top_slope,
        physical_slopes=top_physical_slopes,
        raw_overrides=top_raw_overrides,
        name=name,
    )
    bottom = _line_binding(
        scope,
        BoundaryRole.BOTTOM,
        bottom_coordinate,
        bottom_slope,
        physical_slopes=bottom_physical_slopes,
        raw_overrides=bottom_raw_overrides,
        name=name,
    )
    fit = _direct_fit(
        scope,
        top_coordinate,
        bottom_coordinate,
        name=name,
    )
    return replace(
        fit,
        fixed_height_px=FiniteInterval.exact(bottom_coordinate - top_coordinate),
        top_canonical_px=top_coordinate,
        bottom_canonical_px=bottom_coordinate,
        top_fit_interval_px=top.fit_interval_px,
        bottom_fit_interval_px=bottom.fit_interval_px,
        top_full_interval_px=top.full_interval_px,
        bottom_full_interval_px=bottom.full_interval_px,
        direct_bindings=(top, bottom),
        height_compatibility_px=FiniteInterval(0.0, 200.0),
    )


def _trace_domain(scope):
    traces = scope.registered_trace_coordinates_px
    return FiniteInterval(float(min(traces)), float(max(traces)))


def _analytic_hull(
    trace_domain,
    top_families,
    bottom_families,
    top_raw=(),
    bottom_raw=(),
):
    """Independent oracle: enumerate affine states and raw event traces."""

    events = {trace_domain.minimum, trace_domain.maximum}
    top_raw = dict(top_raw)
    bottom_raw = dict(bottom_raw)
    events.update(top_raw)
    events.update(bottom_raw)
    lower = []
    upper = []
    for trace in sorted(events):
        top_values = [position + slope * (trace - REFERENCE_TRACE)
                      for position, slope in top_families]
        bottom_values = [position + slope * (trace - REFERENCE_TRACE)
                         for position, slope in bottom_families]
        if trace in top_raw:
            top_values.extend(top_raw[trace])
        if trace in bottom_raw:
            bottom_values.extend(bottom_raw[trace])
        lower.append(min(bottom_values) - max(top_values))
        upper.append(max(bottom_values) - min(top_values))
    return FiniteInterval(min(lower), max(upper))


class SameTracePhotoFrameHeightContractTest(unittest.TestCase):
    def test_common_tilt_cancels_when_top_and_bottom_share_the_same_trace(self):
        _, _, _, scopes = _frame_fixture()
        fit = _pair(
            scopes[0], top_slope=0.2, bottom_slope=0.2, name="common-tilt"
        )
        domain = _trace_domain(scopes[0])
        actual = frame_pair_height_interval(fit.direct_bindings[0], fit.direct_bindings[1],
                                            REFERENCE_TRACE, domain)
        self.assertEqual(actual, FiniteInterval.exact(60.0))
        self.assertAlmostEqual(
            fit.direct_bindings[0].projected_shift_px(
                source_trace_px=REFERENCE_TRACE, target_trace_px=70.0
            ),
            12.0,
        )

    def test_from_measurement_nonzero_angle_matches_cross_projection_owner(self):
        angle = math.degrees(math.atan(0.2))
        run = SimpleNamespace(
            role_hint=BoundaryRole.TOP,
            run_id="same-trace:registered-run",
            trace_coordinates_px=(0, 50, 100),
            support_fraction=0.9,
            continuous_support_fraction=0.9,
        )
        observation = SimpleNamespace(
            role=BoundaryRole.TOP,
            observation_id=ObservationId("same-trace:registered-observation"),
            coordinate_interval_px=FiniteInterval.exact(100.0),
            fit_residual_px=0.0,
            canonical_direction_degrees=angle,
            fit_angle_interval_degrees=FiniteInterval.exact(angle),
            full_direction_interval_degrees=FiniteInterval.exact(angle),
            physical_line_region=None,
            independent_support_region_count=3,
            source_spanning_continuous=True,
            left_background_preference_fraction=1.0,
            right_background_preference_fraction=1.0,
        )
        binding = CrossRoleBinding.from_measurement(
            run, observation, lane_reference_trace_px=REFERENCE_TRACE
        )
        self.assertAlmostEqual(
            binding.projected_shift_px(
                source_trace_px=REFERENCE_TRACE, target_trace_px=100.0
            ),
            18.0,
        )

    def test_independent_slopes_and_whole_domain_endpoints_match_oracle(self):
        _, _, _, scopes = _frame_fixture()
        fit = _pair(
            scopes[0], top_slope=0.1, bottom_slope=0.2, name="different-slopes"
        )
        domain = _trace_domain(scopes[0])
        actual = frame_pair_height_interval(fit.direct_bindings[0], fit.direct_bindings[1],
                                            REFERENCE_TRACE, domain)
        expected = _analytic_hull(
            domain,
            ((100.0, 0.1),),
            ((160.0, 0.2),),
        )
        self.assertEqual(actual, expected)
        self.assertEqual(actual, FiniteInterval(61.5, 66.0))

    def test_physical_line_family_vertices_are_preserved(self):
        _, _, _, scopes = _frame_fixture()
        fit = _pair(
            scopes[0],
            top_physical_slopes=(0.1, 0.2),
            bottom_physical_slopes=(0.1, 0.2),
            name="joint-family",
        )
        domain = _trace_domain(scopes[0])
        actual = frame_pair_height_interval(fit.direct_bindings[0], fit.direct_bindings[1],
                                            REFERENCE_TRACE, domain)
        expected = _analytic_hull(
            domain,
            ((100.0, 0.0), (100.0, 0.1), (100.0, 0.2)),
            ((160.0, 0.0), (160.0, 0.1), (160.0, 0.2)),
        )
        self.assertEqual(actual, expected)
        self.assertEqual(actual, FiniteInterval(48.0, 72.0))

    def test_interior_raw_spikes_expand_height_monotonically(self):
        _, _, _, scopes = _frame_fixture()
        domain = _trace_domain(scopes[0])
        base_fit = _pair(scopes[0], name="raw-base")
        expanded_fit = _pair(
            scopes[0],
            top_raw_overrides={55: FiniteInterval(95.0, 120.0)},
            bottom_raw_overrides={55: FiniteInterval(160.0, 185.0)},
            name="raw-spike",
        )
        base = frame_pair_height_interval(
            base_fit.direct_bindings[0], base_fit.direct_bindings[1],
            REFERENCE_TRACE, domain
        )
        expanded = frame_pair_height_interval(
            expanded_fit.direct_bindings[0], expanded_fit.direct_bindings[1],
            REFERENCE_TRACE, domain
        )
        expected = _analytic_hull(
            domain,
            ((100.0, 0.0), (95.0, 0.0), (120.0, 0.0)),
            ((160.0, 0.0), (160.0, 0.0), (185.0, 0.0)),
            top_raw=((55.0, (95.0, 120.0)),),
            bottom_raw=((55.0, (160.0, 185.0)),),
        )
        self.assertEqual(base, FiniteInterval.exact(60.0))
        self.assertEqual(expanded, expected)
        self.assertEqual(expanded, FiniteInterval(40.0, 90.0))
        self.assertLessEqual(expanded.minimum, base.minimum)
        self.assertGreaterEqual(expanded.maximum, base.maximum)

    def test_member_or_hull_keeps_every_pair_and_bounds_are_monotonic(self):
        _, _, _, scopes = _frame_fixture()
        pairs = tuple(
            (_pair(scope, name=f"member-{ordinal}") ,)
            for ordinal, scope in enumerate(scopes, 1)
        )
        records = native_frame_height_members(scopes, pairs)
        expected = tuple(
            frame_pair_height_interval(
                fit.direct_bindings[0],
                fit.direct_bindings[1],
                fit.lane_reference_trace_px,
                FiniteInterval(
                    scope.domain.projected_boundaries_px[0].minimum,
                    scope.domain.projected_boundaries_px[1].maximum,
                ),
            )
            for scope, (fit,) in zip(scopes, pairs, strict=True)
        )
        self.assertEqual(tuple(item[2] for item in records), expected)
        self.assertEqual(
            FiniteInterval(
                min(item.minimum for item in expected),
                max(item.maximum for item in expected),
            ),
            FiniteInterval(60.0, 60.0),
        )
        base_bounds = native_photo_frame_height_measurement_bounds(scopes, pairs)
        wider = tuple(
            (replace(fit, direct_bindings=(
                replace(fit.direct_bindings[0], trace_position_intervals_px=(
                    *fit.direct_bindings[0].trace_position_intervals_px[:-1],
                    FiniteInterval(0.0, 200.0),
                )),
                fit.direct_bindings[1],
            )),)
            for fit, scope in zip((item[0] for item in pairs), scopes, strict=True)
        )
        wider_bounds = native_photo_frame_height_measurement_bounds(scopes, wider)
        self.assertGreaterEqual(wider_bounds[0], base_bounds[0])
        self.assertGreaterEqual(wider_bounds[1], base_bounds[1])


if __name__ == "__main__":
    unittest.main()
