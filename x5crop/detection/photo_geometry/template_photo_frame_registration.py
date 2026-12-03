"""Scoped reuse of the existing Cross tracker, fitter and family owner."""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass, replace

from ...domain import ObservationId
from ...run_local_identity import source_identity_scope
from .model import BoundaryAxis
from .profile_adapters import cross_profile_from_regions
from .observation_types import BasicAxisProfile
from .template_photo_frame_measurement import PhotoFrameMeasurementScope, PhotoFrameMeasurementView
from .template_registration import RegisteredCrossEvidence, register_cross_evidence
from .transition_tracking import track_side_transition_regions
from .photo_frame_polarity_tracking import add_photo_frame_polarity_regions, photo_frame_tracking_work_bound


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

    def __post_init__(self):
        if (not isinstance(self.scope,PhotoFrameMeasurementScope)
                or not isinstance(self.registered,RegisteredCrossEvidence)
                or any(binding.measurement_scope_id != self.scope.scope_id
                       for binding in (*self.registered.top_bindings,*self.registered.bottom_bindings))
                or tuple(sorted(set(self.original_transition_ids),key=str)) != self.original_transition_ids
                or type(self.tracking_work_bound) is not int or self.tracking_work_bound < 0):
            raise ValueError('Frame registration lost its complete raw view or scope')
        available=frozenset(self.original_transition_ids)
        if any(identity not in available for observation in self.registered.observations
               for identity in observation.transition_ids):
            raise ValueError('Frame registration borrowed a raw peak outside its native view')


@dataclass(frozen=True)
class PreparedPhotoFrameCrossMeasurements:
    scope: PhotoFrameMeasurementScope
    top: PhotoFrameMeasurementView
    bottom: PhotoFrameMeasurementView
    profile: BasicAxisProfile
    tracking_work_bound: int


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
        raw={str(point.transition_id):point for view in (top,bottom) for point in view.transitions}
        profile=cross_profile_from_regions(*regions,
            coordinate_count=source_extent.height if width_axis == BoundaryAxis.X else source_extent.width,
            transition_by_id=raw)
    return PreparedPhotoFrameCrossMeasurements(scope,top,bottom,profile,tracking_bound)


def register_prepared_photo_frame_cross(prepared,*,maximum_runs_per_role,
        maximum_membership_visits,initial_retained_scope_prefix_bytes=0):
    if not isinstance(prepared,PreparedPhotoFrameCrossMeasurements):
        raise TypeError('Frame Cross registration lost its admitted complete tracking plan')
    scope,top,bottom=prepared.scope,prepared.top,prepared.bottom
    with source_identity_scope():
        registered=register_cross_evidence(profile=prepared.profile,top_measurement=top,bottom_measurement=bottom,
            width_axis=scope.domain.width_axis,height_axis=top.query.boundary_axis,
            height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
            lane_reference_trace_px=scope.domain.common_interior_px.center,
            maximum_runs_per_role=maximum_runs_per_role,maximum_membership_visits=maximum_membership_visits,
            initial_retained_scope_prefix_bytes=initial_retained_scope_prefix_bytes)
    raw_ids=tuple(sorted((point.transition_id for view in (top,bottom) for point in view.transitions),key=str))
    return PhotoFrameCrossRegistration(scope,namespace_frame_registration(registered,scope,raw_ids),
                                       raw_ids,prepared.tracking_work_bound)


def register_photo_frame_cross(top,bottom,*,maximum_runs_per_role,
        maximum_membership_visits,initial_retained_scope_prefix_bytes=0):
    """Refit the complete original view; caller admits the whole collection."""
    return register_prepared_photo_frame_cross(prepare_photo_frame_cross_measurements(top,bottom),
        maximum_runs_per_role=maximum_runs_per_role,maximum_membership_visits=maximum_membership_visits,
        initial_retained_scope_prefix_bytes=initial_retained_scope_prefix_bytes)
