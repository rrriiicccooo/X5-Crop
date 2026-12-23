"""Complete typed replay rejects omitted native-photo obligations.

Synthetic original measurement ledgers run through the real tracker, fitter,
Cross solver and placement LP.  No TIFF, detector, gold or mocked approval is
used; phase metadata wraps a real typed SequenceFit and direct-role facts.
"""

from __future__ import annotations

from dataclasses import fields, replace
from types import SimpleNamespace
import unittest

from tools.regression.photo_frame_output_validation import validate_photo_frame_output_replay
from tools.tests.measurement_fixture_support import _broad_point
from tools.tests.output_fixture_support import _lane
from tools.tests.source_scale_fixture_support import shared_source_geometry
from tools.tests.template_test_support import phase_template, placement_sequence
from tools.tests.test_photo_domain_support_contract import _measurement, _texture_coverage
from tools.tests.test_photo_frame_cross_scope_contract import _rename_bottom_measurement
from tools.tests.test_photo_frame_domain_contract import _fixture as _domain_fixture, _width_authority
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval, WorkspaceExtent
from x5crop.formats import FramePhysicalSpec
from x5crop.detection.photo_geometry.coarse_enclosing_model import CoarseEnclosingSideFact, CoarseSupportSide
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.profile_adapters import cross_profile_from_regions
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_coarse_sides import register_coarse_side_facts
from x5crop.detection.photo_geometry.template_cross import fit_template_cross
from x5crop.detection.photo_geometry.template_cross_model import TemplateCrossInput
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossFailureKind, build_photo_frame_cross_collection,
)
from x5crop.detection.photo_geometry.template_photo_frame_measurement import PHOTO_FRAME_SCOPE_ID_PREFIX
from x5crop.detection.photo_geometry.template_photo_frame_output import build_photo_frame_common_output
from x5crop.detection.photo_geometry.template_placement import compose_format_placement
from x5crop.detection.photo_geometry.template_registration import register_cross_evidence
from x5crop.detection.photo_geometry.template_runtime_model import (
    TemplateMeasurementWorkReceipt, combined_measurement_peak, template_pre_frame_live_temporary_bytes,
)
from x5crop.detection.photo_geometry.transition_tracking import track_side_transition_regions
from x5crop.run_local_identity import run_local_id, source_identity_scope


EXTENT = WorkspaceExtent(500, 300)
COORDINATES = (20.0, 120.0, 160.0, 260.0, 300.0, 400.0)
TRACES = tuple(range(30, 111, 10)) + tuple(range(170, 251, 10)) + tuple(range(310, 391, 10))


def _changed(value, **updates):
    """Represent a malformed typed payload without invoking its local checks.

    Most report readers reject these earlier.  Replay must independently
    reject them as well, rather than rely on a constructor's safety check.
    """
    result = object.__new__(type(value))
    for field in fields(value):
        object.__setattr__(result, field.name, updates.get(field.name, getattr(value, field.name)))
    return result


def _rename_top(parent):
    query_id = "photo:replay:top:query"
    return replace(parent, query=replace(parent.query, query_id=query_id),
        coverage=replace(parent.coverage, query_id=query_id),
        transitions=tuple(replace(point, query_id=query_id,
            native_background_texture=replace(point.native_background_texture,
                query=replace(point.native_background_texture.query, query_id=query_id)))
            for point in parent.transitions))


