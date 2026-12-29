"""Materialize the complete retained H set using the existing output owners."""

from __future__ import annotations

from .template_cross_output_membership import complete_enclosing_output_members, scoped_enclosing_veto_indices

from dataclasses import dataclass, field, replace
from functools import cached_property

from ...domain import EvidenceState, FiniteInterval, ObservationId
from ...run_local_identity import run_local_id
from ..gate_checks import DetectionFailureFact, GateGap, failure_fact
from ..source_core import SourceLaneEvidence
from .output_model import CommonOutputFootprint, OutputBoundaryUse, OutputFootprint
from .template_cross_model import (
    CrossFailureKind, CrossFit, CrossFitCompetition, CrossFitStatus,
    CrossHeightProjectionBasis, CrossLineProjectionBasis,
    TemplateCrossInput,
)
from .template_cross_support import SupportFitCompetition, SupportFitStatus, fit_enclosing_support
from .model import BoundaryRole
from .template_family_membership import MembershipState
from .template_feasible_geometry import project_format_placement
from .template_measurement_plan_model import MAX_CROSS_PAIRS
from .template_output import (
    SUPPORT_DEPARTURE_CACHE_BYTES, common_h_output_footprint, common_direct_use_budget_assessment,
    output_footprint_from_template_placement,
)
from .template_enclosing_support_aperture import not_applicable_enclosing_support_aperture_authority
from .template_enclosing_support_aperture import EnclosingSupportApertureAuthority, derive_enclosing_support_aperture_authority
from .template_aspect_ratio import reconcile_direct_aperture_height
from .template_aspect_ratio_model import ApertureAspectRatioAuthority
from .template_direct_role_aperture_domain import (
    DirectRoleApertureDomainAuthority, assess_direct_role_aperture_domain_authority,
)
from .template_family_membership import MembershipProjectionCoverage
from .template_phase_model import PhaseFitResult, PhaseFitStatus
from .template_placement import FormatPlacement
from .native_exterior_cross_support import ExteriorCrossRead, ExteriorCrossStage
from .native_carrier_extent import CarrierExteriorRead
from .native_partition_exterior import PartitionExteriorRead
from .native_optical_exterior import OpticalExteriorRead
from .native_dark_carrier import DarkCarrierRead
from .native_strip_height import StripHeightRead
from .native_carrier_color_extent import CarrierColorExtentRead
from .native_scoped_carrier_extent import ScopedCarrierExtentRead
from .template_registration import CrossRegistrationWorkReceipt, local_cross_refinements_closed
from .template_registration import membership_projection_coverage
from .source_geometry import SourceScanGeometry
from .template_photo_frame_collection import PhotoFrameCrossCollection
from .template_photo_frame_height import (
    NativePhotoFrameHeightCalibration,native_photo_frame_height_measurement_bounds,
    native_photo_frame_partial_projection_bounds,
)
from .template_photo_frame_output_size import (
    NativePhotoFrameOutputSizeProof, NativeCommonOutputSizeProof, native_photo_frame_output_size_assessment,
    native_photo_frame_output_size_bounds,
)


@dataclass(frozen=True)
class CompleteCrossHeightCalibration:
    """An OR envelope of all direct H interpretations, never a new fit.

    The representative only sizes the source's fixed output. It is not an H
    observation shared by the alternatives and cannot feed Cross selection.
    """

    initial_source_geometry: SourceScanGeometry
    member_observation_pairs: tuple[tuple[ObservationId, ...], ...]
    member_height_intervals_px: tuple[FiniteInterval, ...]
    group_member_indices: tuple[tuple[int, ...], tuple[int, ...]]
    member_height_evaluation_count: int
    height_hull_px: FiniteInterval
    source_geometry: SourceScanGeometry

    def __post_init__(self) -> None:
        pairs = self.member_observation_pairs
        heights = self.member_height_intervals_px
        if (not 1 < len(pairs) <= MAX_CROSS_PAIRS or len(heights) != len(pairs)
                or type(self.member_height_evaluation_count) is not int
                or self.member_height_evaluation_count != len(pairs)
                or len(set(pairs)) != len(pairs)
                or any(len(pair) != 2 or len(set(pair)) != 2 for pair in pairs)
                or any(not isinstance(identity, ObservationId) for pair in pairs for identity in pair)
                or any(height.minimum <= 0 for height in heights)
                or self.initial_source_geometry.height_state.observation_ids
                or len(self.group_member_indices) != 2
                or any(type(i) is not int or not 0 <= i < len(pairs)
                       for view in self.group_member_indices for i in view)
                or set(i for view in self.group_member_indices for i in view) != set(range(len(pairs)))
                or any(len(set(view)) != len(view) for view in self.group_member_indices)
                or self.height_hull_px != FiniteInterval(min(h.minimum for h in heights), max(h.maximum for h in heights))):
            raise ValueError("complete Cross height lost an alternative or its OR envelope")
        expected = _source_from_complete_heights(self.initial_source_geometry, pairs, self.height_hull_px)
        if replace(expected, geometry_id=self.source_geometry.geometry_id) != self.source_geometry:
            raise ValueError("complete Cross height changed source dimensions or provenance")


def _source_from_complete_heights(source, pairs, height):
    return SourceScanGeometry.from_axis_states(source.frame_spec, source.width_state,
        source.height_state.intersect_observed_extent(height,
            observation_ids=tuple(sorted({identity for pair in pairs for identity in pair}, key=str)),
        ), scale_authority=source.scale_authority)


