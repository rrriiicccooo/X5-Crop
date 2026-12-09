"""Scoped reuse of the existing Cross tracker, fitter and family owner."""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass, replace

from ...domain import ObservationId
from ...run_local_identity import source_identity_scope
from .model import BoundaryAxis, BoundaryRole
from .profile_adapters import cross_profile_from_regions
from .observation_types import BasicAxisProfile
from .template_photo_frame_measurement import PhotoFrameMeasurementScope, PhotoFrameMeasurementView
from .template_registration import (
    RegisteredCrossEvidence, register_cross_evidence, register_cross_membership, cross_registration_retained_byte_bound,
)
from .template_photo_frame_resources import PhotoFrameMembershipAdmission, photo_frame_membership_resource_bounds
from .template_family_membership import NativeMembershipFitPrefix
from .template_measurement_plan_model import MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES
from .transition_tracking import track_side_transition_regions
from .photo_frame_polarity_tracking import add_photo_frame_polarity_regions, photo_frame_tracking_work_bound
from .native_photo_peak_association import (
    NativePhotoPeakAssociation, add_native_photo_peak_regions, native_photo_peak_paths_registered,
    validate_native_photo_peak_coverage_retention,
    native_photo_peak_origins_complete,
)


def namespace_frame_registration(registered,scope,raw_transition_ids):
    """Rename every derived identity, preserving every original raw identity.

    Temporary fitting uses a separate allocator. The explicit scope prefix
    prevents both global collisions and consumption of later canonical IDs.
    Family membership, failed unions and all numerical receipts stay intact.
    """
    if not isinstance(registered,RegisteredCrossEvidence) or not isinstance(scope,PhotoFrameMeasurementScope):
        raise TypeError('Frame registration requires its typed scope and original registration')
    if any(binding.measurement_scope_id is not None
           for binding in (*registered.top_bindings,*registered.bottom_bindings)):
        raise ValueError('Frame registration was already scoped')
    raw=frozenset(raw_transition_ids)
    identities=set()
    def collect(value):
        if isinstance(value,ObservationId):
            if value not in raw:
                identities.add(value)
        elif is_dataclass(value):
            for field in fields(value):
                if field.init and not field.name.startswith('_'):
                    collect(getattr(value,field.name))
        elif isinstance(value,tuple):
            for item in value: collect(item)
    collect(registered)
    observation_map={identity:ObservationId(f'photo-frame-observation:{scope.scope_id}:{identity}')
                     for identity in identities}
    string_map={family.family_id:f'photo-frame-family:{scope.scope_id}:{family.family_id}'
                for family in registered.family_resolutions}
    string_map.update({item.competition_id:f'photo-frame-anchor-competition:{scope.scope_id}:{item.competition_id}'
                       for item in registered.anchor_competitions})
    string_map.update({binding.run_id:f'photo-frame-run:{scope.scope_id}:{binding.run_id}'
                       for binding in (*registered.top_bindings,*registered.bottom_bindings)})
    memo={}
    def scoped(value):
        if isinstance(value,ObservationId): return observation_map.get(value,value)
        if isinstance(value,str): return string_map.get(value,value)
        if not is_dataclass(value) and not isinstance(value,tuple): return value
        key=id(value)
        if key in memo: return memo[key]
        if isinstance(value,tuple):
            items=tuple(scoped(item) for item in value)
            result=value if all(a is b for a,b in zip(items,value,strict=True)) else items
        else:
            updates={field.name:scoped(getattr(value,field.name)) for field in fields(value)
                     if field.init and not field.name.startswith('_')}
            result=(value if all(item is getattr(value,name) for name,item in updates.items())
                    else replace(value,**updates))
        memo[key]=result
        return result
    renamed=scoped(registered)
    return replace(renamed,
        top_bindings=tuple(replace(binding,measurement_scope_id=scope.scope_id) for binding in renamed.top_bindings),
        bottom_bindings=tuple(replace(binding,measurement_scope_id=scope.scope_id) for binding in renamed.bottom_bindings))


