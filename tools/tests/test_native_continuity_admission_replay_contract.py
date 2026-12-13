"""A completed sparse bridge cannot bypass its original whole admission."""
from types import SimpleNamespace
import unittest

from tools.tests.test_native_trace_continuity_contract import _case, _prepare
from tools.regression.native_continuity_validation import validate_development_native_continuity
from tools.regression.report_validation import _read_common_proof
from x5crop.detection.photo_geometry.native_trace_continuity import (
    prepare_native_continuity, _planning_metadata_reservation, _planning_reservation,
)
from x5crop.detection.photo_geometry.aggregate_edge_work import AggregateEdgeWork
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.template_runtime_model import TemplateMeasurementWorkReceipt, combined_measurement_peak
from x5crop.report.read_models import typed_read_model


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
    return (
        AggregateEdgeWork(
            aggregate_basis=BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
            bind_direct_edge=True, **common,
        ),
        AggregateEdgeWork(
            aggregate_basis=BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
            bind_direct_edge=False, **common,
        ),
    )


def _replay(case, evidence, values, memory, *, divider_visits=0):
    field, base, measurements = case
    coverage = tuple(m.coverage for m in measurements)
    original = sum(c.pixel_query_count+c.value_visit_bound for c in coverage)
    peak = max(c.peak_temporary_bytes for c in coverage)
    aggregate = _empty_aggregate_edge_work()
    divider_work = None
    if divider_visits:
        budget = NativeCompartmentBudget(field.source_id, measurements[0].query.lane_id,
            available_value_visits=values + divider_visits, persistent_input_bytes=peak,
            maximum_temporary_bytes=peak + memory)
        if not budget.reserve(NativeCompartmentStage.STOCK_OPTICAL_PLAN, divider_visits, 4096):
            raise AssertionError("divider work fixture exceeds the original allowance")
        divider_work = budget.work(0)
    work = TemplateMeasurementWorkReceipt(
        measurement_query_count=len(coverage),
        pixel_query_count=sum(item.pixel_query_count for item in coverage) + evidence.work.pixel_query_count,
        completed_query_count=sum(item.complete for item in coverage),
        peak_temporary_bytes=combined_measurement_peak(coverage, None, continuity=evidence.work,
            aggregate_edge_work=aggregate, native_divider_work=divider_work),
        coverage_receipts=coverage, native_continuity_work=evidence.work,
        aggregate_edge_work=aggregate, native_divider_work=divider_work,
    )
    lane = {'base_cross_registration': typed_read_model(base), 'measurement_work': typed_read_model(work)}
    validate_development_native_continuity(lane, {'native_continuity': typed_read_model(evidence)},
        measurements, bounds=SimpleNamespace(max_pixel_queries=original + values + divider_visits,
            max_peak_temporary_bytes=peak+memory),
        exterior=SimpleNamespace(work=SimpleNamespace(pixel_query_count=0, peak_temporary_bytes=0)),
        source_id=field.source_id, source_extent=field.source_extent, read_proof=_read_common_proof)


class NativeContinuityAdmissionReplayContractTest(unittest.TestCase):
    def test_paid_divider_work_is_deducted_before_native_continuity(self):
        case = _case()
        field, base, measurements = case
        metadata, _ = _planning_metadata_reservation(base, measurements)
        memory = 10 * field.source_gray.size + 32 * 1024 * 1024
        evidence = prepare_native_continuity(field, base, measurements,
            maximum_value_visits=metadata - 1, maximum_temporary_bytes=memory)
        self.assertFalse(evidence.planning_metadata_completed)
        _replay(case, evidence, metadata - 1, memory, divider_visits=metadata)

    def test_complete_sparse_inventory_cannot_justify_an_unaffordable_initial_reservation(self):
        case = _case()
        field, base, measurements = case
        evidence = _prepare(case)
        values = 128*field.source_gray.size
        memory = 10*field.source_gray.size+32*1024*1024
        _replay(case, evidence, values, memory)
        optimistic = evidence.work.pixel_query_count+evidence.work.value_visit_bound
        self.assertLess(evidence.batch.completed_value_visit_bound, evidence.batch.required_value_visit_bound)
        with self.assertRaisesRegex(ValueError, 'admission'):
            _replay(case, evidence, optimistic, memory)
        refused = prepare_native_continuity(field, base, measurements,
            maximum_value_visits=optimistic, maximum_temporary_bytes=memory)
        self.assertTrue(refused.work.bound_exceeded)
        self.assertFalse(refused.batch.strips)
        _replay(case, refused, optimistic, memory)

    def test_metadata_planning_and_proof_failures_replay_the_original_remaining_pool(self):
        case = _case()
        field, base, measurements = case
        metadata, metadata_bytes = _planning_metadata_reservation(base, measurements)
        planning, _ = _planning_reservation(base, measurements)
        memory = 10*field.source_gray.size+32*1024*1024
        for values, allowance in ((0,memory), (metadata,memory), (planning+1,memory),
                                  (128*field.source_gray.size,metadata_bytes-1)):
            with self.subTest(values=values, memory=allowance):
                evidence = prepare_native_continuity(field, base, measurements,
                    maximum_value_visits=values, maximum_temporary_bytes=allowance)
                self.assertTrue(evidence.work.bound_exceeded)
                _replay(case, evidence, values, allowance)