def complete_cross_height_calibration(
    source: SourceScanGeometry, *, phase: PhaseFitResult, cross: CrossFitCompetition,
    registration: CrossRegistrationWorkReceipt, observations, cross_input: TemplateCrossInput,
) -> CompleteCrossHeightCalibration | None:
    """Size from a complete direct-H set before any output or budget exists.

    All member fits and the original Cross input remain unchanged. A later
    member-authority, content or budget failure still withholds the source.
    """
    if (phase.status != PhaseFitStatus.RESOLVED or source.height_state.observation_ids
            or cross.aperture_aspect_ratio_authority.consumed_for_cross_inference):
        return None
    members = common_h_fit_members(cross, registration)
    if members is None or any(fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR for fit in members[0]):
        return None
    if membership_projection_coverage(registration.membership, observations,
            (*cross_input.top_bindings, *cross_input.bottom_bindings)) is None:
        return None
    fits, mapping = members
    if any(reconcile_direct_aperture_height(cross.aperture_aspect_ratio_authority,
            fit.height_compatibility_px).blocks_cross_resolution for fit in fits):
        return None
    pairs = tuple(fit.bound_observation_ids for fit in fits)
    if len(set(pairs)) != len(pairs):
        return None
    heights = tuple(fit.height_compatibility_px for fit in fits)
    height = FiniteInterval(min(h.minimum for h in heights), max(h.maximum for h in heights))
    return CompleteCrossHeightCalibration(source, pairs, heights, mapping, len(heights), height,
        _source_from_complete_heights(source, pairs, height))


def common_member_center_authority(fit: CrossFit) -> EnclosingSupportApertureAuthority:
    # The frozen calibration was validated for selected unique support pairs.
    # An unresolved member must retain its entire physical center interval.
    return derive_enclosing_support_aperture_authority(fit, calibration=None)


def common_member_center_authority_matches(placement: FormatPlacement) -> bool:
    actual = placement.enclosing_support_aperture_authority
    expected = common_member_center_authority(placement.cross_fit)
    # Authority IDs are allocated within a run. Replay must reproduce every
    # physical field, while references in the saved proof retain the saved ID.
    return actual == replace(expected, authority_id=actual.authority_id)


def photo_frame_output_storage_bounds(member_count,frame_count,maximum_trace_count,height_retained_bytes,
                                      partial_retained_bytes=0,output_size_retained_bytes=0):
    """One storage formula shared by Frame planning and completed bodies."""
    member = 65536+8192*frame_count+512*maximum_trace_count
    return member,member_count*member+65536*frame_count+height_retained_bytes+partial_retained_bytes+output_size_retained_bytes


@dataclass(frozen=True)
class CommonHOutputWork:
    member_count: int
    reused_projection_count: int
    projection_count: int
    output_evaluation_count: int
    common_output_evaluation_count: int
    member_budget_evaluation_bound: int
    frame_member_counts: tuple[int,...] = ()
    retained_byte_bound: int = 0
    peak_temporary_byte_bound: int = 0
    native_height_pair_evaluation_count: int = 0
    partial_role_evaluation_count: int = 0
    native_height_measurement_visit_bound: int = 0
    native_height_measurement_retained_byte_bound: int = 0
    native_partial_projection_visit_bound: int = 0
    native_partial_projection_retained_byte_bound: int = 0
    native_output_size_measurement_visit_bound: int = 0
    native_output_size_measurement_retained_byte_bound: int = 0
    native_output_size_pair_evaluation_count: int = 0
    support_connection_retained_byte_bound: int = 0
    support_connection_peak_temporary_byte_bound: int = 0
    support_departure_cache_byte_bound: int = 0

    def __post_init__(self) -> None:
        values = (self.member_count,self.reused_projection_count,self.projection_count,
            self.output_evaluation_count,self.common_output_evaluation_count,self.member_budget_evaluation_bound,
            self.retained_byte_bound,self.peak_temporary_byte_bound,
            self.native_height_pair_evaluation_count,self.partial_role_evaluation_count,
            self.native_height_measurement_visit_bound,self.native_height_measurement_retained_byte_bound,
            self.native_partial_projection_visit_bound,self.native_partial_projection_retained_byte_bound,
            self.native_output_size_measurement_visit_bound,self.native_output_size_measurement_retained_byte_bound,
            self.native_output_size_pair_evaluation_count,
            self.support_connection_retained_byte_bound,self.support_connection_peak_temporary_byte_bound,
            self.support_departure_cache_byte_bound,
            *self.frame_member_counts)
        if any(type(value) is not int or value < 0 for value in values) or (
            not 1 <= self.member_count <= MAX_CROSS_PAIRS
            or self.support_departure_cache_byte_bound not in (0, SUPPORT_DEPARTURE_CACHE_BYTES)
            or self.reused_projection_count + self.projection_count > self.member_count
            or self.peak_temporary_byte_bound<self.retained_byte_bound
            or bool(self.native_height_measurement_visit_bound) != bool(self.native_height_measurement_retained_byte_bound)
            or bool(self.native_partial_projection_visit_bound) != bool(self.native_partial_projection_retained_byte_bound)
            or bool(self.native_output_size_measurement_visit_bound) != bool(self.native_output_size_measurement_retained_byte_bound)
            or (self.native_height_measurement_retained_byte_bound
                + self.native_partial_projection_retained_byte_bound
                + self.native_output_size_measurement_retained_byte_bound) > self.retained_byte_bound
            or self.frame_member_counts and (any(value<=0 for value in self.frame_member_counts)
                or sum(self.frame_member_counts)!=self.member_count
                or self.common_output_evaluation_count>len(self.frame_member_counts))
            or self.member_budget_evaluation_bound != (
                sum(self.frame_member_counts[:self.common_output_evaluation_count]) if self.frame_member_counts
                else self.member_count * self.common_output_evaluation_count)
        ):
            raise ValueError("common H output work is incomplete or unbounded")


