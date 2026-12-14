"""Independent dimensions for an already complete global physical member set."""

from dataclasses import dataclass, field, replace

from ...domain import EvidenceState
from ..gate_checks import DetectionFailureFact, GateGap, failure_fact
from .model import QueryPurpose
from .broad_material_association import BroadAssociationState
from .source_native_size_review import SourceNativeSizeWork, source_native_size_review_plan
from .template_common_output import CommonHOutput, CommonHOutputAuthority
from .template_phase_model import PhaseFitStatus
from .template_output import common_h_output_footprint
from .template_photo_frame_collection import PhotoFrameCrossCollection, build_photo_frame_cross_collection
from .template_photo_frame_output_size import (
    NativeCommonOutputSizeProof, NativeSourceOutputSizeAssessment, native_source_output_size_assessment,
)
from .template_runtime_model import template_pre_frame_live_temporary_bytes


def global_common_retained_byte_bound(original):
    return original.native_output_retained_byte_bound


def global_common_collection_retained_byte_bound(batch):
    # The collector prices one retained candidate set plus one solver scratch
    # set at its peak. Solver scratch is gone after the frozen result returns.
    # A refused solver has retained no candidate result at all.
    return (batch.work.retained_byte_bound
        -(batch.work.solver_retained_byte_bound if not batch.assessments else 0))


@dataclass(frozen=True)
class GlobalCommonSizeRecovery:
    """The original complete output owns authority; this ledger owns metrology only."""
    original_common: CommonHOutput
    collection: PhotoFrameCrossCollection
    size_assessment: NativeSourceOutputSizeAssessment | None
    size_work: SourceNativeSizeWork
    original_common_retained_bytes: int
    retained_review_bytes: int
    output_geometry_ids: tuple[str,...]
    failure: DetectionFailureFact | None
    scope: str = field(default='output_size_only',init=False)

    def __post_init__(self):
        original=self.original_common
        if (not isinstance(original,CommonHOutput) or original.photo_frame_cross is not None
                or original.native_photo_output_size_proof is not None or original.failure is not None
                or not isinstance(self.collection,PhotoFrameCrossCollection)
                or self.collection.budget.frame_count!=original.output_slot_count
                or not isinstance(self.size_work,SourceNativeSizeWork)
                or self.size_work.plan.frame_count!=original.output_slot_count
                or self.original_common_retained_bytes!=global_common_retained_byte_bound(original)
                or type(self.retained_review_bytes) is not int or self.retained_review_bytes<0
                or (self.size_assessment is not None)!=self.size_work.measurement_started
                or self.size_assessment is not None and (
                    not isinstance(self.size_assessment,NativeSourceOutputSizeAssessment)
                    or self.size_assessment.source_placement_id!=original.placements[0].placement_id
                    or len(self.size_assessment.donors)!=self.size_work.donor_count)
                or self.failure is not None and not isinstance(self.failure,DetectionFailureFact)
                or bool(self.output_geometry_ids)!=(self.failure is None)
                or self.output_geometry_ids and (
                    self.size_assessment is None or self.size_assessment.proof is None
                    or len(self.output_geometry_ids)!=original.output_slot_count
                    or len(set(self.output_geometry_ids))!=original.output_slot_count
                    or set(self.output_geometry_ids)&{output.geometry_id for output in original.output_footprints}
                    or self.size_work.output_evaluation_count!=original.output_slot_count)):
            raise ValueError('global common recovery changed its original universe, metrology or completed work')

    @property
    def peak_temporary_bytes(self):
        return max(self.collection.work.started_peak_temporary_byte_bound,
            self.size_work.peak_temporary_bytes)

    @property
    def own_retained_byte_bound(self):
        return (self.original_common_retained_bytes+global_common_collection_retained_byte_bound(self.collection)
            +(self.size_work.plan.own_peak_byte_bound if self.size_work.measurement_started else 0))


def global_common_size_recovery_required(prepared,original,authority,*,source_output_count):
    """The complete global member proof precedes output sizing and content checks."""
    return (isinstance(original,CommonHOutput) and original.photo_frame_cross is None
        and not original.enclosing_member_indices
        and original.native_photo_output_size_proof is None and original.failure is None
        and isinstance(authority,CommonHOutputAuthority) and authority.state==EvidenceState.SUPPORTED
        and authority.placement_id==original.placement_id
        and prepared.phase_competition.status==PhaseFitStatus.RESOLVED
        and not any(item.broad_material_association is not None
            and item.broad_material_association.state==BroadAssociationState.BOUND_EXCEEDED
            for item in prepared.measurement_sets)
        and source_output_count==original.output_slot_count
        and not original.source_scan_geometry.height_state.observation_ids
        and not all(budget.state==EvidenceState.SUPPORTED for budget in original.direct_use_budget_assessments)
        and prepared.phase_input.source_domain is not None
        and {QueryPurpose.TOP_CORRIDOR,QueryPurpose.BOTTOM_CORRIDOR}
            <= {item.query.purpose for item in prepared.measurement_sets})