def _alternative_top(parent, delta, offsets=None, bridge=False, *, bridge_native_background=False):
    """Retain whole-region support with an independently neutral bridge.

    Explicit native background on the bridge instead exercises the denser
    complete-association counterexample below; no exhausted search is hidden.
    """
    transitions = []
    for point in parent.transitions:
        if bridge and point.trace_coordinate_px % 140 in (bridge if isinstance(bridge, tuple) else (60, 70, 80)):
            coordinate = point.canonical_coordinate_px + 2.0
            transitions.append(replace(point, canonical_coordinate_px=coordinate,
                localization_interval_px=FiniteInterval(coordinate - 0.5, coordinate + 0.5),
                physical_position_interval_px=FiniteInterval(coordinate - 1.0, coordinate + 1.0),
                texture_sample_coordinate_px=int(coordinate),
                native_background_texture=replace(point.native_background_texture,
                    query=replace(point.native_background_texture.query, boundary_coordinate_px=int(coordinate)),
                    # The AP/enclosing replay fixture isolates whole-region
                    # support. Its bridge is not an independently uniform
                    # outward native background measurement.
                    left_texture_mean=(point.native_background_texture.left_texture_mean
                                       if bridge_native_background else 4.0),
                    right_texture_mean=(point.native_background_texture.right_texture_mean
                                        if bridge_native_background else 4.0))))
            continue
        if offsets is not None and point.trace_coordinate_px % 140 not in offsets:
            transitions.append(point)
            continue
        coordinate = point.canonical_coordinate_px + delta
        transitions.extend((point, replace(point,
            transition_id=ObservationId(f"photo:replay:alternative:{point.trace_coordinate_px}:{delta}"),
            canonical_coordinate_px=coordinate,
            localization_interval_px=FiniteInterval(coordinate - 0.5, coordinate + 0.5),
            physical_position_interval_px=FiniteInterval(coordinate - 1.0, coordinate + 1.0),
            texture_sample_coordinate_px=int(coordinate),
            native_background_texture=replace(point.native_background_texture,
                query=replace(point.native_background_texture.query, boundary_coordinate_px=int(coordinate))))))
    return replace(parent, transitions=tuple(transitions), coverage=_texture_coverage(parent.coverage, transitions))