@dataclass(frozen=True)
class CommonHOutput:
    """A shared crop, keeping every native interpretation and its proof.

    Materialization does not grant selection authority. In particular, the
    complete retained group set is not proof of upstream search completeness.
    """

    placement_id: str
    placements: tuple[FormatPlacement, ...]
    group_member_indices: tuple[tuple[int, ...], tuple[int, ...]]
    output_footprints: tuple[CommonOutputFootprint, ...]
    failure: DetectionFailureFact | None
    work: CommonHOutputWork
    frame_member_indices: tuple[tuple[int,...],...] = ()
    photo_frame_cross: PhotoFrameCrossCollection | None = None
    native_photo_height_calibration: NativePhotoFrameHeightCalibration | None = None
    outer_placement: FormatPlacement | None = None
    enclosing_member_indices: tuple[int,...] = ()
    native_photo_output_size_proof: NativePhotoFrameOutputSizeProof | NativeCommonOutputSizeProof | None = None
    exterior_cross_stage: ExteriorCrossStage | None = None
    budget_supported: bool = field(init=False)
    native_output_retained_byte_bound: int = field(init=False)

    def __post_init__(self) -> None:
        ids = tuple(p.placement_id for p in self.placements)
        if (not self.placement_id or self.placement_id in ids
                or len(set(ids)) != len(ids) or len(ids) != self.work.member_count
                or len(self.group_member_indices) != 2
                or any(type(i) is not int or not 0 <= i < len(ids)
                       for view in self.group_member_indices for i in view)
                or any(type(i) is not int or not 0 <= i < len(ids) for i in self.enclosing_member_indices)
                or len(set(self.enclosing_member_indices)) != len(self.enclosing_member_indices)
                or (set(i for view in self.group_member_indices for i in view)
                    | set(self.enclosing_member_indices)) != set(range(len(ids)))):
            raise ValueError("common H output lost its complete group mapping")
        first = self.placements[0]
        exterior = self.exterior_cross_stage
        frame_mode = self.photo_frame_cross is not None
        if exterior is not None and (
                not isinstance(exterior, ExteriorCrossStage) or self.failure is not None or not self.output_footprints
                or (frame_mode and (
                    exterior.maximum_temporary_bytes > self.photo_frame_cross.budget.maximum_temporary_bytes
                    or exterior.source_extent != self.photo_frame_cross.frame_scopes[0].domain.source_extent))
                or (not frame_mode and (exterior.reused_carrier_frame_ordinals
                    or any(not isinstance(item, PartitionExteriorRead) for item in exterior.reads)
                    or exterior.source_extent != self.output_footprints[0].source_extent))
                or any(not 1 <= item.frame_ordinal <= first.output_slot_count
                       or not 1 <= item.anchor_ordinal <= first.output_slot_count
                       or not isinstance(item, ScopedCarrierExtentRead) and
                           abs(item.frame_ordinal - item.anchor_ordinal) !=
                           (0 if isinstance(item, (CarrierExteriorRead, CarrierColorExtentRead, PartitionExteriorRead,
                                                  OpticalExteriorRead, DarkCarrierRead, StripHeightRead)) else
                            2 if isinstance(item, ExteriorCrossRead) and item.plan.complete_rail else 1)
                       for item in exterior.reads)):
            raise ValueError("common H output borrowed an exterior proof from another source or scope")
        if frame_mode:
            batch=self.photo_frame_cross
            if (not isinstance(batch,PhotoFrameCrossCollection) or not batch.complete
                    or len(self.frame_member_indices)!=first.output_slot_count
                    or len(batch.assessments)!=first.output_slot_count
                    or tuple(len(indices) for indices in self.frame_member_indices)!=self.work.frame_member_counts
                    or tuple(index for indices in self.frame_member_indices for index in indices)!=tuple(range(len(ids)))):
                raise ValueError('Frame common output lost its complete factorized member mapping')
            for ordinal,(indices,assessment) in enumerate(zip(self.frame_member_indices,batch.assessments,strict=True),1):
                if (tuple(self.placements[index].cross_fit for index in indices)!=assessment.member_fits
                        or any(self.placements[index].photo_frame_measurement_scope!=assessment.registration.scope
                               and not (self.placements[index].cross_fit.boundary_use==OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
                                        and self.placements[index].photo_frame_measurement_scope is None
                                        and self.placements[index].cross_fit.measurement_scope_id is None)
                               for index in indices)):
                    raise ValueError('Frame common output borrowed a member from another photo')
            expected_groups = tuple(tuple(
                self.frame_member_indices[ordinal][index]
                for ordinal, assessment in enumerate(batch.assessments)
                for index in assessment.group_member_indices[view]
            ) for view in range(2))
            if self.group_member_indices != expected_groups:
                raise ValueError('Frame common output changed a complete local group mapping')
            expected_enclosing=tuple(self.frame_member_indices[ordinal][index]
                for ordinal,assessment in enumerate(batch.assessments)
                for index in assessment.enclosing_member_indices)
            if self.enclosing_member_indices != expected_enclosing:
                raise ValueError('Frame common output omitted or borrowed an enclosing member')
            calibration=self.native_photo_height_calibration
            if calibration is not None and (
                    not isinstance(calibration,NativePhotoFrameHeightCalibration)
                    or calibration.frame_scopes!=batch.frame_scopes
                    or calibration.frozen_member_fits!=batch.frozen_member_fits
                    or calibration.source_geometry!=first.source_scan_geometry):
                raise ValueError('Frame common output changed its independent native H metrology')
            height_bounds = (self.work.native_height_measurement_visit_bound,
                             self.work.native_height_measurement_retained_byte_bound)
            if (calibration is not None or any(height_bounds)) and height_bounds != (
                    native_photo_frame_height_measurement_bounds(batch.frame_scopes,batch.frozen_member_fits)):
                raise ValueError('Frame common output lost its complete native H measurement work')
            if self.work.native_height_pair_evaluation_count != (
                    0 if calibration is None else calibration.member_height_evaluation_count):
                raise ValueError('Frame common output changed its actual native H pair evaluations')
            size_proof=self.native_photo_output_size_proof
            if size_proof is not None and not isinstance(size_proof,NativePhotoFrameOutputSizeProof):
                raise ValueError('Frame common output cannot borrow global output-only dimensions')
            size_bounds=(self.work.native_output_size_measurement_visit_bound,
                         self.work.native_output_size_measurement_retained_byte_bound)
            expected_size,actual_size_pair_count=(native_photo_frame_output_size_assessment(
                first.source_scan_geometry,batch) if any(size_bounds) else (None,0))
            if size_proof is not None and (
                    calibration is not None
                    or size_proof.physical_source_geometry!=first.source_scan_geometry):
                raise ValueError('Frame common output changed independent output-only metrology')
            if expected_size is not None and size_proof is not None:
                # Run-local names are independently restored by full replay;
                # this structural check preserves every physical source field.
                expected_size=replace(expected_size,sizing_source_geometry=replace(
                    expected_size.sizing_source_geometry,
                    geometry_id=size_proof.sizing_source_geometry.geometry_id))
            if size_proof!=expected_size:
                raise ValueError('Frame common output omitted or changed complete output-size metrology')
            if (size_proof is not None or any(size_bounds)) and size_bounds != native_photo_frame_output_size_bounds(batch):
                raise ValueError('Frame common output lost complete output-size measurement work')
            if self.work.native_output_size_pair_evaluation_count != actual_size_pair_count:
                raise ValueError('Frame common output changed actual independent output-size pair work')
            if (self.work.native_partial_projection_visit_bound,
                    self.work.native_partial_projection_retained_byte_bound) != (
                    native_photo_frame_partial_projection_bounds(batch.frame_scopes,batch.frozen_member_fits)):
                raise ValueError('Frame common output lost its complete partial-role projection work')
            trace_count = max((len(binding.effective_trace_coordinates_px)
                for members in batch.frozen_member_fits for fit in members for binding in fit.direct_bindings),default=0)
            member_storage,retained = photo_frame_output_storage_bounds(len(ids),first.output_slot_count,
                trace_count,self.work.native_height_measurement_retained_byte_bound,
                self.work.native_partial_projection_retained_byte_bound,
                self.work.native_output_size_measurement_retained_byte_bound)
            if (self.work.retained_byte_bound != retained
                    or self.work.peak_temporary_byte_bound != max(self.work.support_connection_peak_temporary_byte_bound,
                        0 if exterior is None else exterior.source_peak_byte_bound,
                        batch.work.peak_temporary_byte_bound+retained+member_storage
                            +self.work.support_connection_retained_byte_bound+self.work.support_departure_cache_byte_bound)
                    or self.work.support_departure_cache_byte_bound and not self.enclosing_member_indices
                    or self.work.peak_temporary_byte_bound > batch.budget.maximum_temporary_bytes):
                raise ValueError('Frame common output changed its admitted complete storage plan')
            outer=self.outer_placement
            if outer is not None and (not isinstance(outer,FormatPlacement)
                    or outer.photo_frame_measurement_scope is not None or outer.sequence_fit!=first.sequence_fit
                    or outer.lane_id!=first.lane_id or outer.width_axis!=first.width_axis
                    or outer.output_slot_count!=first.output_slot_count):
                raise ValueError('Frame common output changed its original long-axis outer evidence')
        elif (self.frame_member_indices or self.work.frame_member_counts
                or self.work.native_height_measurement_visit_bound or self.work.native_height_measurement_retained_byte_bound
                or self.work.native_partial_projection_visit_bound or self.work.native_partial_projection_retained_byte_bound
                or self.work.native_height_pair_evaluation_count
                or self.native_photo_height_calibration is not None or self.outer_placement is not None
                or isinstance(self.native_photo_output_size_proof,NativePhotoFrameOutputSizeProof)
                or self.work.native_output_size_measurement_visit_bound
                or self.work.native_output_size_measurement_retained_byte_bound
                or self.work.native_output_size_pair_evaluation_count
                or self.work.support_connection_retained_byte_bound
                or self.work.support_connection_peak_temporary_byte_bound
                or self.work.support_departure_cache_byte_bound
                or len(ids)<=1 or any(p.photo_frame_measurement_scope is not None for p in self.placements)):
            raise ValueError('global common H output cannot consume Frame-scoped placement evidence')
        if not frame_mode and self.native_photo_output_size_proof is not None:
            proof=self.native_photo_output_size_proof
            if (not isinstance(proof,NativeCommonOutputSizeProof)
                    or proof.member_placement_ids!=ids
                    or proof.original_common_placement_id!=self.placement_id
                    or proof.physical_source_geometry!=first.source_scan_geometry
                    or proof.measurement.sequence_fit!=first.sequence_fit):
                raise ValueError('global common output borrowed another independent sizing measurement')
        if any(p.lane_id != first.lane_id or p.output_slot_count != first.output_slot_count
               or p.sequence_fit != first.sequence_fit or p.source_scan_geometry != first.source_scan_geometry
               or p.global_lattice_authority != first.global_lattice_authority
               for p in self.placements):
            raise ValueError("common H output requires fixed W and shared source authority")
        if not frame_mode:
            groups = set(i for view in self.group_member_indices for i in view)
            if (self.enclosing_member_indices != _global_enclosing_indices(self.placements)
                    or groups.intersection(self.enclosing_member_indices)
                    or self.enclosing_member_indices and (self.native_photo_output_size_proof is not None
                        or self.exterior_cross_stage is not None or self.work.reused_projection_count)):
                raise ValueError("global common output changed its enclosing member scope")
        if self.failure is None:
            if (len(self.output_footprints) != first.output_slot_count
                    or self.work.common_output_evaluation_count != first.output_slot_count
                    or self.work.output_evaluation_count != self.work.projection_count * (1 if frame_mode else first.output_slot_count)
                    or self.work.projection_count + self.work.reused_projection_count != len(ids)):
                raise ValueError("common H output must cover every member and slot")
            for ordinal, output in enumerate(self.output_footprints, 1):
                expected_ids=(tuple(ids[index] for index in self.frame_member_indices[ordinal-1]) if frame_mode else ids)
                expected_vetoes = (scoped_enclosing_veto_indices(batch.assessments[ordinal - 1].member_fits)
                                   if frame_mode else ())
                if (tuple(m.envelope.placement_id for m in output.members) != expected_ids
                        or output.enclosing_veto_indices != expected_vetoes
                        or any(m.envelope.lane_ordinal != ordinal for m in output.members)
                        or output.native_photo_output_size_proof!=self.native_photo_output_size_proof):
                    raise ValueError("common H output changed member or slot ownership")
        elif not isinstance(self.failure, DetectionFailureFact) or self.output_footprints:
            raise ValueError("failed common H output cannot expose a partial crop")
        if self.work.output_evaluation_count > self.work.projection_count * first.output_slot_count:
            raise ValueError("common H output evaluation count exceeds member slots")
        if self.work.common_output_evaluation_count > first.output_slot_count:
            raise ValueError("common H output evaluation count exceeds slots")
        # Freeze the completed parent's scalar summaries within its original
        # member/output accounting. Late admission must not traverse children
        # merely to discover that no metadata allowance remains.
        object.__setattr__(self, 'budget_supported', self.failure is None
            and all(output.budget_supported for output in self.output_footprints))
        trace_count = max((len(binding.effective_trace_coordinates_px)
            for placement in self.placements for binding in placement.cross_fit.direct_bindings), default=0)
        object.__setattr__(self, 'native_output_retained_byte_bound',
            photo_frame_output_storage_bounds(len(self.placements), first.output_slot_count, trace_count, 0)[1]
            + (exterior.retained_byte_bound if exterior is not None and not frame_mode else 0))

    @property
    def lane_id(self) -> str:
        return self.placements[0].lane_id

    @property
    def output_slot_count(self) -> int:
        return self.placements[0].output_slot_count

    @property
    def sequence_fit(self):
        return self.placements[0].sequence_fit

    @cached_property
    def composition(self):
        from .direct_composition import compose_source, inferred_cycle
        stage = self.exterior_cross_stage
        priors = None
        if stage is not None and stage.reads and isinstance(stage.reads[-1], StripHeightRead):
            read = stage.reads[-1]
            original = {s.ordinal: s.original_normal for s in read.plan.slots if s.ordinal in read.applied_frame_ordinals}
            priors = tuple(original.get(o.lane_ordinal) for o in self.output_footprints)
        elif stage is not None:
            original = {r.frame_ordinal: r.plan.height_continuation.original_normal for r in stage.reads
                        if isinstance(r, ScopedCarrierExtentRead) and r.plan.height_continuation is not None
                        and r.frame_ordinal in stage.applied_frame_ordinals}
            if original:
                priors = tuple(original.get(o.lane_ordinal) for o in self.output_footprints)
        return compose_source(self.output_footprints, inferred_cycle(self.sequence_fit), prior_normals=priors)

    def delivery_composition(self, contacts):
        from .direct_composition import reserve_inferred_sides
        from .measured_transport import measured_transport_windows
        plan = measured_transport_windows(self, self.composition, contacts=contacts)
        return reserve_inferred_sides(self, self.composition, measured=plan, contacts=contacts)

    @property
    def source_scan_geometry(self):
        return self.placements[0].source_scan_geometry

    @property
    def width_axis(self):
        return self.placements[0].width_axis

    @property
    def enclosing_support_aperture_authority(self):
        authorities = tuple(p.enclosing_support_aperture_authority for p in self.placements)
        for state in (EvidenceState.CONTRADICTED, EvidenceState.UNAVAILABLE, EvidenceState.SUPPORTED):
            member = next((item for item in authorities if item.state == state), None)
            if member is not None:
                return member
        return not_applicable_enclosing_support_aperture_authority()

    @property
    def direct_use_budget_assessments(self):
        return tuple(common_direct_use_budget_assessment(output) for output in self.output_footprints)