@dataclass(frozen=True)
class PhotoFrameCrossRegistration:
    scope: PhotoFrameMeasurementScope
    registered: RegisteredCrossEvidence
    original_transition_ids: tuple[ObservationId,...]
    tracking_work_bound: int
    peak_associations: tuple[NativePhotoPeakAssociation, ...] = ()
    membership_admission: PhotoFrameMembershipAdmission | None = None
    _retained_size_bound = 0
    _precoherent_retained_size_bound = 0

    @property
    def retained_byte_bound(self):
        return self._retained_size_bound

    @property
    def precoherent_retained_byte_bound(self):
        """The actual returned body before the later coherent batch ran."""
        return self._precoherent_retained_size_bound

    @property
    def peak_associations_complete(self):
        return len(self.peak_associations) == 2 and native_photo_peak_paths_registered(
            self.peak_associations, self.registered)

    def __post_init__(self):
        if (not isinstance(self.scope,PhotoFrameMeasurementScope)
                or not isinstance(self.registered,RegisteredCrossEvidence)
                or any(binding.measurement_scope_id != self.scope.scope_id
                       for binding in (*self.registered.top_bindings,*self.registered.bottom_bindings))
                or tuple(sorted(set(self.original_transition_ids),key=str)) != self.original_transition_ids
                or type(self.tracking_work_bound) is not int or self.tracking_work_bound < 0
                or not isinstance(self.peak_associations, tuple)
                or self.peak_associations and len(self.peak_associations) != 2
                or any(not isinstance(item, NativePhotoPeakAssociation) for item in self.peak_associations)):
            raise ValueError('Frame registration lost its complete raw view or scope')
        available=frozenset(self.original_transition_ids)
        if any(identity not in available for observation in self.registered.observations
               for identity in observation.transition_ids):
            raise ValueError('Frame registration borrowed a raw peak outside its native view')
        if any(not set(item.result.input_transition_ids).issubset(available)
               or item.result.queried_traces != self.scope.registered_trace_coordinates_px
               or item.result.reference_trace_px != self.scope.domain.common_interior_px.center
               for item in self.peak_associations):
            raise ValueError('Frame peak association changed its original raw view or reference')
        validate_native_photo_peak_coverage_retention(self.peak_associations, self.registered)
        if self.registered.native_path_fits:
            if len(self.peak_associations) != 2 or not all(item.complete for item in self.peak_associations):
                raise ValueError('native path fits require the complete original Frame associations')
            for fit in self.registered.native_path_fits:
                association = self.peak_associations[0 if fit.role == BoundaryRole.TOP else 1]
                if (fit.path_index not in association.eligible_path_indices
                        or tuple(sorted(association.result.paths[fit.path_index], key=str)) != fit.transition_ids):
                    raise ValueError('native path fit borrowed another Frame or role')
        if self.membership_admission is not None:
            if (not isinstance(self.membership_admission,PhotoFrameMembershipAdmission)
                    or self.membership_admission.scope_id!=self.scope.scope_id):
                raise ValueError('Frame membership admission borrowed another measurement scope')
            self.membership_admission.validate_registration(
                self.registered,len(self.original_transition_ids),len(self.scope.registered_trace_coordinates_px))
            prefix=self.membership_admission.native_fit_prefix
            if prefix is not None and prefix.frame_ordinal!=self.scope.domain.frame_ordinal:
                raise ValueError('Frame membership fit credit borrowed another photo ordinal')
        retained=_returned_registration_retained_byte_bound(self)
        coherent=self.registered.coherent_role_work
        object.__setattr__(self,'_retained_size_bound',retained)
        object.__setattr__(self,'_precoherent_retained_size_bound',retained
                           -(0 if coherent is None else coherent.retained_byte_bound))


