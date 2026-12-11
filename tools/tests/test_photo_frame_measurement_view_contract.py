"""Contract tests for read-only native Frame measurement views."""

from __future__ import annotations

from dataclasses import replace
import unittest
from unittest.mock import patch

from tools.tests.test_photo_domain_support_contract import _measurement, _texture_coverage
from tools.tests.test_photo_frame_domain_contract import _fixture
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, WorkspaceExtent
from x5crop.detection.photo_geometry.measurement_model import (
    PhotoBoundaryMeasurementSet,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.native_background_texture import validate_native_background_textures
from x5crop.detection.photo_geometry.template_photo_frame_measurement import (
    PhotoFrameMeasurementView,
    photo_frame_measurement_views,
)
from x5crop.detection.photo_geometry.template_photo_frame_support import (
    native_photo_frame_domains,
)
from x5crop.detection.photo_geometry.transition_peak_source import (
    TransitionPeakGroupSource,
    TransitionPeakReference,
    TransitionPeakTraceSource,
)


SOURCE_EXTENT = WorkspaceExtent(300, 280)
FULL_TRACES = (22, 25, 40, 55, 70, 79, 105, 120, 135, 150, 185, 200, 215, 230)
FULL_COORDINATES = (20.0, 80.0, 100.0, 160.0, 180.0, 240.0)


def _domains(
    width_axis: BoundaryAxis,
    *,
    source_extent: WorkspaceExtent = SOURCE_EXTENT,
    coordinates: tuple[float, ...] = FULL_COORDINATES,
    slope_overrides: dict[int, float] | None = None,
):
    fit, direct, edges = _fixture(
        count=3,
        coordinates=coordinates,
        slope_overrides=slope_overrides,
    )
    return native_photo_frame_domains(
        fit,
        direct,
        edges,
        source_extent=source_extent,
        width_axis=width_axis,
    )


def _rich_measurement(
    width_axis: BoundaryAxis,
    role: BoundaryRole,
    *,
    traces: tuple[int, ...] = FULL_TRACES,
):
    """Use the existing typed measurement fixture and add a complete peak ledger."""

    _, base = _measurement(
        traces,
        width_axis=width_axis,
        source_extent=SOURCE_EXTENT,
        role=role,
    )
    # The original fixture has one peak per trace.  Keep all of those objects,
    # then add a second peak on trace 40 to prove views do not select by score.
    base_transitions = tuple(
        replace(
            transition,
            physical_position_interval_px=FiniteInterval(18.5, 21.5),
        )
        for transition in base.transitions
    )
    second = None
    if 40 in traces:
        multi_index = traces.index(40)
        original = replace(
            base_transitions[multi_index],
            physical_position_interval_px=FiniteInterval(18.5, 22.5),
        )
        texture = replace(
            original.native_background_texture,
            query=replace(
                original.native_background_texture.query,
                boundary_coordinate_px=25,
            ),
        )
        second = replace(
            original,
            transition_id=ObservationId(
                f"photo:frame-view:{role.value}:{width_axis.value}:trace40:second"
            ),
            canonical_coordinate_px=25.0,
            localization_interval_px=FiniteInterval(24.5, 25.5),
            physical_position_interval_px=FiniteInterval(22.5, 26.5),
            texture_sample_coordinate_px=25,
            native_background_texture=texture,
            polarity=-1,
        )
        transitions = (
            *base_transitions[:multi_index],
            original,
            second,
            *base_transitions[multi_index + 1 :],
        )
    else:
        transitions = base_transitions

    source_axis = (
        BoundaryAxis.Y if width_axis == BoundaryAxis.X else BoundaryAxis.X
    )
    source_length = (
        SOURCE_EXTENT.height
        if source_axis == BoundaryAxis.Y
        else SOURCE_EXTENT.width
    )
    sources = []
    groups = []
    for ordinal, trace in enumerate(traces):
        source = TransitionPeakTraceSource(
            f"photo:frame-view:{role.value}:{width_axis.value}:source:{trace}",
            SOURCE_EXTENT,
            source_axis,
            trace,
            (5, source_length - 10),
            1,
            1,
            3.0,
            3.0,
            f"{ordinal + 1:064x}",
        )
        if trace == 40 and second is not None:
            group = TransitionPeakGroupSource(
                source,
                (5, source_length - 10),
                (19, 26),
                ((1, (20,)), (-1, (25,))),
                (20, 25),
                "gradient",
                True,
            )
        else:
            group = TransitionPeakGroupSource(
                source,
                (5, source_length - 10),
                (19, 21),
                ((1, (20,)),),
                (20,),
                "gradient",
                False,
            )
        sources.append(source)
        groups.append(group)

    references = []
    for transition in transitions:
        group = groups[traces.index(transition.trace_coordinate_px)]
        if second is not None and transition is second:
            references.append(
                TransitionPeakReference(group.primitive_id, 1, 25, -1)
            )
        else:
            references.append(
                TransitionPeakReference(group.primitive_id, 0, 20, 1)
            )
    transitions = tuple(
        replace(transition, peak_source=reference)
        for transition, reference in zip(
            transitions, references, strict=True
        )
    )

    retained_bytes = (
        sum(source.retained_bytes for source in sources)
        + sum(group.retained_bytes for group in groups)
        + sum(reference.retained_bytes for reference in references)
    )
    value_visit_bound = (
        sum(source.signal_value_visit_count + 32 for source in sources)
        + sum(
            group.logical_value_visit_count
            + 8 * len(group.candidate_peak_coordinates_px)
            for group in groups
        )
    )
    coverage = _texture_coverage(
        base.coverage,
        transitions,
        peak_temporary_bytes=max(base.coverage.peak_temporary_bytes, retained_bytes),
        peak_source_value_visit_bound=value_visit_bound,
        peak_source_group_count=len(groups),
        peak_source_reference_count=len(references),
        peak_source_retained_bytes=retained_bytes,
        peak_source_capture_attempted=True,
        peak_source_preflight_completed=True,
    )
    return PhotoBoundaryMeasurementSet(
        base.query,
        base.state,
        transitions,
        base.cross_height_transitions,
        coverage,
        peak_trace_sources=tuple(sources),
        peak_source_groups=tuple(groups),
    )


def _unsupported_parent(parent):
    coverage = replace(
        parent.coverage,
        completed_trace_count=0,
        completed_coordinate_count=0,
        pixel_query_count=0,
        peak_temporary_bytes=0,
        native_texture_query_count=0,
        native_texture_completed_count=0,
        native_texture_pixel_query_count=0,
        native_texture_value_visit_bound=0,
        peak_source_value_visit_bound=0,
        peak_source_group_count=0,
        peak_source_reference_count=0,
        peak_source_retained_bytes=0,
        peak_source_capture_attempted=False,
        peak_source_preflight_completed=False,
        peak_source_planning_value_visit_bound=0,
        complete=False,
    )
    return PhotoBoundaryMeasurementSet(
        parent.query,
        EvidenceState.UNAVAILABLE,
        (),
        (),
        coverage,
    )


class PhotoFrameMeasurementViewContractTest(unittest.TestCase):
    def test_view_preserves_all_peaks_objects_ledger_and_only_subsets_query_lattice(self):
        top = _rich_measurement(BoundaryAxis.X, BoundaryRole.TOP)
        bottom = _rich_measurement(BoundaryAxis.X, BoundaryRole.BOTTOM)
        domains = _domains(BoundaryAxis.X)
        views = photo_frame_measurement_views(top, bottom, domains)
        self.assertEqual(len(views), 3)

        view, bottom_view = views[0]
        selected_indices = view.trace_indices
        expected_traces = tuple(
            top.query.trace_positions_px[index] for index in selected_indices
        )
        self.assertEqual(expected_traces, (25, 40, 55, 70))
        expected_query = replace(
            top.query,
            trace_positions_px=expected_traces,
            search_intervals_px=tuple(
                top.query.search_intervals_px[index]
                for index in selected_indices
            ),
            transition_ownership_intervals_px=tuple(
                top.query.transition_ownership_intervals_px[index]
                for index in selected_indices
            ),
            expected_support_px=domains[0].common_interior_px.width,
        )
        self.assertEqual(view.query, expected_query)
        self.assertEqual(view.coverage, top.coverage)
        self.assertIs(view.coverage, top.coverage)
        self.assertEqual(view.state, top.state)
        self.assertEqual(view.additional_pixel_query_count, 0)

        selected = tuple(
            transition
            for transition in top.transitions
            if transition.trace_coordinate_px in expected_traces
        )
        self.assertEqual(view.transitions, selected)
        for retained, original in zip(view.transitions, selected, strict=True):
            self.assertIs(retained, original)
            self.assertEqual(retained.transition_id, original.transition_id)
            self.assertEqual(retained.trace_ordinal, original.trace_ordinal)
        self.assertEqual(
            sum(transition.trace_coordinate_px == 40 for transition in view.transitions),
            2,
        )

        expected_sources = tuple(
            source
            for source in top.peak_trace_sources
            if source.trace_coordinate_px in expected_traces
        )
        expected_groups = tuple(
            group
            for group in top.peak_source_groups
            if group.source.trace_coordinate_px in expected_traces
        )
        self.assertEqual(view.peak_trace_sources, expected_sources)
        self.assertEqual(view.peak_source_groups, expected_groups)
        for retained, original in zip(
            view.peak_trace_sources, expected_sources, strict=True
        ):
            self.assertIs(retained, original)
        for retained, original in zip(
            view.peak_source_groups, expected_groups, strict=True
        ):
            self.assertIs(retained, original)
        self.assertEqual(view.scope_id, bottom_view.scope_id)

    def test_full_native_texture_kernel_crossing_domain_is_excluded_as_a_whole_trace(self):
        for width_axis in (BoundaryAxis.X, BoundaryAxis.Y):
            with self.subTest(width_axis=width_axis):
                top = _rich_measurement(width_axis, BoundaryRole.TOP)
                bottom = _rich_measurement(width_axis, BoundaryRole.BOTTOM)
                domains = _domains(width_axis)
                views = photo_frame_measurement_views(top, bottom, domains)
                self.assertEqual(len(views), 3)
                view = views[0][0]
                # Trace 22 is too close to the lower boundary and trace 79 is
                # too close to the upper boundary once the registered kernel
                # radius is applied.  Neither may leak a partial native kernel.
                self.assertNotIn(22, view.query.trace_positions_px)
                self.assertNotIn(79, view.query.trace_positions_px)
                self.assertTrue(
                    any(
                        transition.trace_coordinate_px == 22
                        for transition in top.transitions
                    )
                )
                self.assertTrue(
                    all(
                        transition.trace_coordinate_px in view.query.trace_positions_px
                        for transition in view.transitions
                    )
                )

    def test_parent_coverage_or_original_texture_loss_is_rejected(self):
        top = _rich_measurement(BoundaryAxis.X, BoundaryRole.TOP)
        bottom = _rich_measurement(BoundaryAxis.X, BoundaryRole.BOTTOM)
        domains = _domains(BoundaryAxis.X)
        self.assertEqual(
            photo_frame_measurement_views(
                _unsupported_parent(top), bottom, domains
            ),
            (),
        )

        missing_texture = replace(
            top,
            transitions=tuple(
                replace(transition, native_background_texture=None)
                if index == len(top.transitions) - 1
                else transition
                for index, transition in enumerate(top.transitions)
            ),
        )
        with self.assertRaisesRegex(ValueError, "native background texture"):
            photo_frame_measurement_views(missing_texture, bottom, domains)
        with self.assertRaisesRegex(ValueError, "native background texture"):
            PhotoFrameMeasurementView(missing_texture, domains[0])

    def test_frame_batch_checks_each_complete_texture_parent_once(self):
        axis = BoundaryAxis.X
        top = _rich_measurement(axis, BoundaryRole.TOP)
        bottom = _rich_measurement(axis, BoundaryRole.BOTTOM)
        domains = _domains(axis)
        with patch("x5crop.detection.photo_geometry.template_photo_frame_measurement.validate_native_background_textures",
                   wraps=validate_native_background_textures) as validate:
            views = photo_frame_measurement_views(top, bottom, domains)
        self.assertEqual(len(views), len(domains))
        self.assertEqual(validate.call_count, 2)
        self.assertIs(validate.call_args_list[0].args[0], top)
        self.assertIs(validate.call_args_list[1].args[0], bottom)

    def test_foreign_missing_and_duplicate_frame_collections_are_rejected(self):
        top = _rich_measurement(BoundaryAxis.X, BoundaryRole.TOP)
        bottom = _rich_measurement(BoundaryAxis.X, BoundaryRole.BOTTOM)
        domains = _domains(BoundaryAxis.X)
        with self.assertRaises(ValueError):
            photo_frame_measurement_views(top, bottom, domains[:-1])
        with self.assertRaises(ValueError):
            photo_frame_measurement_views(
                top, bottom, (domains[0], domains[0], domains[2])
            )
        foreign = (
            replace(domains[0], source_extent=WorkspaceExtent(301, 280)),
            domains[1],
            domains[2],
        )
        with self.assertRaises(ValueError):
            photo_frame_measurement_views(top, bottom, foreign)

        views = photo_frame_measurement_views(top, bottom, domains)
        self.assertEqual(
            len({pair[0].scope_id for pair in views}),
            3,
        )
        self.assertNotEqual(views[0][0].scope_id, views[1][0].scope_id)

    def test_factory_never_exposes_a_partial_prefix_for_empty_overlap_or_short_frames(self):
        top = _rich_measurement(BoundaryAxis.X, BoundaryRole.TOP)
        bottom = _rich_measurement(BoundaryAxis.X, BoundaryRole.BOTTOM)

        empty_domains = _domains(
            BoundaryAxis.X,
            slope_overrides={0: 0.5},
        )
        self.assertIsNone(empty_domains[0].common_interior_px)
        self.assertEqual(
            photo_frame_measurement_views(top, bottom, empty_domains),
            (),
        )

        overlap_domains = _domains(
            BoundaryAxis.X,
            coordinates=(20.0, 80.0, 20.0, 80.0, 180.0, 240.0),
        )
        self.assertEqual(overlap_domains, ())
        self.assertEqual(
            photo_frame_measurement_views(top, bottom, overlap_domains),
            (),
        )

        short_top = _rich_measurement(
            BoundaryAxis.X,
            BoundaryRole.TOP,
            traces=(25, 105, 120, 185, 200),
        )
        short_bottom = _rich_measurement(
            BoundaryAxis.X,
            BoundaryRole.BOTTOM,
            traces=(25, 105, 120, 185, 200),
        )
        short_domains = _domains(BoundaryAxis.X)
        self.assertEqual(
            photo_frame_measurement_views(
                short_top, short_bottom, short_domains
            ),
            (),
        )

    def test_complete_views_work_on_both_axes_and_keep_each_frame_scope_distinct(self):
        for width_axis in (BoundaryAxis.X, BoundaryAxis.Y):
            with self.subTest(width_axis=width_axis):
                top = _rich_measurement(width_axis, BoundaryRole.TOP)
                bottom = _rich_measurement(width_axis, BoundaryRole.BOTTOM)
                domains = _domains(width_axis)
                views = photo_frame_measurement_views(top, bottom, domains)
                self.assertEqual(len(views), 3)
                self.assertEqual(
                    len({pair[0].scope_id for pair in views}),
                    3,
                )
                expected_boundary_axis = (
                    BoundaryAxis.Y
                    if width_axis == BoundaryAxis.X
                    else BoundaryAxis.X
                )
                for top_view, bottom_view in views:
                    self.assertEqual(top_view.query.boundary_axis, expected_boundary_axis)
                    self.assertEqual(bottom_view.query.boundary_axis, expected_boundary_axis)
                    self.assertEqual(top_view.additional_pixel_query_count, 0)
                    self.assertEqual(bottom_view.additional_pixel_query_count, 0)


if __name__ == "__main__":
    unittest.main()