@dataclass(frozen=True)
class CommonHOutputAuthority:
    """Member authority for one common crop; final output checks stay in Gate."""

    placement_id: str
    member_placement_ids: tuple[str, ...]
    membership_coverage: tuple[MembershipProjectionCoverage, ...] | None
    aperture_aspect_ratio_authorities: tuple[ApertureAspectRatioAuthority, ...]
    direct_role_aperture_domain_authorities: tuple[DirectRoleApertureDomainAuthority | None, ...]
    enclosing_support_competitions: tuple[SupportFitCompetition, ...]
    boundary_use: OutputBoundaryUse
    enclosing_support_aperture_authorities: tuple[EnclosingSupportApertureAuthority, ...]
    state: EvidenceState
    failure: DetectionFailureFact | None
    photo_frame_scope_ids: tuple[str,...] = ()
    member_boundary_uses: tuple[OutputBoundaryUse,...] = ()

    def __post_init__(self) -> None:
        count = len(self.member_placement_ids)
        frame_mode=bool(self.photo_frame_scope_ids)
        mixed = bool(self.member_boundary_uses) and not frame_mode
        if (not self.placement_id or not (1 if frame_mode else 2) <= count <= MAX_CROSS_PAIRS
                or len(set(self.member_placement_ids)) != count
                or any(not isinstance(identity, str) or not identity for identity in self.member_placement_ids)
                or self.membership_coverage is not None and any(
                    not isinstance(item, MembershipProjectionCoverage) for item in self.membership_coverage)
                or len(self.aperture_aspect_ratio_authorities) != count
                or len(self.direct_role_aperture_domain_authorities) != count
                or not isinstance(self.boundary_use, OutputBoundaryUse)
                or len(self.enclosing_support_aperture_authorities) != count
                or len(self.enclosing_support_competitions) != (
                    self.member_boundary_uses.count(OutputBoundaryUse.APERTURE_PAIR) if mixed else
                    count if self.boundary_use == OutputBoundaryUse.APERTURE_PAIR and not frame_mode else 0)
                or mixed and (len(set(self.member_boundary_uses)) != 2 or len(self.enclosing_support_competitions) < 2)
                or self.member_boundary_uses and (len(self.member_boundary_uses)!=count
                    or any(not isinstance(use,OutputBoundaryUse) for use in self.member_boundary_uses)
                    or self.boundary_use!=(OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
                        if OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR in self.member_boundary_uses
                        else OutputBoundaryUse.APERTURE_PAIR))
                or frame_mode and (self.boundary_use!=OutputBoundaryUse.APERTURE_PAIR and not self.member_boundary_uses
                    or len(set(self.photo_frame_scope_ids))!=len(self.photo_frame_scope_ids)
                    or len(self.photo_frame_scope_ids)>count
                    or any(not isinstance(identity,str) or not identity for identity in self.photo_frame_scope_ids))
                or any(item.evaluated_candidate_count > 1 for item in self.enclosing_support_competitions)
                or self.state not in (EvidenceState.SUPPORTED, EvidenceState.CONTRADICTED, EvidenceState.UNAVAILABLE)
                or (self.state == EvidenceState.SUPPORTED) != (self.failure is None)
                or self.failure is not None and not isinstance(self.failure, DetectionFailureFact)):
            raise ValueError("common H authority lost its complete member proof")
        if self.state == EvidenceState.SUPPORTED and (
            self.membership_coverage is None
            or any(item.status == SupportFitStatus.BOUND_EXCEEDED or not mixed and (
                item.status != SupportFitStatus.UNRESOLVED or item.best is not None)
                for item in self.enclosing_support_competitions)
            or ((self.boundary_use == OutputBoundaryUse.APERTURE_PAIR or frame_mode or mixed)
                and any(item.blocks_cross_resolution for item in self.aperture_aspect_ratio_authorities))
            or any(item.state == EvidenceState.CONTRADICTED for item in self.enclosing_support_aperture_authorities)
            or any(item is not None and item.state != EvidenceState.SUPPORTED
                   for item in self.direct_role_aperture_domain_authorities)
        ):
            raise ValueError("common H authority does not cover all interpretations")