@dataclass(frozen=True)
class PreparedPhotoFrameCrossMeasurements:
    scope: PhotoFrameMeasurementScope
    top: PhotoFrameMeasurementView
    bottom: PhotoFrameMeasurementView
    profile: BasicAxisProfile
    tracking_work_bound: int
    peak_associations: tuple[NativePhotoPeakAssociation, ...]


def _returned_registration_retained_byte_bound(registration):
    """Returned metadata after the prepared profiles and fit scratch expire.

    Original measurement/query bodies and peak associations have source/batch
    owners. Keep every returned Cross body, membership result and coherent
    proof; the pre-fit worst-case provenance reservation is not an allocation.
    """
    if not isinstance(registration,PhotoFrameCrossRegistration):
        raise TypeError('Frame retained storage requires the actual returned registration')
    registered=registration.registered
    membership=registered.membership_receipt
    coherent=registered.coherent_role_work
    # Cross bindings already own every immutable witness body. The coherent
    # receipt's returned bound includes those same witnesses, so only its
    # remaining metadata is additional storage in this returned Frame.
    coherent_metadata=0
    if coherent is not None:
        witnesses=sum(binding.coherent_role_support.retained_byte_bound
            for binding in (*registered.top_bindings,*registered.bottom_bindings)
            if binding.coherent_role_support is not None)
        coherent_metadata=coherent.retained_byte_bound-witnesses
        if (coherent_metadata<0 or not coherent.bound_exceeded
                and coherent_metadata!=2048+128*len(coherent.input_observation_ids)):
            raise ValueError('Frame coherent storage lost its complete witness or receipt metadata')
    return (16384+64*len(registration.original_transition_ids)
            +16*len(registration.scope.registered_trace_coordinates_px)
            +cross_registration_retained_byte_bound(registered)
            +(0 if membership is None else sum(scope.retained_bytes for scope in membership.scopes))
            +coherent_metadata)


def prepare_photo_frame_cross_measurements(top,bottom):
    """Track the whole batch before admitting any additional numerical fits."""
    if not isinstance(top,PhotoFrameMeasurementView) or not isinstance(bottom,PhotoFrameMeasurementView):
        raise TypeError('Frame Cross registration requires complete original measurement views')
    scope=PhotoFrameMeasurementScope.from_views(top,bottom)
    reference=scope.domain.common_interior_px.center
    width_axis=scope.domain.width_axis
    source_extent=scope.domain.source_extent
    tracking_bound=sum(photo_frame_tracking_work_bound(len(view.transitions), len(view.query.trace_positions_px))
                       for view in (top,bottom))
    with source_identity_scope():
        regions=tuple(add_photo_frame_polarity_regions(view,
            track_side_transition_regions((view,),reference_trace_px=reference,
                boundary_axis_scale_px_per_mm=view.query.boundary_axis_scale_px_per_mm,
                minimum_independent_support_regions=1),reference_trace_px=reference)
            for view in (top,bottom))
        recovered=tuple(add_native_photo_peak_regions(view, original, reference_trace_px=reference)
                        for view, original in zip((top,bottom), regions, strict=True))
        regions=tuple(item[0] for item in recovered)
        associations=tuple(item[1] for item in recovered)
        raw={str(point.transition_id):point for view in (top,bottom) for point in view.transitions}
        profile=cross_profile_from_regions(*regions,
            coordinate_count=source_extent.height if width_axis == BoundaryAxis.X else source_extent.width,
            transition_by_id=raw)
    return PreparedPhotoFrameCrossMeasurements(scope,top,bottom,profile,tracking_bound,associations)


