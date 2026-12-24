from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import FiniteInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_stock_raster_boundary import close_scanner_stock_barrier
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_raster_axis_coverage import (
    ScannerStockAxisInput, fixed_compartment_window_starts, plan_scanner_stock_axis_coverage,
    raster_axis_coverage_bounds,
)


class RasterAxisCoverageContractTest(unittest.TestCase):
    def test_common_position_protects_each_interpretation_without_a_border_preference(self):
        from x5crop.detection.photo_geometry.template_raster_axis_coverage import RasterAxisCoverage, common_raster_starts

        limits = (FiniteInterval(11.5, 111.5), FiniteInterval(113.5, 213.5), FiniteInterval(232.5, 332.5))
        for axis in (BoundaryAxis.X, BoundaryAxis.Y):
            for direction in (1, -1):
                def plan(middle):
                    intervals = (limits[0], middle, limits[-1])
                    stock = ScannerStockAxisInput(limits, intervals[::direction], (4,)*3)
                    return RasterAxisCoverage(WorkspaceExtent(350, 350), intervals[::direction],
                                              (FiniteInterval(0., 1.),)*3, stock)

                head = plan(limits[1])
                extended = plan(FiniteInterval(113.25, 214.))
                # Only the union of this slot’s obligations constrains its optional border.
                self.assertEqual(common_raster_starts((head, extended), 110., axis, direction)[1],
                                 FiniteInterval(104., 113.25))
                starts = common_raster_starts((head, extended), 120., axis, direction)
                self.assertGreaterEqual(starts[1].minimum+120., 214.)
                self.assertLessEqual(starts[1].maximum, 113.25)
                with self.assertRaises(ValueError):
                    common_raster_starts((head, plan(FiniteInterval(110., 229.))), 110., axis, direction)

    def test_registered_cells_require_the_original_slot_in_both_directions(self):
        from x5crop.detection.photo_geometry.template_phase_output import _common_stock_mapping, _stock_member_mapping

        limits = (FiniteInterval(10., 48.), FiniteInterval(52., 90.))
        contacts = ((1, FiniteInterval(48., 52.)),)
        ends = SimpleNamespace(photo_limits=limits, shared_contacts=contacts)
        cells = tuple(SimpleNamespace(ordinal=i, cell=SimpleNamespace(top=t, bottom=t+10))
                      for i, t in ((1, 25), (2, 65)))
        raster = SimpleNamespace(ends=ends, scene_parents=('a', 'b'), confirmed=cells)
        for axis, direction in ((BoundaryAxis.X, 1), (BoundaryAxis.Y, -1)):
            extent = WorkspaceExtent(100, 61) if axis == BoundaryAxis.X else WorkspaceExtent(61, 100)
            divider = SimpleNamespace(lane_id='lane', width_axis=axis, source_shape=(100, 61),
                roles=SimpleNamespace(direction=direction),
                connected_optical=SimpleNamespace(raster_texture=raster),
                partition=SimpleNamespace(unassigned=(), compartments=(1, 2)))
            placement = SimpleNamespace(width_axis=axis, lane_id='lane', output_slot_count=2,
                sequence_fit=SimpleNamespace(template=SimpleNamespace(direction=direction)))

            def mapped(spans=limits, shared=contacts):
                inputs = ScannerStockAxisInput(limits, spans[::direction], (4, 4), shared)
                return _stock_member_mapping(divider, placement, inputs, extent)

            def member(spans):
                plan = ScannerStockAxisInput(limits, spans[::direction], (4, 4), contacts)
                proof = SimpleNamespace(coverage=SimpleNamespace(scanner_stock=plan, source_extent=extent),
                                        scene_parents=raster.scene_parents)
                return SimpleNamespace(placement=placement, raster_protection=proof, physical_refutation=None)

            first = member(limits)
            second = member((FiniteInterval(24.5, 43.), FiniteInterval(60., 74.5)))
            self.assertTrue(_common_stock_mapping(divider, (first, second)))
            missing = member((limits[0], FiniteInterval(60., 74.499)))
            self.assertFalse(_common_stock_mapping(divider, (second, first, missing)))
            self.assertFalse(_common_stock_mapping(divider, (missing, second, first)))
            missing.physical_refutation = object()
            self.assertTrue(_common_stock_mapping(divider, (first, missing, second)))
            self.assertFalse(_common_stock_mapping(divider, (missing,)))
            self.assertTrue(mapped())
            self.assertFalse(mapped(limits[::-1]))
            self.assertFalse(mapped((FiniteInterval(-.6, 48.), limits[1])))
            self.assertFalse(mapped((FiniteInterval(24.6, 48.), limits[1])))
            self.assertFalse(mapped(shared=()))
            placement.lane_id = 'another'
            self.assertFalse(mapped())
            placement.lane_id = 'lane'
            divider.partition.unassigned = (1,)
            self.assertFalse(mapped())
            divider.partition.unassigned = ()
            divider.roles.direction = -direction
            self.assertFalse(mapped())

    def test_full_height_protection_does_not_grant_any_cross_fit_or_partial_role(self):
        from x5crop.domain import EvidenceState
        from x5crop.detection.photo_geometry.template_phase_output import (
            CrossFailureKind, CrossFitStatus, NativePhaseOutputFailure, SourceFrameWidthAuthorityBasis,
            _raster_member_eligible,
        )

        authority = SimpleNamespace(state=EvidenceState.SUPPORTED, aperture_domain_required_role_indices=())
        phase = SimpleNamespace(best='fit', direct_role_binding_authority=authority)
        pairs = SimpleNamespace(is_width_independent=True, projection_px=FiniteInterval(98., 102.))
        width = SimpleNamespace(basis=SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
            matches_placement=lambda fit: fit == 'fit', native_complete_width_component=pairs,
            width_px=pairs.projection_px)
        cross = SimpleNamespace(status=CrossFitStatus.UNRESOLVED,
            failure_kind=CrossFailureKind.DIRECT_ROLE_AUTHORITY_UNAVAILABLE,
            aperture_aspect_ratio_authority=SimpleNamespace(blocks_cross_resolution=False),
            best=SimpleNamespace(boundary_use=OutputBoundaryUse.APERTURE_PAIR))
        context = SimpleNamespace(competition=cross, terminal_protection=None,
                                  source_scan_geometry='own', initial_source_scan_geometry='own')
        native = SimpleNamespace(failure_kind=NativePhaseOutputFailure.NATIVE_INPUTS_UNAVAILABLE,
                                 context=None, placements=(), output_footprints=())
        self.assertTrue(_raster_member_eligible(context, phase, width, native))
        width.basis = SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS
        self.assertTrue(_raster_member_eligible(context, phase, width, native))
        for item, name, value in (
                (width, 'width_px', FiniteInterval(98., 101.9)), (pairs, 'is_width_independent', False),
                (width, 'native_complete_width_component', None),
                (phase, 'best', 'borrowed'), (width, 'basis', None),
                (authority, 'aperture_domain_required_role_indices', (1,)),
                (cross, 'status', CrossFitStatus.BOUND_EXCEEDED),
                (cross, 'failure_kind', None), (cross.aperture_aspect_ratio_authority, 'blocks_cross_resolution', True),
                (context, 'source_scan_geometry', 'changed'),
                (native, 'failure_kind', NativePhaseOutputFailure.WORK_BOUND_EXCEEDED),
                (native, 'context', 'registered'), (native, 'placements', ('survivor',))):
            old = getattr(item, name)
            setattr(item, name, value)
            self.assertFalse(_raster_member_eligible(context, phase, width, native), name)
            setattr(item, name, old)

    def test_the_space_between_photos_is_not_an_exclusive_partition_of_borders(self):
        spans = (FiniteInterval(1.0, 40.0), FiniteInterval(68.0, 80.0))
        self.assertEqual(
            fixed_compartment_window_starts(spans, spans, (60., 60.), 145),
            (FiniteInterval(-.5, 1.), FiniteInterval(20., 68.)),
        )

    def test_original_scene_reads_remain_chargeable_after_replay(self):
        from x5crop.detection.photo_geometry.template_phase_output import PhaseMemberRasterProtection

        limits = (FiniteInterval(10., 48.), FiniteInterval(52., 90.))
        measured = ScannerStockAxisInput(limits, limits, (4, 4))
        coverage = SimpleNamespace(scanner_stock=measured)
        receipt = PhaseMemberRasterProtection((), coverage, (), ('left', 'right'), None)
        raster = SimpleNamespace(ends=SimpleNamespace(photo_limits=limits), scene_parents=receipt.scene_parents,
                                 confirmed=tuple(range(6)))
        divider = SimpleNamespace(connected_optical=SimpleNamespace(raster_texture=raster),
                                  partition=SimpleNamespace(unassigned=(), compartments=(1, 2)))
        placement = SimpleNamespace(frames=(1, 2))
        units = raster_axis_coverage_bounds(placement, scanner_stock=measured)[0] + 2 * 256 + 8 * 16
        member = SimpleNamespace(placement=placement, work=SimpleNamespace(guarded_coverage_work_units=units))
        with self.assertRaisesRegex(ValueError, 'texture'):
            receipt.verify_charge(member, divider)
        member.work.guarded_coverage_work_units += 6 * 32
        receipt.verify_charge(member, divider)

    def test_subpixel_gap_does_not_restrict_optional_borders(self):
        spans = (FiniteInterval(20.0, 60.6), FiniteInterval(61.4, 90.0))
        self.assertIsNotNone(fixed_compartment_window_starts(spans, spans, 55., 140))

    def test_separate_widths_preserve_both_original_photo_domains(self):
        spans = (FiniteInterval(16.0, 39.0), FiniteInterval(44.0, 72.0))
        self.assertEqual(fixed_compartment_window_starts(spans, spans, (50., 48.), 100),
                         (FiniteInterval(-.5, 16.), FiniteInterval(24., 44.)))
        self.assertIsNone(fixed_compartment_window_starts(spans, (FiniteInterval(16., 45.), spans[1]), 50., 100))

    def test_complete_photo_protection_remains_independent_of_adjacent_windows(self):
        fit = SimpleNamespace(template=SimpleNamespace(count=2, direction=1))
        from x5crop.detection.photo_geometry.source_geometry import SourceFixedOutputSize
        size = SourceFixedOutputSize("scanner-stock", 60. / 1.06, 100. / 1.06)
        source = SimpleNamespace(fixed_output_size=size, height_state=SimpleNamespace(
            extent_projection_px=lambda: FiniteInterval.exact(100.)))
        placement = SimpleNamespace(source_scan_geometry=source, sequence_fit=fit, output_slot_count=2,
            width_axis=BoundaryAxis.X, cross_fit=SimpleNamespace(boundary_use=OutputBoundaryUse.APERTURE_PAIR),
            photo_frame_measurement_scope=None)
        phase = SimpleNamespace(best=fit)
        measured = (FiniteInterval(10., 50.), FiniteInterval(62., 102.))
        original = (FiniteInterval(5., 52.), FiniteInterval(55., 105.))
        extent = WorkspaceExtent(140, 100)
        scan = ScannerStockAxisInput(measured, original, (4, 6))
        result = plan_scanner_stock_axis_coverage(placement, phase, extent, scan)
        self.assertEqual(raster_axis_coverage_bounds(SimpleNamespace(frames=(None, None)), scanner_stock=scan),
                         (4096 + 8192 + 320, 8192 + 8192 + 2560))
        with self.assertRaises(ValueError):
            raster_axis_coverage_bounds(SimpleNamespace(frames=(None,)), scanner_stock=scan)
        with self.assertRaises(ValueError):
            ScannerStockAxisInput(measured, original, (4,))
        self.assertEqual(result.requested_long_start_intervals_px,
                         (FiniteInterval(-.5, 5.), FiniteInterval(45., 55.)))
        self.assertEqual(result.required_long_intervals_px, original)
        shared = ScannerStockAxisInput(measured, original, (4, 6), ((1, FiniteInterval(52., 60.)),))
        both = plan_scanner_stock_axis_coverage(placement, phase, extent, shared)
        self.assertEqual(both.required_long_intervals_px, (FiniteInterval(5., 60.), FiniteInterval(52., 105.)))
        outside = ScannerStockAxisInput(measured, original, (4, 6), ((1, FiniteInterval(49., 60.)),))
        self.assertIsNone(plan_scanner_stock_axis_coverage(placement, phase, extent, outside))

        reaches_neighbor = (FiniteInterval(5., 62.2), original[1])
        self.assertIsNone(plan_scanner_stock_axis_coverage(
            placement, phase, extent, ScannerStockAxisInput(measured, reaches_neighbor, (4, 6))))

    def test_fixed_border_can_extend_into_a_neighbor_after_full_photo_protection(self):
        measured = (FiniteInterval(10., 38.), FiniteInterval(40., 71.), FiniteInterval(74., 106.))
        protected = (measured[0], FiniteInterval(39., 73.), measured[2])
        result = fixed_compartment_window_starts(measured, protected, width=40., long_length=118)
        self.assertEqual(result[1], FiniteInterval(33., 39.))
        for own, allowed in zip(protected, result, strict=True):
            self.assertLessEqual(allowed.maximum, own.minimum)
            self.assertGreaterEqual(allowed.minimum + 40., own.maximum)
        unresolved = (measured[0], FiniteInterval(36., 73.), measured[2])
        self.assertIsNone(fixed_compartment_window_starts(measured, unresolved, 40., 118))
        self.assertIsNone(fixed_compartment_window_starts(measured, protected, 33., 118))

    def test_exact_physical_width_does_not_lose_its_only_feasible_start(self):
        span = FiniteInterval(128.9164392957988, 5035.5)
        self.assertGreater(span.maximum-span.width, span.minimum)
        self.assertEqual(fixed_compartment_window_starts((span,), (span,), span.width, 5100),
                         (FiniteInterval.exact(span.minimum),))
        self.assertIsNone(fixed_compartment_window_starts((span,), (span,), span.width-1.e-7, 5100))

    def test_stock_must_reach_the_actual_edge_or_its_original_scanner_background(self):
        palette = (65000, 65100, 65200)
        rgb = np.zeros((18, 96, 3), dtype=np.uint16)
        rgb[:, :64] = (1200, 1500, 1800)
        rgb[:, 64:] = palette
        stock = np.zeros(rgb.shape[:2], dtype=bool)
        stock[:, :64] = True
        wall = close_scanner_stock_barrier(rgb, stock, palette, (2, 4, 2))
        self.assertTrue(wall.all())

        rgb[:, -1] = (25000, 28000, 34000)
        self.assertIsNone(close_scanner_stock_barrier(rgb, stock, palette, (2, 4, 2)))