def _global_enclosing_indices(placements):
    """A separate suffix preserves both original aperture group maps."""
    uses = tuple(p.cross_fit.boundary_use for p in placements)
    if len(set(uses)) == 1:
        return ()
    first = uses.index(OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR)
    if first < 2 or any(use != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR for use in uses[first:]):
        raise ValueError("global common output cannot borrow mixed Frame boundary membership")
    return tuple(range(first, len(uses)))


def _mixed_enclosing_members(cross, aperture):
    # A direct pair can bound the whole carrier as well as the aperture.
    # Include every original support fit in that case. Conditional members
    # may enlarge the protected union, never supply either positive anchor.
    support = cross.enclosing_support_fits
    if (not cross.support_output_eligible or not support
            or len(aperture) + len(support) > MAX_CROSS_PAIRS
            or not any(not fit.conditional_family_ids for fit in aperture)
            or not any(not fit.conditional_family_ids for fit in support)
            or tuple(fit.direct_bindings for fit in support) != cross.support_pair_bindings):
        return ()
    pairs = {fit.direct_bindings for fit in aperture}
    if (not any(fit.direct_bindings in pairs for fit in support)
            or any(fit.conditional_family_ids and fit.direct_bindings not in pairs for fit in support)):
        return ()
    return support


def _covered_enclosures(competitions, supports):
    by_pair = {fit.direct_bindings: fit for fit in supports}
    if len(by_pair) != len(supports) or supports and not any(item.best is not None for item in competitions):
        return False
    for item in competitions:
        if (item.status == SupportFitStatus.UNRESOLVED and item.best is None
                and item.runner_up is None and not item.candidates):
            continue
        candidate = item.best
        if (item.status != SupportFitStatus.RESOLVED or candidate is None or item.candidates != (candidate,)
                or item.evaluated_candidate_count != 1):
            return False
        fit = by_pair.get((candidate.top_binding, candidate.bottom_binding))
        if (fit is None or fit.enclosing_support_pair != candidate.pair
                or fit.shared_trace_support_count != candidate.shared_trace_support_count
                or fit.independent_support_region_count != candidate.independent_support_region_count
                or fit.selected_direction != replace(candidate.selected_direction,
                    direction_id=fit.selected_direction.direction_id)
                or fit.longitudinal_projection_authority != replace(candidate.longitudinal_projection_authority,
                    authority_id=fit.longitudinal_projection_authority.authority_id)):
            return False
    return True


