"""Original physical intercepts must reach the Cross pairing boundary."""

from dataclasses import replace
from types import SimpleNamespace
import math
import unittest

from tools.tests.cross_fixture_support import aspect_input, template
from tools.tests.test_photo_domain_support_contract import _measurement
from x5crop.domain import FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.boundary_fitting import fit_format_bound_boundary_observation
from x5crop.detection.photo_geometry.line_observations import SourceCoordinateLine
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.robust_line_fit import physical_line_region
from x5crop.detection.photo_geometry.template_cross import fit_template_cross
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossFitStatus, CrossLineProjectionBasis, CrossRoleBinding,
)
from x5crop.detection.photo_geometry.template_output import _aperture_binding_positions


TRACES = (10, 50, 90)


def _native(role, coordinate, interval, *, axis=BoundaryAxis.Y, reference=50.0):
    observation, _ = _measurement(TRACES, role=role)
    raw_intervals = tuple(interval for _ in TRACES)
    region = physical_line_region(tuple(zip(TRACES, raw_intervals)), 0.05, reference)
    observation = replace(observation,
        observation_id=ObservationId(f'physical-intercept:{role.value}:{coordinate}'),
        line=SourceCoordinateLine(1.0 if axis == BoundaryAxis.X else 0.0,
            1.0 if axis == BoundaryAxis.Y else 0.0, coordinate,
            FiniteInterval(10.0,90.0), BoundaryAxis.Y if axis == BoundaryAxis.X else BoundaryAxis.X),
        offset_interval_px=FiniteInterval(coordinate-0.25, coordinate+0.25),
        left_background_preference_fraction=1.0 if role == BoundaryRole.TOP else 0.0,
        right_background_preference_fraction=1.0 if role == BoundaryRole.BOTTOM else 0.0,
        trace_position_intervals_px=raw_intervals, physical_line_region=region)
    run = SimpleNamespace(role_hint=role, run_id=f'run:{role.value}:{coordinate}',
        trace_coordinates_px=TRACES, support_fraction=1.0, continuous_support_fraction=1.0)
    return observation, run


def _bind(observation, run, *, axis=BoundaryAxis.Y, reference=50.0):
    return CrossRoleBinding.from_measurement(run, observation,
        lane_reference_trace_px=reference, boundary_axis=axis)


