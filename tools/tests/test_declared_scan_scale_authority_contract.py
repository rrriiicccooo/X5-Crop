"""Declared scan inputs retain their two axes and original relationship."""

from dataclasses import replace
import unittest

from tools.regression.report_validation import _read_common_proof
from tools.regression.photo_frame_output_validation import _geometry_key
from x5crop.configuration.scan_canvas import ScanCanvasDetectionConfiguration
from x5crop.detection.evidence.scan_canvas import CanvasAxisScaleIntervals, observe_scan_canvas
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.domain import FiniteInterval, PositiveInterval
from x5crop.formats import FramePhysicalSpec
from x5crop.formats.scan_canvas import ScanCanvasPhysicalSpec
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope


def _authority(width=10.0, height=10.01, *, profile_id='declared-window'):
    return CanvasAxisScaleIntervals(holder_profile_id=profile_id,
        width_axis_px_per_mm=PositiveInterval.exact(width),
        height_axis_px_per_mm=PositiveInterval.exact(height),
        scale_height_over_width=PositiveInterval.exact(height/width),
        source_width_axis='x', source_height_axis='y')


def _source(authority=None):
    return SourceScanGeometry.create(FramePhysicalSpec(10.0, 24.0, 2.0),
        scale_authority=_authority() if authority is None else authority)


class DeclaredScanScaleAuthorityContractTest(unittest.TestCase):
    def test_distinct_axis_points_are_preserved_in_the_same_source(self):
        source = _source()
        self.assertNotEqual(source.width_state.scale_authority, source.height_state.scale_authority)
        self.assertEqual(source.width_state.scale_authority, PositiveInterval.exact(10.0))
        self.assertEqual(source.height_state.scale_authority, PositiveInterval.exact(10.01))
        self.assertEqual(source.scale_authority.scale_height_over_width,
                         PositiveInterval.exact(10.01/10.0))
        self.assertEqual(_read_common_proof(typed_read_model(source), SourceScanGeometry), source)

    def test_inferred_width_keeps_height_and_original_axis_relationship(self):
        source = _source()
        width = source.width_state.intersect_inferred_extent(FiniteInterval(99.0, 101.0))
        changed = SourceScanGeometry.from_axis_states(source.frame_spec, width, source.height_state,
            scale_authority=source.scale_authority)
        self.assertEqual(changed.height_state, source.height_state)
        self.assertIs(changed.scale_authority, source.scale_authority)
        self.assertEqual(changed.width_state.observation_ids, ())

    def test_equal_numeric_scales_do_not_merge_foreign_holder_authority(self):
        source = _source()
        foreign = _source(replace(source.scale_authority, holder_profile_id='another-window'))
        self.assertEqual(source.width_state, foreign.width_state)
        self.assertEqual(source.height_state, foreign.height_state)
        with self.assertRaisesRegex(ValueError, 'scan-window authority'):
            source.intersect_source_state(foreign)

    def test_axis_state_cannot_be_relabelled_with_a_different_scale(self):
        source = _source()
        with self.assertRaisesRegex(ValueError, 'scan-window authority'):
            replace(source, scale_authority=_authority(height=10.1))
        raw = typed_read_model(source)
        raw['scale_authority'] = typed_read_model(_authority(height=10.1))
        with self.assertRaises(ValueError):
            _read_common_proof(raw, SourceScanGeometry)

    def test_declared_point_ratio_must_match_both_original_axes(self):
        with self.assertRaisesRegex(ValueError, 'ratio contradicts'):
            replace(_authority(), scale_height_over_width=PositiveInterval.exact(1.0))

    def test_matching_allowance_does_not_widen_declared_scale(self):
        profile = ScanCanvasPhysicalSpec('window', short_axis_mm=10.0, long_axis_mm=50.0)
        first = observe_scan_canvas(5001, 1000, 'horizontal',
            ScanCanvasDetectionConfiguration((profile,), profile_scale_tolerance_ratio=0.035))
        second = observe_scan_canvas(5001, 1000, 'horizontal',
            ScanCanvasDetectionConfiguration((profile,), profile_scale_tolerance_ratio=0.01))
        self.assertEqual(first.selected_profile, profile)
        self.assertEqual(first.axis_scales, second.axis_scales)
        self.assertEqual(first.axis_scales.width_axis_px_per_mm, PositiveInterval.exact(5001/50.0))
        self.assertEqual(first.axis_scales.height_axis_px_per_mm, PositiveInterval.exact(100.0))

    def test_vertical_source_keeps_original_axis_mapping(self):
        profile = ScanCanvasPhysicalSpec('window', short_axis_mm=10.0, long_axis_mm=50.0)
        evidence = observe_scan_canvas(5001, 1000, 'vertical', ScanCanvasDetectionConfiguration((profile,)))
        self.assertEqual(evidence.axis_scales.source_width_axis, 'y')
        self.assertEqual(evidence.axis_scales.source_height_axis, 'x')
        source = _source(evidence.axis_scales)
        self.assertEqual(source.scale_authority, evidence.axis_scales)

    def test_explicit_shared_scale_fact_is_retained_without_recomputing_ratio(self):
        interval = PositiveInterval(9.0, 11.0)
        authority = CanvasAxisScaleIntervals('shared-synthetic', interval, interval,
            PositiveInterval.exact(1.0), 'x', 'y')
        source = _source(authority)
        width = source.width_state.intersect_inferred_extent(FiniteInterval(99.0, 101.0))
        changed = SourceScanGeometry.from_axis_states(source.frame_spec, width, source.height_state,
            scale_authority=authority)
        self.assertEqual(changed.height_state, source.height_state)
        self.assertEqual(changed.scale_authority.scale_height_over_width, PositiveInterval.exact(1.0))

    def test_replay_restores_source_identity_with_its_original_scan_window(self):
        with source_identity_scope():
            source = _source()
            changed = SourceScanGeometry.from_axis_states(source.frame_spec,
                source.width_state.intersect_inferred_extent(FiniteInterval(99.0, 101.0)),
                source.height_state, scale_authority=source.scale_authority)
        with source_identity_scope(registered_keys=(("source-scan-geometry", _geometry_key(changed),
                                                    changed.geometry_id),)):
            replayed = SourceScanGeometry.from_axis_states(changed.frame_spec,
                changed.width_state, changed.height_state, scale_authority=changed.scale_authority)
            self.assertEqual(replayed.geometry_id, changed.geometry_id)
            foreign = SourceScanGeometry.from_axis_states(changed.frame_spec,
                changed.width_state, changed.height_state,
                scale_authority=replace(changed.scale_authority, holder_profile_id='foreign-window'))
            self.assertNotEqual(foreign.geometry_id, changed.geometry_id)


if __name__ == '__main__':
    unittest.main()