def assess_common_h_output_authority(
    common: CommonHOutput, *, phase: PhaseFitResult, cross: CrossFitCompetition,
    registration: CrossRegistrationWorkReceipt,
    membership_coverage: tuple[MembershipProjectionCoverage, ...] | None,
    cross_input: TemplateCrossInput,
) -> CommonHOutputAuthority:
    expected = common_h_fit_members(cross, registration)
    if (phase.status != PhaseFitStatus.RESOLVED or expected is None
            or tuple(p.cross_fit for p in common.placements) != expected[0]
            or common.group_member_indices != expected[1]
            or any(p.sequence_fit != phase.best for p in common.placements)):
        raise ValueError("common H authority changed its retained fits or fixed W")
    direct = phase.direct_role_binding_authority
    requires_domain = direct is not None and bool(direct.aperture_domain_required_role_indices)
    support_mode = common.placements[0].cross_fit.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
    uses = tuple(p.cross_fit.boundary_use for p in common.placements)
    enclosing = tuple(common.placements[i].cross_fit for i in common.enclosing_member_indices)
    centers = tuple(p.enclosing_support_aperture_authority for p in common.placements)
    if not all(common_member_center_authority_matches(p) for p in common.placements):
        raise ValueError("common H member center authority changed its physical support")
    aspects = tuple(reconcile_direct_aperture_height(
        cross.aperture_aspect_ratio_authority, placement.cross_fit.height_compatibility_px,
    ) if placement.cross_fit.boundary_use == OutputBoundaryUse.APERTURE_PAIR else
        cross_input.aperture_aspect_ratio_authority for placement in common.placements)
    domains = tuple(assess_direct_role_aperture_domain_authority(
        phase.best, placement.cross_fit, direct,
    ) if requires_domain else None for placement in common.placements)
    traces = cross_input.registered_trace_coordinates_px or tuple(sorted({
        trace for binding in (*cross_input.top_bindings, *cross_input.bottom_bindings)
        for trace in binding.trace_coordinates_px
    }))
    support = () if support_mode else tuple(fit_enclosing_support(
        template=cross_input.template, fixed_height=cross_input.fixed_height_px,
        canonical_height_px=cross_input.canonical_fixed_height_px,
        reference_trace_px=cross_input.lane_reference_trace_px,
        top_bindings=tuple(b for b in p.cross_fit.direct_bindings if b.role == BoundaryRole.TOP),
        bottom_bindings=tuple(b for b in p.cross_fit.direct_bindings if b.role == BoundaryRole.BOTTOM),
        registered_trace_coordinates_px=traces,
        longitudinal_support_domain_groups_px=cross_input.longitudinal_support_domain_groups_px,
        minimum_shared_trace_support=cross_input.minimum_shared_trace_support,
        maximum_evaluated_candidates=1,
    ) for p in common.placements if p.cross_fit.boundary_use == OutputBoundaryUse.APERTURE_PAIR)
    failure = None
    state = EvidenceState.SUPPORTED
    if membership_coverage is None:
        state = EvidenceState.UNAVAILABLE
        failure = failure_fact(GateGap.CROSS_AUTHORITY_UNAVAILABLE,
                               detail="an H membership interpretation is unsearched or absent from solver inputs")
    elif any(item.state == EvidenceState.CONTRADICTED for item in centers):
        state = EvidenceState.CONTRADICTED
        failure = failure_fact(GateGap.ENCLOSING_SUPPORT_APERTURE_CONFLICT)
    elif not support_mode and any(item.blocks_cross_resolution for item in aspects):
        state = EvidenceState.CONTRADICTED
        failure = failure_fact(GateGap.APERTURE_ASPECT_RATIO_DIRECT_CONFLICT)
    elif not _covered_enclosures(support, enclosing):
        state = EvidenceState.UNAVAILABLE
        failure = failure_fact(GateGap.CROSS_AUTHORITY_UNAVAILABLE,
                               detail="common aperture output does not cover an enclosing-support interpretation")
    else:
        unsupported = next((item for item in domains if item is not None and item.state != EvidenceState.SUPPORTED), None)
        if unsupported is not None:
            state = unsupported.state
            failure = failure_fact(
                GateGap.DIRECT_ROLE_APERTURE_DOMAIN_CONFLICT if state == EvidenceState.CONTRADICTED
                else GateGap.DIRECT_ROLE_APERTURE_DOMAIN_UNAVAILABLE,
                detail=unsupported.reason,
            )
    return CommonHOutputAuthority(
        common.placement_id, tuple(p.placement_id for p in common.placements), membership_coverage,
        aspects, domains, support, OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR if enclosing else uses[0],
        centers, state, failure, member_boundary_uses=uses if enclosing else (),
    )