def _fixture(*, partial=False, alternate_top=None, alternate_offsets=None, bridge=False, coarse=False,
        pair_limit=4096, maximum_bytes=2_000_000_000, bridge_native_background=False):
    with source_identity_scope():
        template = phase_template(3)
        template = replace(template, pitch_px=FiniteInterval.exact(140.0),
            frame_height_px=(FiniteInterval.exact(60.0) if alternate_top is None else FiniteInterval(55.0, 65.0)),
            nominal_gap_px=40.0,
            phase_lattice_authority=replace(template.phase_lattice_authority, period_px=140.0))
        raw_sequence, direct, edges = _domain_fixture(count=3, coordinates=COORDINATES,
            weak=(0,) if partial else ())
        base = placement_sequence(template)
        sequence = replace(base,
            phase_lattice_fit=replace(base.phase_lattice_fit,
                cycle_phase_interval_px=FiniteInterval.exact(20.0), canonical_cycle_phase_px=20.0,
                absolute_phase_interval_px=FiniteInterval.exact(20.0), canonical_absolute_phase_px=20.0),
            pitch_fit=replace(base.pitch_fit, observation_ids=tuple(edge.observation_id for edge in edges)),
            model_role_positions_px=COORDINATES,
            model_role_intervals_px=tuple(binding.fit_position_interval_px for binding in raw_sequence.role_bindings),
            model_full_role_intervals_px=tuple(binding.full_position_interval_px for binding in raw_sequence.role_bindings),
            role_bindings=raw_sequence.role_bindings)
        if partial:
            direct = replace(direct, facts=(replace(direct.facts[0], trace_coordinates_px=(40, 50)), *direct.facts[1:]))
        source = shared_source_geometry(FramePhysicalSpec(10.0, 6.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0), height_scale_px_per_mm=PositiveInterval.exact(10.0))
        width = None
        if partial:
            width = replace(_width_authority(sequence, support_indices=(2, 3, 4, 5)),
                supporting_frame_ordinals=(2, 3), width_px=FiniteInterval(99.6, 100.4), canonical_width_px=100.0)
            source = SourceScanGeometry.from_axis_states(source.frame_spec,
                source.width_state.intersect_observed_extent(width.width_px, observation_ids=width.observation_ids),
                source.height_state,
                scale_authority=source.scale_authority)
        _, top = _measurement(TRACES, source_extent=EXTENT, boundary=20, role=BoundaryRole.TOP)
        _, bottom = _measurement(TRACES, source_extent=EXTENT, boundary=80, role=BoundaryRole.BOTTOM)
        top, bottom = _rename_top(top), _rename_bottom_measurement(bottom)
        if alternate_top is not None:
            top = _alternative_top(top, alternate_top, alternate_offsets, bridge,
                                   bridge_native_background=bridge_native_background)
        reference = 70.0
        regions = tuple(track_side_transition_regions((measurement,), reference_trace_px=reference,
            boundary_axis_scale_px_per_mm=measurement.query.boundary_axis_scale_px_per_mm,
            minimum_independent_support_regions=1) for measurement in (top, bottom))
        raw = {str(point.transition_id): point for measurement in (top, bottom) for point in measurement.transitions}
        profile = cross_profile_from_regions(*regions, coordinate_count=EXTENT.height, transition_by_id=raw)
        registration = register_cross_evidence(profile=profile, top_measurement=top, bottom_measurement=bottom,
            width_axis=BoundaryAxis.X, height_axis=BoundaryAxis.Y,
            height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
            lane_reference_trace_px=reference, maximum_runs_per_role=256)
        coarse_top, coarse_bottom, coarse_work = (), (), None
        if coarse:
            coarse_traces = tuple(range(30, 391, 10))
            query = replace(top.query, query_id="photo:replay:coarse:query", purpose=QueryPurpose.COARSE_STRIP_SHORT,
                trace_positions_px=coarse_traces,
                search_intervals_px=(FiniteInterval(0.0, 199.0),) * len(coarse_traces),
                transition_ownership_intervals_px=(FiniteInterval(0.0, 199.0),) * len(coarse_traces))
            fact = CoarseEnclosingSideFact(query, CoarseSupportSide.MINIMUM,
                tuple(_broad_point(coarse_traces, index, 5.0, query_id=query.query_id).transition
                      for index in range(len(coarse_traces))), reference)
            coarse_top, coarse_bottom, coarse_work = register_coarse_side_facts((fact,), remaining_bound=4096)
            if len(coarse_top) != 1:
                raise AssertionError("synthetic original coarse obligation was not registered")
        cross_input = TemplateCrossInput(template=template,
            fixed_height_px=(FiniteInterval.exact(60.0) if alternate_top is None else FiniteInterval(55.0, 65.0)),
            canonical_fixed_height_px=60.0,
            lane_reference_trace_px=reference,
            top_bindings=(*registration.top_bindings, *coarse_top),
            bottom_bindings=(*registration.bottom_bindings, *coarse_bottom),
            registered_trace_coordinates_px=TRACES,
            longitudinal_support_domain_groups_px=((FiniteInterval(21.0, 119.0),
                FiniteInterval(161.0, 259.0), FiniteInterval(301.0, 399.0)),),
            boundary_axis=BoundaryAxis.Y, registered_top_run_count=registration.registered_top_run_count,
            registered_bottom_run_count=registration.registered_bottom_run_count,
            fitted_observation_count=len(registration.top_bindings) + len(registration.bottom_bindings)
                + len(coarse_top) + len(coarse_bottom),
            coarse_side_registration=coarse_work, maximum_registered_runs_per_role=256,
            maximum_fitted_observations=4096, maximum_compatible_pairs=pair_limit, maximum_evaluated_fits=pair_limit)
        cross = fit_template_cross(cross_input)
        phase = SimpleNamespace(status=PhaseFitStatus.RESOLVED, best=sequence, template=template,
            direct_role_binding_authority=direct, global_lattice_authority=None,
            receipt=SimpleNamespace(peak_temporary_bytes=0))
        lane = _lane(long_axis_px=EXTENT.width, short_axis_px=EXTENT.height)
        prepared = SimpleNamespace(phase_competition=phase,
            phase_input=SimpleNamespace(source_domain=SimpleNamespace(source_extent=EXTENT)),
            cross_input=cross_input, cross_competition=cross, cross_registration_work=registration.work_receipt,
            measurement_work=TemplateMeasurementWorkReceipt(2,
                top.coverage.pixel_query_count + bottom.coverage.pixel_query_count, 2,
                combined_measurement_peak((top.coverage, bottom.coverage), None), (top.coverage, bottom.coverage)),
            measurement_plan=SimpleNamespace(
                pixel_bounds=SimpleNamespace(
                    max_pixel_queries=128 * lane.domain.work_box.width
                    * lane.domain.work_box.height,
                    max_peak_temporary_bytes=maximum_bytes,
                ),
            ),
            measurement_sets=(top, bottom), sequence_edges=edges, source_frame_width_authority=width,
            top_cross_bindings=cross_input.top_bindings, bottom_cross_bindings=cross_input.bottom_bindings,
            raw_cross_observations=registration.observations,
            cross_boundary_family_resolutions=registration.family_resolutions,
            base_cross_registration=registration, photo_frame_registration_stage=None,
            scoped_texture_source_id="source:photo-frame-replay",
            output_slot_count=3, width_axis=BoundaryAxis.X,
            width_authority_px=FiniteInterval(0.0, 500.0), height_authority_px=FiniteInterval(0.0, 300.0), lane=lane)
        outer = (None if cross.best is None else compose_format_placement(lane_id=lane.domain.lane_id,
            frame_spec=source.frame_spec, source_scan_geometry=source, sequence_fit=sequence,
            global_lattice_authority=None, cross_fit=cross.best, width_axis=BoundaryAxis.X, height_axis=BoundaryAxis.Y,
            width_authority_px=prepared.width_authority_px, height_authority_px=prepared.height_authority_px))
    return SimpleNamespace(prepared=prepared, source=source, outer=outer)


