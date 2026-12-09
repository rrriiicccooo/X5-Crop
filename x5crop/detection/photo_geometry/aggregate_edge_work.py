"""Source-owned work for the two original aggregate-edge resolution stages.

This record accounts for metadata, complete joint-domain checks and their
storage. It does not grant a role, phase anchor, material pair or output vote.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .observation_types import BoundaryEdgeMeasurementBasis


class AggregateEdgeWorkFailure(str, Enum):
    PLANNING_WORK = "planning_work_bound_exceeded"
    PLANNING_STORAGE = "planning_storage_bound_exceeded"
    METADATA_WORK = "metadata_work_bound_exceeded"
    METADATA_STORAGE = "metadata_storage_bound_exceeded"
    NUMERICAL_WORK = "numerical_work_bound_exceeded"
    NUMERICAL_STORAGE = "numerical_storage_bound_exceeded"


@dataclass(frozen=True)
class AggregateEdgeWork:
    aggregate_basis: BoundaryEdgeMeasurementBasis
    bind_direct_edge: bool
    existing_edge_count: int
    aggregate_edge_count: int
    registered_trace_count: int
    maximum_value_visits: int
    maximum_temporary_bytes: int
    persistent_input_bytes: int
    planning_value_visit_bound: int
    metadata_value_visit_bound: int
    numerical_value_visit_bound: int
    metadata_work_preflight_bound: int
    numerical_work_preflight_bound: int
    metadata_complete: bool
    numerical_complete: bool
    physical_pair_count: int
    polygon_clip_count: int
    polygon_vertex_evaluation_count: int
    retained_byte_bound: int
    peak_temporary_bytes: int
    input_fingerprint: str | None
    failure_kind: AggregateEdgeWorkFailure | None
    native_broad_bound_edge_count: int = 0

    @property
    def value_visit_bound(self) -> int:
        return (self.planning_value_visit_bound + self.metadata_value_visit_bound
                + self.numerical_value_visit_bound)

    @property
    def bound_exceeded(self) -> bool:
        return self.failure_kind is not None

    @property
    def qualification_complete(self) -> bool:
        return not self.bound_exceeded and self.metadata_complete and self.numerical_complete

    @property
    def source_peak_temporary_bytes(self) -> int:
        return (0 if not self.peak_temporary_bytes
                else self.persistent_input_bytes + self.peak_temporary_bytes)

    def __post_init__(self) -> None:
        if not isinstance(self.aggregate_basis, BoundaryEdgeMeasurementBasis) or self.aggregate_basis not in (
            BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
            BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE,
        ):
            raise ValueError("aggregate work changed its original measurement basis")
        if any(type(v) is not bool for v in (
                self.bind_direct_edge, self.metadata_complete, self.numerical_complete)):
            raise TypeError("aggregate work requires explicit stage and binding states")
        if (self.bind_direct_edge
                != (self.aggregate_basis == BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE)):
            raise ValueError("aggregate work changed the direct binding policy")
        counts = (self.existing_edge_count, self.aggregate_edge_count,
            self.registered_trace_count, self.maximum_value_visits,
            self.maximum_temporary_bytes, self.persistent_input_bytes,
            self.planning_value_visit_bound, self.metadata_value_visit_bound,
            self.numerical_value_visit_bound, self.metadata_work_preflight_bound,
            self.numerical_work_preflight_bound, self.physical_pair_count,
            self.polygon_clip_count, self.polygon_vertex_evaluation_count,
            self.retained_byte_bound, self.peak_temporary_bytes, self.native_broad_bound_edge_count)
        if any(type(v) is not int or v < 0 for v in counts) or not self.registered_trace_count:
            raise ValueError("aggregate work requires complete nonnegative integer bounds")
        if (self.failure_kind is not None
                and not isinstance(self.failure_kind, AggregateEdgeWorkFailure)):
            raise TypeError("aggregate work requires its typed resource failure")
        if self.native_broad_bound_edge_count and (
                self.bind_direct_edge or not self.qualification_complete
                or self.native_broad_bound_edge_count > min(self.aggregate_edge_count, self.existing_edge_count)):
            raise ValueError("native broad support changed its complete qualification count")
        if (self.value_visit_bound > self.maximum_value_visits
                or self.metadata_value_visit_bound > self.metadata_work_preflight_bound
                or self.numerical_value_visit_bound > self.numerical_work_preflight_bound
                or self.retained_byte_bound > self.peak_temporary_bytes
                or self.peak_temporary_bytes
                and self.source_peak_temporary_bytes > self.maximum_temporary_bytes):
            raise ValueError("aggregate work exceeded its admitted source allowance")
        if self.input_fingerprint is not None and (
                type(self.input_fingerprint) is not str
                or len(self.input_fingerprint) != 64
                or any(c not in "0123456789abcdef" for c in self.input_fingerprint)):
            raise ValueError("aggregate work lost its complete mathematical input identity")
        if not self.aggregate_edge_count:
            if (not self.qualification_complete or self.value_visit_bound
                    or self.retained_byte_bound or self.peak_temporary_bytes
                    or self.physical_pair_count or self.polygon_clip_count
                    or self.polygon_vertex_evaluation_count or self.input_fingerprint is not None):
                raise ValueError("empty aggregate stage cannot claim new work or permission")
            return
        if self.qualification_complete:
            if (not self.planning_value_visit_bound or not self.metadata_value_visit_bound
                    or self.input_fingerprint is None or not self.retained_byte_bound
                    or self.physical_pair_count and not self.numerical_value_visit_bound):
                raise ValueError("complete aggregate work requires its full paid input and checks")
        elif self.failure_kind is None or self.numerical_complete:
            raise ValueError("unfinished aggregate work cannot publish a successful prefix")
        if (self.metadata_complete and (not self.planning_value_visit_bound
                or not self.metadata_value_visit_bound or self.input_fingerprint is None)
                or self.metadata_value_visit_bound and not self.planning_value_visit_bound):
            raise ValueError("aggregate metadata must retain its paid plan and input identity")
        if not self.metadata_complete and (
                self.numerical_value_visit_bound or self.physical_pair_count
                or self.polygon_clip_count or self.polygon_vertex_evaluation_count):
            raise ValueError("aggregate numerical work ran before complete metadata admission")
        if not self.physical_pair_count and (
                self.numerical_value_visit_bound or self.polygon_clip_count
                or self.polygon_vertex_evaluation_count):
            raise ValueError("aggregate work claimed numerical checks without both physical parents")


def aggregate_edge_value_visit_bound(works: tuple[AggregateEdgeWork, ...]) -> int:
    return sum(work.value_visit_bound for work in works)


def aggregate_edge_retained_byte_bound(works: tuple[AggregateEdgeWork, ...]) -> int:
    return sum(work.retained_byte_bound for work in works)


def validate_aggregate_edge_work_stages(works: tuple[AggregateEdgeWork, ...]) -> None:
    if (type(works) is not tuple or len(works) != 2
            or any(not isinstance(work, AggregateEdgeWork) for work in works)
            or tuple(work.aggregate_basis for work in works) != (
                BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE)):
        raise ValueError("registered aggregate work requires both original ordered stages")