def common_h_fit_members(
    cross: CrossFitCompetition, registration: CrossRegistrationWorkReceipt,
) -> tuple[tuple[CrossFit, ...], tuple[tuple[int, ...], tuple[int, ...]]] | None:
    """Retain all groups or none; a display winner cannot define this set."""
    if (cross.status != CrossFitStatus.UNRESOLVED
            or not local_cross_refinements_closed(registration)
            or registration.membership is None
            or registration.membership.state != MembershipState.COMPLETE):
        return None
    cross.receipt.validate_bounds()
    enclosing_members = complete_enclosing_output_members(cross)
    if enclosing_members is not None:
        return enclosing_members, (tuple(range(len(enclosing_members))), ())
    if (cross.failure_kind != CrossFailureKind.NON_EQUIVALENT_FITS
            or cross.aperture_aspect_ratio_authority.blocks_cross_resolution):
        return None
    views = (cross.fit_groups, cross.conditional_fit_groups)
    members: list[CrossFit] = []
    indices: dict[CrossFit, int] = {}
    mapping = []
    for view in views:
        view_indices = []
        for group in view:
            fit = group.fit
            if (not group.independently_supported or not fit.direct_pair
                    or fit.height_compatibility_px is None
                    or fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                    or fit.selected_direction is None
                    or fit.line_projection_basis != CrossLineProjectionBasis.COMPLETE_PHYSICAL_DIRECTION
                    or fit.height_projection_basis != CrossHeightProjectionBasis.COMPLETE_PHYSICAL_INTERVAL
                    or fit.longitudinal_projection_authority.state != EvidenceState.SUPPORTED
                    or any(not b.has_aperture_role_authority or not b.has_independent_spatial_support for b in fit.direct_bindings)):
                return None
            if fit not in indices:
                indices[fit] = len(members)
                members.append(fit)
            view_indices.append(indices[fit])
        mapping.append(tuple(view_indices))
    if not 1 < len(members) <= MAX_CROSS_PAIRS:
        return None
    return (*members, *_mixed_enclosing_members(cross, members)), (mapping[0], mapping[1])