def register_prepared_photo_frame_cross(prepared,*,maximum_runs_per_role,
        maximum_membership_visits,initial_retained_scope_prefix_bytes=0,
        maximum_membership_temporary_bytes=None,maximum_membership_metadata_visits=None,
        native_fit_prefix=None):
    if not isinstance(prepared,PreparedPhotoFrameCrossMeasurements):
        raise TypeError('Frame Cross registration lost its admitted complete tracking plan')
    if any(not item.complete for item in prepared.peak_associations):
        raise ValueError('Frame Cross registration cannot consume incomplete native peak association')
    scope,top,bottom=prepared.scope,prepared.top,prepared.bottom
    if native_fit_prefix is not None and (
            not isinstance(native_fit_prefix,NativeMembershipFitPrefix)
            or native_fit_prefix.scope_id!=scope.scope_id
            or native_fit_prefix.frame_ordinal!=scope.domain.frame_ordinal):
        raise ValueError('Frame membership fit credit lost its original photo scope')
    pixels=scope.domain.source_extent.width*scope.domain.source_extent.height
    if maximum_membership_temporary_bytes is None:
        maximum_membership_temporary_bytes=10*pixels+MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES
    if maximum_membership_metadata_visits is None:
        maximum_membership_metadata_visits=128*pixels
    coverage_parents = (prepared.peak_associations if all(native_photo_peak_origins_complete(view.parent)
        for view in (top,bottom)) else ())
    with source_identity_scope():
        registered=register_cross_evidence(profile=prepared.profile,top_measurement=top,bottom_measurement=bottom,
            width_axis=scope.domain.width_axis,height_axis=top.query.boundary_axis,
            height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
            lane_reference_trace_px=scope.domain.common_interior_px.center,
            maximum_runs_per_role=maximum_runs_per_role,maximum_membership_visits=maximum_membership_visits,
            initial_retained_scope_prefix_bytes=initial_retained_scope_prefix_bytes,photo_frame_scope=scope,
            defer_membership=True,native_peak_associations=coverage_parents)
        admission=None
        if (registered.registered_top_run_count<=maximum_runs_per_role
                and registered.registered_bottom_run_count<=maximum_runs_per_role):
            scope_bytes,family_bytes,borrowed_body,metadata=photo_frame_membership_resource_bounds(
                registered,len(top.transitions)+len(bottom.transitions),
                len(scope.registered_trace_coordinates_px),maximum_membership_visits,
                native_fit_prefix=native_fit_prefix)
            admission=PhotoFrameMembershipAdmission(scope.scope_id,maximum_membership_visits,
                initial_retained_scope_prefix_bytes,scope_bytes,family_bytes,borrowed_body,metadata,
                maximum_membership_temporary_bytes,maximum_membership_metadata_visits,native_fit_prefix)
            if admission.admitted:
                registered=register_cross_membership(registered,top_measurement=top,bottom_measurement=bottom,
                    width_axis=scope.domain.width_axis,height_axis=top.query.boundary_axis,
                    height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
                    lane_reference_trace_px=scope.domain.common_interior_px.center,
                    maximum_runs_per_role=maximum_runs_per_role,maximum_membership_visits=maximum_membership_visits,
                    initial_retained_scope_prefix_bytes=initial_retained_scope_prefix_bytes,
                    photo_frame_scope=scope,native_fit_prefix=native_fit_prefix)
    raw_ids=tuple(sorted((point.transition_id for view in (top,bottom) for point in view.transitions),key=str))
    return PhotoFrameCrossRegistration(scope,namespace_frame_registration(registered,scope,raw_ids),
                                       raw_ids,prepared.tracking_work_bound,prepared.peak_associations,admission)


def register_photo_frame_cross(top,bottom,*,maximum_runs_per_role,
        maximum_membership_visits,initial_retained_scope_prefix_bytes=0,
        maximum_membership_temporary_bytes=None,maximum_membership_metadata_visits=None,
        native_fit_prefix=None):
    """Refit the complete original view; caller admits the whole collection."""
    return register_prepared_photo_frame_cross(prepare_photo_frame_cross_measurements(top,bottom),
        maximum_runs_per_role=maximum_runs_per_role,maximum_membership_visits=maximum_membership_visits,
        initial_retained_scope_prefix_bytes=initial_retained_scope_prefix_bytes,
        maximum_membership_temporary_bytes=maximum_membership_temporary_bytes,
        maximum_membership_metadata_visits=maximum_membership_metadata_visits,
        native_fit_prefix=native_fit_prefix)
