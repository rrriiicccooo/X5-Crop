from dataclasses import replace
import unittest

from x5crop.detection.photo_geometry.aggregate_edge_work import (
    AggregateEdgeWork, AggregateEdgeWorkFailure, validate_aggregate_edge_work_stages,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis


def complete_work():
    return AggregateEdgeWork(
        aggregate_basis=Basis.CROSS_HEIGHT_AGGREGATE, bind_direct_edge=True,
        existing_edge_count=1, aggregate_edge_count=1, registered_trace_count=9,
        maximum_value_visits=100_000, maximum_temporary_bytes=100_000,
        persistent_input_bytes=10_000, planning_value_visit_bound=100,
        metadata_value_visit_bound=300, numerical_value_visit_bound=900,
        metadata_work_preflight_bound=300, numerical_work_preflight_bound=900,
        metadata_complete=True, numerical_complete=True, physical_pair_count=1,
        polygon_clip_count=10, polygon_vertex_evaluation_count=120,
        retained_byte_bound=4096, peak_temporary_bytes=16384,
        input_fingerprint='a'*64, failure_kind=None)


class AggregateEdgeWorkContractTest(unittest.TestCase):
    def test_complete_work_cannot_erase_paid_plan_metadata_or_input(self):
        work=complete_work()
        self.assertTrue(work.qualification_complete)
        self.assertEqual(work.value_visit_bound,1300)
        for changes in ({'planning_value_visit_bound':0},
                        {'metadata_value_visit_bound':0},
                        {'numerical_value_visit_bound':0},
                        {'input_fingerprint':None}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                replace(work,**changes)

    def test_numerical_preflight_failure_preserves_paid_metadata_without_success(self):
        work=replace(complete_work(),maximum_value_visits=500,
            numerical_value_visit_bound=0,numerical_complete=False,
            physical_pair_count=0,polygon_clip_count=0,polygon_vertex_evaluation_count=0,
            failure_kind=AggregateEdgeWorkFailure.NUMERICAL_WORK)
        self.assertTrue(work.bound_exceeded)
        self.assertFalse(work.qualification_complete)
        self.assertEqual(work.value_visit_bound,400)
        with self.assertRaises(ValueError):replace(work,numerical_complete=True)
        with self.assertRaises(ValueError):replace(work,planning_value_visit_bound=0)

    def test_value_and_live_storage_share_the_original_source_limits(self):
        work=complete_work()
        with self.assertRaises(ValueError):replace(work,maximum_value_visits=1299)
        with self.assertRaises(ValueError):replace(work,maximum_temporary_bytes=26383)
        with self.assertRaises(ValueError):replace(work,retained_byte_bound=16385)

    def test_both_original_stages_and_binding_policy_are_required(self):
        cross=complete_work()
        broad=replace(cross,aggregate_basis=Basis.BROAD_MATERIAL_TRACE,bind_direct_edge=False)
        validate_aggregate_edge_work_stages((cross,broad))
        for works in ((),(cross,),(broad,cross),(cross,cross)):
            with self.subTest(works=works),self.assertRaises(ValueError):
                validate_aggregate_edge_work_stages(works)
        with self.assertRaises(ValueError):replace(broad,bind_direct_edge=True)

    def test_empty_stage_requires_complete_explicit_zero_work(self):
        work=replace(complete_work(),aggregate_edge_count=0,
            planning_value_visit_bound=0,metadata_value_visit_bound=0,
            numerical_value_visit_bound=0,metadata_work_preflight_bound=0,
            numerical_work_preflight_bound=0,physical_pair_count=0,
            polygon_clip_count=0,polygon_vertex_evaluation_count=0,
            retained_byte_bound=0,peak_temporary_bytes=0,input_fingerprint=None)
        self.assertTrue(work.qualification_complete)
        with self.assertRaises(ValueError):replace(work,metadata_value_visit_bound=1)
        with self.assertRaises(ValueError):replace(work,metadata_complete=False)


if __name__=='__main__':unittest.main()