def materialize_common_h_output(
    placements: tuple[FormatPlacement, ...],
    group_member_indices: tuple[tuple[int, ...], tuple[int, ...]],
    *, lane: SourceLaneEvidence, layout: str,
    reusable: tuple[tuple[FormatPlacement, tuple[OutputFootprint, ...]], ...] = (), capture_projections=None,
) -> CommonHOutput:
    """Compose no candidates and read no pixels; share existing native outputs."""
    if not 1 < len(placements) <= MAX_CROSS_PAIRS:
        raise ValueError("common H materialization requires a bounded complete set")
    enclosing_indices = _global_enclosing_indices(placements)
    support_mode = bool(enclosing_indices) or placements[0].cross_fit.boundary_use == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
    if support_mode:
        placements = tuple(replace(p, enclosing_support_aperture_authority=common_member_center_authority(p.cross_fit))
                           for p in placements)
    cached = {} if support_mode else {p.placement_id: (p, outputs) for p, outputs in reusable}
    member_projections = []
    native = []
    reused = projections = evaluations = common_evaluations = 0
    outputs = ()
    failure = None
    try:
        for placement in placements:
            prior = cached.get(placement.placement_id)
            if prior is not None:
                if prior[0] != placement or len(prior[1]) != placement.output_slot_count:
                    raise ValueError("common H reuse changed a native placement or omitted a slot")
                native.append(prior[1])
                reused += 1
                continue
            projections += 1
            projection = project_format_placement(placement)
            member_projections.append(projection)
            member_outputs = []
            for ordinal in range(1, placement.output_slot_count + 1):
                evaluations += 1
                member_outputs.append(output_footprint_from_template_placement(
                    placement, projection, lane=lane, lane_ordinal=ordinal, layout=layout))
            native.append(tuple(member_outputs))
        common_outputs = []
        for i in range(placements[0].output_slot_count):
            common_evaluations += 1
            common_outputs.append(common_h_output_footprint(placements, tuple(member[i] for member in native),
                projections=tuple(member_projections) if support_mode else ()))
        outputs = tuple(common_outputs)
        if (support_mode and not enclosing_indices and capture_projections is not None
                and any(not output.budget_supported for output in outputs)):
            capture_projections(tuple(member_projections))
    except ValueError as error:
        failure = failure_fact(GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE, detail=str(error))
    return CommonHOutput(
        placement_id=run_local_id("common-h-output", tuple(p.placement_id for p in placements)),
        placements=placements, group_member_indices=group_member_indices, enclosing_member_indices=enclosing_indices,
        output_footprints=outputs, failure=failure,
        work=CommonHOutputWork(len(placements), reused, projections, evaluations,
                              common_evaluations, len(placements) * common_evaluations),
    )
