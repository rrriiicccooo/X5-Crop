"""Real synthetic pixels exercise source proof only, without Cross or Gate approval."""
from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

import numpy as np

from tools.tests.test_native_trace_continuity_contract import _case
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.boundary_fitting import fit_format_bound_boundary_observation
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementField
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.native_support_connections import (
    NativeSupportConnectionAssessment, NativeSupportConnectionBudget, NativeSupportConnectionFailure,
    _interior_support_requests, _run_complete_support_connections, remaining_exterior_value_visits,
    replay_native_support_connection_evidence,
)
from x5crop.detection.photo_geometry.native_trace_bridge_measurement import measure_native_trace_bridges
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.registered_measurement import measure_registered_queries
from x5crop.detection.photo_geometry.template_photo_frame_collection import PhotoFrameInterpretationScope
from x5crop.run_local_identity import source_identity_scope


def case(*, broken=False, cut_group=False, extended_source=False, broken_interior=False):
    field, original, measurements = _case()
    if broken or cut_group or extended_source or broken_interior:
        gray = field.source_gray.copy()
        if broken:
            gray[:, 750:765] = 20  # Between unchanged original sampled rows.
        if cut_group:
            # A weak interior ramp joins the OR support to the corridor edge
            # on one dense row. The original connected negative peak survives.
            gray[58:73, 750] = np.rint(np.linspace(83, 210, 15))
        if broken_interior:
            gray[:, 660:665] = 20
        if extended_source:
            gray = np.pad(gray, ((0, 0), (0, 2400)), constant_values=20)
        field = PhotoBoundaryMeasurementField(gray, 'horizontal',
            source_rgb=np.repeat(gray[:, :, None].astype(np.uint16)*257, 3, axis=2))
        measurements = measure_registered_queries(field, tuple(m.query for m in measurements))
    bottom = measurements[-1]
    raw = tuple(p for p in bottom.transitions if p.trace_coordinate_px <= 720 and p.polarity == -1)
    parent = fit_format_bound_boundary_observation(bottom,
        transition_ids=tuple(p.transition_id for p in raw), role=BoundaryRole.BOTTOM,
        source_axis_long=BoundaryAxis.X, boundary_axis_scale_px_per_mm=bottom.query.boundary_axis_scale_px_per_mm)
    if parent is None or not parent.source_spanning_continuous:
        raise AssertionError('synthetic original parent needs independent source-spanning support')
    binding = replace(original.bottom_bindings[0], observation_id=parent.observation_id,
        trace_coordinates_px=parent.trace_coordinates_px, trace_position_intervals_px=parent.trace_position_intervals_px,
        physical_line_region=parent.physical_line_region, source_spanning_continuous=True, measurement_scope_id='scope')
    support_pair = NS(top_trace_coordinates_px=(), bottom_trace_coordinates_px=parent.trace_coordinates_px)
    fit = NS(direct_bindings=(binding,), boundary_use=OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR,
             enclosing_support_pair=support_pair)
    # The wrapper supplies only a frozen source-parent request universe. It
    # cannot create a production Cross collection, placement or output permit.
    scope = NS(scope_id='scope', original_top_query=measurements[1].query,
        original_bottom_query=bottom.query, registered_trace_coordinates_px=bottom.query.trace_positions_px,
        domain=NS(source_extent=field.source_extent,
                  common_interior_px=FiniteInterval(0.0, float(field.source_extent.width - 1))))
    registration = NS(scope=scope, registered=NS(observations=(parent,)))
    pixels = field.source_extent.width * field.source_extent.height
    collection = NS(complete=True, interpretation_scope=PhotoFrameInterpretationScope.RESOLVED_PHASE,
        registrations=(registration,), frame_scopes=(scope,),
        assessments=(NS(member_fits=(fit,), enclosing_member_indices=(0,)),),
        budget=NS(maximum_temporary_bytes=10*pixels+32*1024*1024), live_retained_byte_bound=0)
    budget = NativeSupportConnectionBudget(128*pixels, collection.budget.maximum_temporary_bytes, 0)
    return field, measurements, collection, budget, fit


def produce(c, *, budget=None, measure=None):
    field, measurements, collection, original_budget, _fit = c
    return _run_complete_support_connections(collection, measurements, field.source_id, field.source_extent,
        original_budget if budget is None else budget,
        measure or (lambda plans, visits, memory: measure_native_trace_bridges(field, plans,
            maximum_pixel_queries=visits, maximum_temporary_bytes=memory)))


class NativeSupportConnectionsContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with source_identity_scope():
            cls.case = case()
            cls.evidence = produce(cls.case)

    def test_original_pixels_prove_coordinates_without_changing_parent_roles(self):
        e, fit = self.evidence, self.case[-1]
        self.assertFalse(e.work.bound_exceeded)
        self.assertIsNone(e.assessments[0].failure_kind)
        constraint = e.assessments[0].constraint
        self.assertIsNotNone(constraint)
        self.assertEqual(e.requests[0].trace_intervals_px, ((720, 801),))
        self.assertEqual(constraint.original_observation.trace_coordinates_px, tuple(range(0, 721, 80)))
        self.assertEqual(e.constraints_for_fit(fit), (constraint,))
        self.assertIs(e.constraints_for_fit(NS(**vars(fit)))[0], constraint)
        self.assertEqual(e.constraints_for_fit(NS(direct_bindings=fit.direct_bindings,
            boundary_use=OutputBoundaryUse.APERTURE_PAIR)), ())
        self.assertIsNone(fit.direct_bindings[0].native_continuity_constraint)
        replay_native_support_connection_evidence(e, self.case[2])

    def test_break_between_original_samples_does_not_prove_a_connection(self):
        with source_identity_scope():
            broken = case(broken=True)
            e = produce(broken)
        self.assertFalse(e.work.bound_exceeded)
        self.assertEqual(e.assessments[0].failure_kind, NativeSupportConnectionFailure.DENSE_SIGNAL_UNAVAILABLE)
        self.assertIsNone(e.assessments[0].constraint)
        self.assertGreater(e.work.pixel_query_count, 0)
        self.assertEqual(e.requests[0].original_observation.trace_position_intervals_px,
                         self.evidence.requests[0].original_observation.trace_position_intervals_px)
        replay_native_support_connection_evidence(e, broken[2])

    def test_cropped_group_can_reuse_the_original_peak_after_its_flanks_close(self):
        with source_identity_scope():
            clipped = case(cut_group=True)
            e = produce(clipped)
        constraint = e.assessments[0].constraint
        self.assertIsNotNone(constraint)
        self.assertEqual(e.flank_batch.plans[0].trace_intervals_px, ((750, 751),))
        measured = tuple(b for b in (e.batch, e.flank_batch, e.interior_batch) if b is not None)
        self.assertEqual(e.work.pixel_query_count, sum(b.pixel_query_count for b in measured))
        self.assertEqual(constraint.dense_peak_source_coordinates_px, (80,)*81)
        self.assertEqual(constraint.original_observation.trace_position_intervals_px,
                         self.evidence.assessments[0].constraint.original_observation.trace_position_intervals_px)
        replay_native_support_connection_evidence(e, clipped[2])
        with self.assertRaises(ValueError):
            replace(e, flank_batch=None)

    def test_interior_proof_requires_both_unchanged_anchors_and_all_intermediate_rows(self):
        for broken in (False, True):
            with self.subTest(broken=broken), source_identity_scope():
                given = case(extended_source=True, broken_interior=broken)
                e = produce(given)
                original = e.assessments[0].constraint
                interior, = e.interior_assessments
                proof = interior.constraint
                expected = ((0, 81),) if broken else ((0, 81), (640, 721))
                self.assertEqual(proof.interior_intervals_px, expected)
                self.assertEqual(proof.original_observation, original.original_observation)
                self.assertTrue(proof.exterior_included)
                replay_native_support_connection_evidence(e, given[2])
                with self.assertRaises(ValueError):
                    replay_native_support_connection_evidence(replace(e, interior_assessments=()), given[2])

    def test_middle_leg_requires_the_complete_existing_paired_measurement(self):
        parent = self.evidence.requests
        complete = _interior_support_requests(parent, ((160, 241),))
        incomplete = _interior_support_requests(parent, ((160, 200), (201, 241)))
        self.assertEqual(tuple(r.trace_intervals_px[0] for r in complete), ((0, 81), (160, 241), (640, 721)))
        self.assertEqual(tuple(r.trace_intervals_px[0] for r in incomplete), ((0, 81), (640, 721)))

    def test_no_pixels_are_read_when_source_planning_cannot_fit(self):
        def forbidden(*args):
            raise AssertionError('unadmitted measurement executed')
        e = produce(self.case, budget=replace(self.case[3], maximum_value_visits=0), measure=forbidden)
        self.assertTrue(e.work.bound_exceeded)
        self.assertFalse(e.planning_completed)
        self.assertIsNone(e.batch)
        self.assertEqual(e.work.pixel_query_count, 0)
        replay_native_support_connection_evidence(e, self.case[2])

    def test_replay_rejects_omitted_outcome_and_released_work(self):
        e = self.evidence
        failed = NativeSupportConnectionAssessment(e.requests[0].observation_id,
            NativeSupportConnectionFailure.PHYSICAL_DOMAIN_UNAVAILABLE, (), None)
        for changed in (replace(e, assessments=(failed,)),
                replace(e, work=replace(e.work, consumer_reservation_value_visit_bound=
                    e.work.consumer_reservation_value_visit_bound-1))):
            with self.assertRaises(ValueError):
                replay_native_support_connection_evidence(changed, self.case[2])

    def test_exterior_budget_charges_pixels_and_settles_only_materialized_states(self):
        evidence = self.evidence
        work = evidence.work
        collection = self.case[2]
        self.assertEqual(work.source_visit_bound - work.allocated_value_visit_bound, work.pixel_query_count)
        remaining = evidence.budget.maximum_value_visits - work.source_visit_bound
        count = 3
        projection = NS(projected_frame_ordinals=(1,), frame_states=((None,) * count,))
        used = remaining_exterior_value_visits(remaining, evidence, collection, (projection,), ((0,),))
        unscoped = remaining_exterior_value_visits(remaining, evidence, collection,
            (NS(projected_frame_ordinals=(), frame_states=projection.frame_states),), ((0,),))
        per_state = 0
        for copies, outcomes in ((1, evidence.assessments), (2, evidence.interior_assessments)):
            for outcome in outcomes:
                connection = outcome.constraint
                if connection is not None:
                    per_state += copies * (256 * (len(connection.protection_trace_intervals_px) + 16)
                                           + 128 * len(connection.physical_line_region.vertices))
        self.assertLess(unscoped, remaining)
        self.assertEqual(used - unscoped, (1024 - count) * per_state)
        self.assertEqual(remaining_exterior_value_visits(1, evidence, collection, (projection,), ((0,),)), 1)


if __name__ == '__main__':
    unittest.main()
