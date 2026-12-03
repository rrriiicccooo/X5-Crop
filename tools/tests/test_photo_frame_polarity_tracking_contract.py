"""Same-sign local tracking must preserve the original complete raw evidence."""

from dataclasses import replace
import math
import unittest

from tools.tests.test_photo_domain_support_contract import _measurement, _texture_coverage
from tools.tests.test_photo_frame_measurement_view_contract import _domains, SOURCE_EXTENT
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementSet
from x5crop.detection.photo_geometry.photo_frame_polarity_tracking import add_photo_frame_polarity_regions
from x5crop.detection.photo_geometry.template_photo_frame_measurement import PhotoFrameMeasurementView
from x5crop.detection.photo_geometry.transition_tracking import track_side_transition_regions, _track_transition_regions
from x5crop.detection.photo_geometry.line_observations import TransitionRegionMeasurementBasis
from x5crop.run_local_identity import source_identity_scope


TRACES = tuple(range(25, 76, 5))


def _case(axis=BoundaryAxis.X, *, role=BoundaryRole.TOP, weak=False, wrong_background=False, partial=False,
          narrow_physical=False):
    _, parent = _measurement(TRACES, width_axis=axis, source_extent=SOURCE_EXTENT,
                             role=role)
    points = []
    for index, base in enumerate(parent.transitions):
        positive_position = float(20 + index % 2)
        for label, polarity, position in (('inner', 1, positive_position),
                                          ('opposite', -1, 41.0 - positive_position), ('stable', 1, 60.0)):
            if label == 'inner' and partial and index >= 7:
                continue
            texture = replace(base.native_background_texture,
                query=replace(base.native_background_texture.query, boundary_coordinate_px=int(position)),
                left_texture_mean=(4.0 if polarity == -1 or wrong_background else 1.0),
                right_texture_mean=(1.0 if polarity == -1 or wrong_background else 4.0))
            if role == BoundaryRole.BOTTOM:
                texture = replace(texture, left_texture_mean=texture.right_texture_mean,
                                  right_texture_mean=texture.left_texture_mean)
            radius = 0.1 if narrow_physical else 1.0
            points.append(replace(base,
                transition_id=ObservationId(f'local-polarity:{axis.value}:{label}:{index}'),
                canonical_coordinate_px=position,
                localization_interval_px=FiniteInterval(position-radius, position+radius),
                physical_position_interval_px=FiniteInterval(position-radius, position+radius),
                gradient_z=2.0 if weak and polarity == 1 and index == 5 else 5.0,
                tone_z=5.0, texture_z=5.0,
                polarity=polarity if role == BoundaryRole.TOP else -polarity,
                texture_sample_coordinate_px=int(position), native_background_texture=texture))
    transitions = tuple(points)
    secondary_texture = replace(points[-1].native_background_texture,
        query=replace(points[-1].native_background_texture.query, boundary_coordinate_px=40))
    secondary = replace(points[-1], transition_id=ObservationId('local-polarity:secondary'),
        canonical_coordinate_px=40.0, localization_interval_px=FiniteInterval(39.0,41.0),
        physical_position_interval_px=FiniteInterval(39.0,41.0), texture_sample_coordinate_px=40,
        native_background_texture=secondary_texture, polarity=0, gradient_z=0.0, tone_z=5.0)
    transitions = (*transitions, secondary)
    coordinates = sum(math.floor(interval.maximum)-math.ceil(interval.minimum)+1
                      for interval in parent.query.search_intervals_px)
    coverage = replace(parent.coverage,registered_coordinate_count=coordinates,
        completed_coordinate_count=coordinates,
        pixel_query_count=coordinates+parent.coverage.native_texture_pixel_query_count)
    measured = PhotoBoundaryMeasurementSet(parent.query,parent.state,transitions,(),
        _texture_coverage(coverage,transitions))
    return PhotoFrameMeasurementView(measured,_domains(axis)[0])


def _mixed(view):
    return track_side_transition_regions((view,),
        reference_trace_px=view.domain.common_interior_px.center,
        boundary_axis_scale_px_per_mm=view.query.boundary_axis_scale_px_per_mm,
        minimum_independent_support_regions=1)


class PhotoFramePolarityTrackingContractTest(unittest.TestCase):
    def test_opposite_nearest_peaks_do_not_hide_a_complete_same_sign_line(self):
        for axis in BoundaryAxis:
            for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM):
                self._assert_complete_same_sign_line(axis, role)

    def _assert_complete_same_sign_line(self, axis, role):
        with self.subTest(axis=axis, role=role), source_identity_scope():
            view = _case(axis, role=role)
            before = view.transitions
            original = _mixed(view)
            self.assertTrue(original)
            combined = add_photo_frame_polarity_regions(view, original,
                reference_trace_px=view.domain.common_interior_px.center)
            self.assertEqual(combined[:len(original)],original)
            self.assertTrue(all(a is b for a,b in zip(combined,original)))
            inner = frozenset(p.transition_id for p in before if ':inner:' in str(p.transition_id))
            additions = combined[len(original):]
            self.assertEqual(len(additions),1)
            self.assertEqual(frozenset(additions[0].transition_ids),inner)
            self.assertEqual(additions[0].trace_support_count,len(TRACES))
            self.assertEqual(additions[0].independent_support_region_count,3)
            self.assertIs(view.transitions,before)
            self.assertEqual({p.polarity for p in before},{-1,0,1})

    def test_weak_wrong_side_incomplete_and_physically_inconsistent_views_stay_out(self):
        for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM):
            for option in ('weak','wrong_background','partial','narrow_physical'):
                with self.subTest(role=role,option=option), source_identity_scope():
                    view = _case(role=role,**{option:True})
                    original = _mixed(view)
                    combined = add_photo_frame_polarity_regions(view, original,
                        reference_trace_px=view.domain.common_interior_px.center)
                    self.assertIs(combined,original)

    def test_existing_same_raw_line_is_not_duplicated(self):
        with source_identity_scope():
            view = _case()
            original = _track_transition_regions((view,),
                reference_trace_px=view.domain.common_interior_px.center,
                boundary_axis_scale_px_per_mm=view.query.boundary_axis_scale_px_per_mm,
                minimum_independent_support_regions=1,
                measurement_basis=TransitionRegionMeasurementBasis.DIRECT_TRACE,_direct_polarity=1)
            self.assertTrue(original)
            self.assertIs(add_photo_frame_polarity_regions(view,original,
                reference_trace_px=view.domain.common_interior_px.center),original)

    def test_a_global_measurement_cannot_claim_local_support(self):
        view = _case()
        with self.assertRaisesRegex(TypeError,'scoped view'):
            add_photo_frame_polarity_regions(view.parent,(),
                reference_trace_px=view.domain.common_interior_px.center)