def recover_global_common_size(prepared,original,authority, *, source_output_count, retained_review_bytes=0):
    """Measure only an independently qualified whole-source global member set.

    The unchanged global member set remains the physical authority, including
    when some local Crosses remain unclosed. No local prefix becomes output.
    """
    if not global_common_size_recovery_required(prepared,original,authority,source_output_count=source_output_count):
        return None,original
    reserve=global_common_retained_byte_bound(original)
    batch=build_photo_frame_cross_collection(phase=prepared.phase_competition,
        source_width_authority=prepared.source_frame_width_authority,sequence_edges=prepared.sequence_edges,
        measurement_sets=prepared.measurement_sets,source_extent=prepared.phase_input.source_domain.source_extent,
        width_axis=prepared.width_axis,original_cross_input=prepared.cross_input,
        original_cross=prepared.cross_competition,original_registration_work=prepared.cross_registration_work,
        coarse_bindings=tuple(binding for binding in (*prepared.top_cross_bindings,*prepared.bottom_cross_bindings)
            if binding.coarse_side_fact is not None),
        maximum_temporary_bytes=prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes,
        maximum_coherent_role_value_visits=max(0, prepared.measurement_plan.pixel_bounds.max_pixel_queries
            - prepared.measurement_work.pixel_query_count - prepared.measurement_work.peak_source_value_visit_bound),
        prior_peak_temporary_bytes=template_pre_frame_live_temporary_bytes(prepared)+reserve+retained_review_bytes,
        registration_stage=prepared.photo_frame_registration_stage,
        separator_rails=prepared.measurement_work.native_separator_rail_stage)
    if batch is None:
        raise ValueError('eligible global common metrology lost its original registered input')
    return evaluate_global_common_size(original,batch,
        prior_source_value_visits=(prepared.measurement_work.peak_source_value_visit_bound
            + batch.work.source_value_visit_bound
            - prepared.measurement_work.photo_frame_cross_role_value_visit_bound),
        retained_review_bytes=retained_review_bytes)


def evaluate_global_common_size(original,batch,*,prior_source_value_visits,retained_review_bytes):
    """Replay complete measurements and all original windows without new fits."""
    parent=original.placements[0]
    native=tuple(member for output in original.output_footprints for member in output.members)
    plan=source_native_size_review_plan(parent,batch,native,
        prior_source_value_visit_bound=prior_source_value_visits,
        prior_peak_temporary_bytes=batch.budget.prior_peak_temporary_bytes
            +global_common_collection_retained_byte_bound(batch))
    assessment=None;measured=None;failure=None;donors=0;evaluations=0
    if not plan.admitted:
        failure=failure_fact(GateGap.PRODUCER_BOUND_EXCEEDED,
            detail='global common output metrology exceeds the original source allowance')
    else:
        assessment=native_source_output_size_assessment(parent.source_scan_geometry,batch,parent,
            source_output_count=original.output_slot_count)
        donors=len(assessment.donors)
        if assessment.proof is None:
            failure=failure_fact(GateGap.SOURCE_SCAN_GEOMETRY_UNAVAILABLE,
                detail=assessment.detail or assessment.failure.value)
        else:
            # Size and all donor facts were frozen before inspecting windows.
            # The helper either produces the same complete slot set or fails.
            try:
                measured=size_global_common_output(original,assessment)
                evaluations=original.output_slot_count
            except GlobalCommonSizeOutputError as error:
                evaluations=error.output_evaluation_count
                failure=failure_fact(GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE,detail=str(error))
            except ValueError as error:
                failure=failure_fact(GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE,detail=str(error))
    work=SourceNativeSizeWork(plan,assessment is not None,donors,evaluations)
    record=GlobalCommonSizeRecovery(original,batch,assessment,work,
        global_common_retained_byte_bound(original),retained_review_bytes,
        () if measured is None else tuple(output.geometry_id for output in measured.output_footprints),failure)
    return record,original if measured is None else measured


class GlobalCommonSizeOutputError(ValueError):
    """Keep started window work when an original protected slot cannot be built."""
    def __init__(self,detail,output_evaluation_count):
        super().__init__(detail)
        self.output_evaluation_count=output_evaluation_count


def size_global_common_output(original, assessment):
    """Resize all original slots without changing any physical member or authority."""
    if (not isinstance(original,CommonHOutput) or original.photo_frame_cross is not None
            or original.native_photo_output_size_proof is not None or original.failure is not None
            or len(original.output_footprints)!=original.output_slot_count
            or not isinstance(assessment,NativeSourceOutputSizeAssessment) or assessment.proof is None):
        raise ValueError('global common dimensions require the complete unchanged original output and independent proof')
    proof=NativeCommonOutputSizeProof(original.placement_id,
        tuple(placement.placement_id for placement in original.placements),assessment.proof)
    outputs=[]
    for output in original.output_footprints:
        try:
            outputs.append(common_h_output_footprint(original.placements,output.members,
                native_photo_output_size_proof=proof))
        except ValueError as error:
            raise GlobalCommonSizeOutputError(str(error),len(outputs)+1) from error
    return replace(original,output_footprints=tuple(outputs),native_photo_output_size_proof=proof)