def _produce(case, *, source_count=3, warm=0):
    prepared = case.prepared
    original_ids = (case.source.geometry_id,
        *((case.outer.placement_id,) if case.outer is not None else ()),
        *(group.fit.longitudinal_projection_authority.authority_id
          for group in (*prepared.cross_competition.fit_groups, *prepared.cross_competition.conditional_fit_groups)),
        *(fit.longitudinal_projection_authority.authority_id
          for fit in prepared.cross_competition.enclosing_support_fits))
    with source_identity_scope(reserved_ids=original_ids):
        for prefix in (PHOTO_FRAME_SCOPE_ID_PREFIX, "cross-longitudinal-projection", "source-scan-geometry",
                "photo-frame-member-placement", "photo-frame-common-output", "joint-placement-projection",
                "template-output-footprint", "common-h-footprint"):
            for ordinal in range(warm):
                run_local_id(prefix, "unrelated-original-work", ordinal)
        work = prepared.cross_registration_work
        maximum_coherent_role_value_visits = max(
            0,
            prepared.measurement_plan.pixel_bounds.max_pixel_queries
            - prepared.measurement_work.pixel_query_count
            - prepared.measurement_work.peak_source_value_visit_bound,
        )
        batch = build_photo_frame_cross_collection(phase=prepared.phase_competition,
            source_width_authority=prepared.source_frame_width_authority, sequence_edges=prepared.sequence_edges,
            measurement_sets=prepared.measurement_sets, source_extent=EXTENT, width_axis=prepared.width_axis,
            original_cross_input=prepared.cross_input, original_cross=prepared.cross_competition,
            original_registration_work=work,
            coarse_bindings=tuple(binding for binding in (*prepared.top_cross_bindings, *prepared.bottom_cross_bindings)
                                  if binding.coarse_side_fact is not None),
            maximum_temporary_bytes=prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes,
            maximum_coherent_role_value_visits=maximum_coherent_role_value_visits,
            prior_peak_temporary_bytes=template_pre_frame_live_temporary_bytes(prepared))
        attempt = None if not batch.complete else build_photo_frame_common_output(batch,
            phase=prepared.phase_competition, source_geometry=case.source, lane=prepared.lane, layout="horizontal",
            width_authority_px=prepared.width_authority_px, height_authority_px=prepared.height_authority_px,
            outer_placement=case.outer, source_output_count=source_count)
    return batch, attempt


def _validate(case, batch, attempt, *, source_count=3, source=None, outer=None):
    validate_photo_frame_output_replay(case.prepared, batch, attempt,
        source_geometry=case.source if source is None else source, source_output_count=source_count,
        layout="horizontal", outer_placement=case.outer if outer is None else outer)