class CrossNativePositionContractTest(unittest.TestCase):
    def test_real_fitter_retains_a_wider_original_intercept_domain(self):
        _, measured = _measurement(TRACES)
        raw = tuple(replace(point,physical_position_interval_px=FiniteInterval(19.0,23.0))
                    for point in measured.transitions)
        measured = replace(measured,transitions=raw)
        observation = fit_format_bound_boundary_observation(measured,
            transition_ids=tuple(point.transition_id for point in raw),role=BoundaryRole.TOP,
            source_axis_long=BoundaryAxis.X,boundary_axis_scale_px_per_mm=PositiveInterval.exact(1.0))
        self.assertIsNotNone(observation)
        self.assertIsNotNone(observation.physical_line_region)
        run = SimpleNamespace(role_hint=BoundaryRole.TOP,run_id='real-fitter-run',
            trace_coordinates_px=TRACES,support_fraction=1.0,continuous_support_fraction=1.0)
        value = _bind(observation,run)
        self.assertLess(value.fit_interval_px.maximum,23.0)
        self.assertGreaterEqual(value.full_interval_px.maximum,23.0)
        self.assertEqual(value.trace_position_intervals_px,tuple(p.physical_position_interval_px for p in raw))

    def test_original_joint_projection_is_retained_on_both_axes_and_references(self):
        for axis in BoundaryAxis:
            for reference in (25.0, 50.0, 150.0):
                with self.subTest(axis=axis,reference=reference):
                    observation, run = _native(BoundaryRole.TOP,100.0,
                        FiniteInterval(100.0,110.0),axis=axis)
                    value = _bind(observation,run,axis=axis,reference=reference)
                    physical = observation.physical_line_region.project(reference)
                    self.assertEqual(value.coordinate_interval_px,FiniteInterval(99.75,100.25))
                    self.assertEqual(value.fit_interval_px,value.coordinate_interval_px)
                    self.assertEqual(value.full_interval_px,FiniteInterval(
                        min(99.75,physical.minimum),max(100.25,physical.maximum)))
                    self.assertIs(value.physical_line_region,observation.physical_line_region)
                    self.assertIs(value.trace_position_intervals_px,observation.trace_position_intervals_px)

    def test_interval_sweep_keeps_an_original_physical_height_closure(self):
        for axis in BoundaryAxis:
            with self.subTest(axis=axis):
                top, tr = _native(BoundaryRole.TOP,100.0,FiniteInterval(100.0,110.0),axis=axis)
                bottom, br = _native(BoundaryRole.BOTTOM,350.0,FiniteInterval(340.0,350.0),axis=axis)
                a, b = _bind(top,tr,axis=axis), _bind(bottom,br,axis=axis)
                self.assertGreater(b.fit_interval_px.minimum-a.fit_interval_px.maximum,240.0)
                result = fit_template_cross(aspect_input(template=template(),
                    fixed_height_px=240.0,lane_reference_trace_px=50.0,
                    registered_trace_coordinates_px=TRACES,top_bindings=(a,),bottom_bindings=(b,)))
                self.assertEqual(result.status,CrossFitStatus.RESOLVED)
                self.assertTrue(result.best.direct_pair)
                self.assertEqual(result.best.bottom_canonical_px-result.best.top_canonical_px,240.0)

    def test_physical_height_still_cannot_grant_a_missing_photo_role(self):
        top, tr = _native(BoundaryRole.TOP,100.0,FiniteInterval(100.0,110.0))
        bottom, br = _native(BoundaryRole.BOTTOM,350.0,FiniteInterval(340.0,350.0))
        top = replace(top,left_background_preference_fraction=0.0)
        bottom = replace(bottom,right_background_preference_fraction=0.0)
        result = fit_template_cross(aspect_input(template=template(),fixed_height_px=240.0,
            lane_reference_trace_px=50.0,registered_trace_coordinates_px=TRACES,
            top_bindings=(_bind(top,tr),),bottom_bindings=(_bind(bottom,br),)))
        self.assertNotEqual(result.status,CrossFitStatus.RESOLVED)

    def test_missing_joint_keeps_original_statistical_interval(self):
        observation, run = _native(BoundaryRole.TOP,100.0,FiniteInterval(100.0,110.0))
        value = _bind(replace(observation,physical_line_region=None),run)
        self.assertEqual(value.full_interval_px,value.fit_interval_px)

    def test_statistical_review_uses_fit_position_and_keeps_original_raw(self):
        observation, run = _native(BoundaryRole.TOP,100.0,FiniteInterval(100.0,110.0))
        value = _bind(observation,run)
        # Exercise the explicit basis independently of factory implementation.
        value = replace(value,full_interval_px=FiniteInterval(99.75,110.0))
        positions = _aperture_binding_positions(value,lane_reference_trace_px=50.0,
            support=FiniteInterval(50.0,50.0),
            line_projection_basis=CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT)
        self.assertEqual(min(positions),99.75)
        self.assertEqual(max(positions),110.0)  # raw at the same trace remains mandatory
        displaced = _aperture_binding_positions(value,lane_reference_trace_px=50.0,
            support=FiniteInterval(25.0,25.0),
            line_projection_basis=CrossLineProjectionBasis.RETAINED_REVIEW_STATISTICAL_FIT)
        expected = tuple(p + math.tan(math.radians(a))*(-25.0)
            for p in (99.75,100.25) for a in (-0.1,0.1))
        self.assertEqual((min(displaced),max(displaced)),(min(expected),max(expected)))