def _with_output(attempt, output):
    return _changed(attempt, common_output=_changed(attempt.common_output,
        output_footprints=(output, *attempt.common_output.output_footprints[1:])))


class PhotoFrameOutputReplayContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = _fixture()
        cls.batch, cls.attempt = _produce(cls.case)
        if not cls.batch.complete or cls.attempt.common_output is None or cls.attempt.failure is not None:
            raise AssertionError((cls.batch.failure_kind, None if cls.attempt is None else cls.attempt.failure))

    def test_dense_independent_peak_competition_retains_failed_work_without_a_frame_prefix(self):
        for arguments in (
            dict(alternate_top=2.0),
            dict(alternate_top=4.0,bridge=(60,70),bridge_native_background=True),
        ):
            with self.subTest(arguments=arguments):
                batch,attempt=_produce(_fixture(**arguments))
                self.assertEqual(batch.failure_kind,PhotoFrameCrossFailureKind.PEAK_ASSOCIATION_INCOMPLETE)
                self.assertIsNone(attempt)
                self.assertEqual(batch.registrations,())
                self.assertEqual(len(batch.unregistered_peak_associations),batch.budget.frame_count)
                self.assertGreater(batch.work.native_peak_association_retained_byte_bound,0)
                failed=tuple(item for pair in batch.peak_associations for item in pair if not item.complete)
                self.assertTrue(failed)
                self.assertTrue(all(not item.result.paths and item.result.failure_reason for item in failed))
                with self.assertRaises(ValueError):
                    replace(batch,failure_kind=None)

    def test_complete_typed_measurements_reproduce_all_frames_and_fixed_windows(self):
        _validate(self.case, self.batch, self.attempt)
        common = self.attempt.common_output
        self.assertEqual(len(common.output_footprints), 3)
        self.assertEqual(common.work.frame_member_counts, tuple(map(len, common.frame_member_indices)))
        self.assertTrue(self.attempt.height_measurement_started)
        self.assertIsNotNone(common.native_photo_height_calibration)
        self.assertEqual(self.attempt.authority.state, EvidenceState.SUPPORTED)
        for output in common.output_footprints:
            xs, ys = zip(*output.requested_source_footprint)
            self.assertAlmostEqual(max(xs) - min(xs), 106.0)
            required = [p[1] for p in output.mandatory_source_footprint]
            self.assertAlmostEqual(max(ys) - min(ys), max(63.6, max(required) - min(required)))
            self.assertLessEqual(max(ys) - min(ys), 66.)
            self.assertTrue(all(budget.assessment.state == EvidenceState.SUPPORTED for budget in output.member_budgets))

    def test_registered_physical_keys_restore_unrelated_run_local_ordinals(self):
        batch, attempt = _produce(self.case, warm=37)
        self.assertNotEqual(batch.frame_scopes[0].scope_id, self.batch.frame_scopes[0].scope_id)
        self.assertNotEqual(attempt.common_output.placement_id, self.attempt.common_output.placement_id)
        _validate(self.case, batch, attempt)
        first, second, *rest = attempt.common_output.placements
        aliased = _changed(second, placement_id=first.placement_id)
        with self.assertRaisesRegex(ValueError, "identity"):
            _validate(self.case, batch, _changed(attempt,
                common_output=_changed(attempt.common_output, placements=(first, aliased, *rest))))

    def test_removed_frame_raw_or_native_boundary_cannot_hide_in_saved_roots(self):
        with self.assertRaises(ValueError):
            _validate(self.case, _changed(self.batch, frame_scopes=self.batch.frame_scopes[:-1]), self.attempt)
        first = self.batch.registrations[0]
        borrowed = _changed(first, original_transition_ids=tuple(sorted(
            (*first.original_transition_ids, self.batch.registrations[1].original_transition_ids[0]), key=str)))
        with self.assertRaises(ValueError):
            _validate(self.case, _changed(self.batch, registrations=(borrowed, *self.batch.registrations[1:])), self.attempt)
        scope = self.batch.frame_scopes[0]
        foreign = _changed(scope, domain=_changed(scope.domain, start=self.batch.frame_scopes[1].domain.start))
        with self.assertRaises(ValueError):
            _validate(self.case, _changed(self.batch, frame_scopes=(foreign, *self.batch.frame_scopes[1:])), self.attempt)

    def test_lane_budget_and_complete_work_are_recomputed(self):
        for batch in (
            _changed(self.batch, budget=replace(self.batch.budget,
                maximum_evaluated_fits=self.batch.budget.maximum_evaluated_fits + 1)),
            _changed(self.batch, work=replace(self.batch.work,
                planning_visit_bound=self.batch.work.planning_visit_bound - 1)),
        ):
            with self.subTest(batch=batch.work.planning_visit_bound), self.assertRaises(ValueError):
                _validate(self.case, batch, self.attempt)
        with self.assertRaises(ValueError):
            _validate(self.case, self.batch, _changed(self.attempt, composition_attempt_count=0))

    def test_source_count_prevents_native_height_resize_of_a_partial_lane(self):
        with self.assertRaises(ValueError):
            _validate(self.case, self.batch, self.attempt, source_count=6)
        batch, attempt = _produce(self.case, source_count=6)
        self.assertFalse(attempt.height_measurement_started)
        self.assertIsNone(attempt.common_output.native_photo_height_calibration)
        self.assertEqual(attempt.common_output.source_scan_geometry, self.case.source)
        _validate(self.case, batch, attempt, source_count=6)
        with self.assertRaises(ValueError):
            _validate(self.case, batch, attempt, source_count=3)

    def test_consumed_native_height_domain_or_representative_cannot_be_replaced(self):
        common = self.attempt.common_output
        height_geometry = common.native_photo_height_calibration.source_geometry
        changed_height = SourceScanGeometry.from_axis_states(height_geometry.frame_spec, height_geometry.width_state,
            height_geometry.height_state.intersect_observed_extent(FiniteInterval(59.0, 60.0),
                observation_ids=height_geometry.height_state.observation_ids),
            scale_authority=height_geometry.scale_authority)
        changed_height = replace(changed_height, geometry_id="source-scan-geometry:999")
        self.assertNotEqual(changed_height.fixed_output_size.frame_height_px, height_geometry.fixed_output_size.frame_height_px)
        for attempt in (
            _changed(self.attempt, height_measurement_started=False),
            _changed(self.attempt, common_output=_changed(common, native_photo_height_calibration=None)),
            _changed(self.attempt, common_output=_changed(common,
                native_photo_height_calibration=_changed(common.native_photo_height_calibration,
                    height_hull_px=FiniteInterval.exact(60.0)))),
            _changed(self.attempt, common_output=_changed(common,
                native_photo_height_calibration=_changed(common.native_photo_height_calibration,
                    source_geometry=changed_height))),
        ):
            with self.subTest(attempt=attempt.height_measurement_started), self.assertRaises(ValueError):
                _validate(self.case, self.batch, attempt)
        observed = SourceScanGeometry.from_axis_states(self.case.source.frame_spec, self.case.source.width_state,
            self.case.source.height_state.intersect_observed_extent(FiniteInterval(59.0, 61.0),
                observation_ids=(ObservationId("photo:replay:preexisting-height"),)),
            scale_authority=self.case.source.scale_authority)
        with self.assertRaises(ValueError):
            _validate(self.case, self.batch, self.attempt, source=observed)

    def test_common_window_and_each_member_budget_are_recomputed_exactly(self):
        output = self.attempt.common_output.output_footprints[0]
        shifted = tuple((x + 0.001, y) for x, y in output.requested_source_footprint)
        with self.assertRaises(ValueError):
            _validate(self.case, self.batch, _with_output(self.attempt,
                _changed(output, requested_source_footprint=shifted)))
        budget = output.member_budgets[0]
        edges = budget.assessment.edge_assessments
        altered = replace(edges[0], required_extent_px=edges[0].required_extent_px - 0.001)
        tampered = replace(budget, assessment=replace(budget.assessment, edge_assessments=(altered, *edges[1:])))
        with self.assertRaises(ValueError):
            _validate(self.case, self.batch, _with_output(self.attempt,
                replace(output, member_budgets=(tampered, *output.member_budgets[1:]))))

    def test_partial_role_authority_and_started_evaluations_cannot_be_omitted(self):
        case = _fixture(partial=True)
        batch, attempt = _produce(case)
        self.assertGreater(attempt.partial_role_evaluation_count, 0)
        self.assertIsNotNone(attempt.authority.direct_role_aperture_domain_authorities[0])
        _validate(case, batch, attempt)
        authority = replace(attempt.authority, direct_role_aperture_domain_authorities=(None,
            *attempt.authority.direct_role_aperture_domain_authorities[1:]))
        with self.assertRaises(ValueError):
            _validate(case, batch, replace(attempt, authority=authority))
        work = replace(attempt.common_output.work, partial_role_evaluation_count=0)
        with self.assertRaises(ValueError):
            _validate(case, batch, _changed(attempt, partial_role_evaluation_count=0,
                common_output=_changed(attempt.common_output, work=work)))

    def test_failed_batch_and_output_attempt_retain_all_started_work(self):
        case = _fixture(pair_limit=2)
        batch, attempt = _produce(case)
        self.assertFalse(batch.complete)
        self.assertIsNone(attempt)
        _validate(case, batch, None)
        with self.assertRaises(ValueError):
            _validate(case, _changed(batch, assessments=()), None)
        with self.assertRaises(ValueError):
            _validate(case, batch, self.attempt)
        with self.assertRaises(ValueError):
            _validate(self.case, self.batch, None)
        case = _fixture(maximum_bytes=self.attempt.plan.peak_temporary_byte_bound - 1)
        batch, attempt = _produce(case)
        self.assertTrue(batch.complete)
        self.assertFalse(attempt.plan.admitted)
        self.assertFalse(attempt.height_measurement_started)
        self.assertIsNone(attempt.common_output)
        _validate(case, batch, attempt)
        with self.assertRaises(ValueError):
            _validate(case, batch, _changed(attempt, composition_attempt_count=1))

    def test_original_coarse_obligations_and_complete_conditional_groups_are_replayed(self):
        case = _fixture(coarse=True)
        batch, attempt = _produce(case)
        _validate(case, batch, attempt)
        assessment = batch.assessments[0]
        self.assertTrue(any(binding.coarse_side_fact is not None for binding in assessment.cross_input.top_bindings))
        missing = replace(assessment.cross_input,
            top_bindings=tuple(binding for binding in assessment.cross_input.top_bindings if binding.coarse_side_fact is None),
            fitted_observation_count=None)
        with self.assertRaises(ValueError):
            _validate(case, _changed(batch, assessments=(_changed(assessment, cross_input=missing), *batch.assessments[1:])), attempt)
        # Two measured anchors plus an ambiguous middle fragment generate
        # actual additional conditional fits through the existing family owner.
        conditional_case = _fixture(alternate_top=4.0, bridge=(60, 70))
        conditional_batch, conditional_attempt = _produce(conditional_case)
        self.assertTrue(conditional_batch.complete)
        self.assertIsNone(conditional_attempt.failure)
        _validate(conditional_case, conditional_batch, conditional_attempt)
        assessment = conditional_batch.assessments[0]
        self.assertTrue(assessment.competition.conditional_fit_groups)
        competition = _changed(assessment.competition, conditional_fit_groups=())
        with self.assertRaises(ValueError):
            _validate(conditional_case, _changed(conditional_batch, assessments=(_changed(assessment,
                competition=competition), *conditional_batch.assessments[1:])), conditional_attempt)
        conditional_fit = assessment.competition.conditional_fit_groups[0].fit
        self.assertIn(conditional_fit, assessment.member_fits)
        with self.assertRaises(ValueError):
            _validate(conditional_case, _changed(conditional_batch, assessments=(_changed(assessment,
                member_fits=tuple(fit for fit in assessment.member_fits if fit != conditional_fit)),
                *conditional_batch.assessments[1:])), conditional_attempt)


if __name__ == "__main__":
    unittest.main()
