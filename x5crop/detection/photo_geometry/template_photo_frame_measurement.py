"""Read-only views of original Cross queries inside qualified Frame domains.

The parent owns every pixel, normalization and peak identity. A view only
changes the trace lattice on which the existing tracker and fitter measure
spatial support. It is not a new pixel query or source-wide observation.
"""

from __future__ import annotations

from dataclasses import InitVar, dataclass, replace
from functools import cached_property

from ...domain import EvidenceState, WorkspaceExtent
from .measurement_model import PhotoBoundaryMeasurementQuery, PhotoBoundaryMeasurementSet
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC, QueryPurpose
from .native_background_texture import validate_native_background_textures
from .physical_identity import physical_fact_id
from .template_photo_frame_support import PhotoFrameDomain
from .template_lattice_photo_domain import LatticePhotoFrameDomain, PhotoFrameSpatialDomainBasis


PHOTO_FRAME_SCOPE_ID_PREFIX='native-photo-frame-cross-scope'
LATTICE_PHOTO_FRAME_SCOPE_ID_PREFIX='direct-lattice-photo-frame-cross-scope'
ORDERED_PHOTO_FRAME_SCOPE_ID_PREFIX='ordered-native-photo-frame-cross-scope'
CALIBRATED_GRID_PHOTO_FRAME_SCOPE_ID_PREFIX='calibrated-grid-photo-frame-cross-scope'
PhotoFrameDomainProof=PhotoFrameDomain | LatticePhotoFrameDomain
_DOMAIN_TYPES=(PhotoFrameDomain,LatticePhotoFrameDomain)


def _lattice_identity(domain):
    if not isinstance(domain,LatticePhotoFrameDomain):
        return ()
    original=domain.lattice_input
    identity = (original.basis.value, original.fit.template.template_id,
        original.lattice_authority, original.direct_role_authority,
        original.role_intervals_px, domain.projected_boundaries_px)
    if original.basis == PhotoFrameSpatialDomainBasis.CALIBRATED_NOMINAL_GRID:
        identity += (original.fit.calibrated_nominal_grid_fit_state,
                     original.nominal_grid_evidence, original.phase_status)
    return identity


def _domain_scope_prefix(domain):
    if not isinstance(domain, LatticePhotoFrameDomain):
        return PHOTO_FRAME_SCOPE_ID_PREFIX
    if domain.lattice_input.basis == PhotoFrameSpatialDomainBasis.CALIBRATED_NOMINAL_GRID:
        return CALIBRATED_GRID_PHOTO_FRAME_SCOPE_ID_PREFIX
    return (ORDERED_PHOTO_FRAME_SCOPE_ID_PREFIX
            if domain.lattice_input.basis == PhotoFrameSpatialDomainBasis.ORDERED_NATIVE_BOUNDARIES
            else LATTICE_PHOTO_FRAME_SCOPE_ID_PREFIX)


def _scope_identity_key(domain,top_query,bottom_query,traces):
    width=domain.source_width_authority
    return (domain.source_extent,domain.width_axis.value,domain.direction,domain.role_observation_ids,
        domain.phase_anchor_observation_ids,domain.integer_slot_offset,domain.frame_ordinal,
        top_query,bottom_query,traces,None if width is None else (width.authority_id,width.width_px),
        domain.projected_boundaries_px,*_lattice_identity(domain))


def _trace_indices(query, domain):
    interior = domain.common_interior_px
    if interior is None:
        return ()
    radius = PHOTO_BOUNDARY_MEASUREMENT_SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)
    return tuple(index for index, trace in enumerate(query.trace_positions_px)
                 if trace-radius >= interior.minimum and trace+radius <= interior.maximum)


@dataclass(frozen=True, slots=True)
class _ValidatedFrameTextureParent:
    measurement: PhotoBoundaryMeasurementSet
    source_extent: WorkspaceExtent

    def __post_init__(self):
        validate_native_background_textures(self.measurement, self.source_extent,
                                            PHOTO_BOUNDARY_MEASUREMENT_SPEC)


@dataclass(frozen=True)
class PhotoFrameMeasurementView:
    """All original peaks on all registered traces wholly inside one Frame.

    ``coverage`` deliberately remains the parent's actual receipt; it is
    consumed only for its completion state by the tracker/fitter. The view
    must never be serialized as a ``PhotoBoundaryMeasurementSet`` or charged
    as another executed query. Original trace ordinals remain provenance;
    spatial support is recomputed from trace coordinates on the view lattice.
    """

    parent: PhotoBoundaryMeasurementSet
    domain: PhotoFrameDomainProof
    _validated_texture: InitVar[_ValidatedFrameTextureParent | None] = None

    def __post_init__(self, _validated_texture):
        if (not isinstance(self.parent, PhotoBoundaryMeasurementSet)
                or not isinstance(self.domain, _DOMAIN_TYPES)):
            raise TypeError('Frame measurement view requires its complete original query and qualified domain')
        query, coverage = self.parent.query, self.parent.coverage
        height_axis = BoundaryAxis.Y if self.domain.width_axis == BoundaryAxis.X else BoundaryAxis.X
        if (query.purpose not in (QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR)
                or query.boundary_axis != height_axis
                or self.parent.state != EvidenceState.SUPPORTED or not coverage.complete
                or coverage.query_id != query.query_id
                or coverage.registered_trace_count != len(query.trace_positions_px)
                or self.parent.cross_height_transitions or self.parent.broad_material_transitions
                or self.parent.coarse_aggregate is not None
                or self.domain.common_interior_px is None):
            raise ValueError('Frame measurement view lost a complete original Cross query')
        if _validated_texture is None:
            _ValidatedFrameTextureParent(self.parent, self.domain.source_extent)
        elif (not isinstance(_validated_texture, _ValidatedFrameTextureParent)
                or _validated_texture.measurement is not self.parent
                or _validated_texture.source_extent != self.domain.source_extent):
            raise ValueError('Frame measurement view borrowed another original texture check')
        if len(self.trace_indices) < 2:
            raise ValueError('Frame measurement view lacks two original registered traces')

    @cached_property
    def trace_indices(self):
        return _trace_indices(self.parent.query, self.domain)

    @cached_property
    def query(self):
        """Computational lattice view; its query identity still names parent."""
        original = self.parent.query
        return replace(original,
            trace_positions_px=tuple(original.trace_positions_px[index] for index in self.trace_indices),
            search_intervals_px=tuple(original.search_intervals_px[index] for index in self.trace_indices),
            transition_ownership_intervals_px=tuple(
                original.transition_ownership_intervals_px[index] for index in self.trace_indices),
            expected_support_px=self.domain.common_interior_px.width)

    @cached_property
    def transitions(self):
        traces = frozenset(self.query.trace_positions_px)
        return tuple(point for point in self.parent.transitions if point.trace_coordinate_px in traces)

    @cached_property
    def peak_trace_sources(self):
        traces = frozenset(self.query.trace_positions_px)
        return tuple(source for source in self.parent.peak_trace_sources if source.trace_coordinate_px in traces)

    @cached_property
    def peak_source_groups(self):
        traces = frozenset(self.query.trace_positions_px)
        return tuple(group for group in self.parent.peak_source_groups
                     if group.source.trace_coordinate_px in traces)

    @property
    def state(self):
        return self.parent.state

    @property
    def coverage(self):
        return self.parent.coverage

    @cached_property
    def scope_id(self):
        domain = self.domain
        width = domain.source_width_authority
        prefix=(_domain_scope_prefix(domain).replace('-cross-scope', '-measurement'))
        return physical_fact_id(prefix, self.parent.query.query_id,
            domain.source_extent, domain.width_axis.value, domain.direction,
            domain.role_observation_ids, domain.phase_anchor_observation_ids,
            domain.integer_slot_offset, domain.frame_ordinal,
            None if width is None else (width.authority_id, width.width_px),
            self.query.trace_positions_px,*_lattice_identity(domain))

    @property
    def additional_pixel_query_count(self):
        return 0


def photo_frame_measurement_views(top_measurement, bottom_measurement, domains):
    """Build the complete requested collection or expose no local prefix."""
    if not domains:
        return ()
    if any(not isinstance(domain, _DOMAIN_TYPES) for domain in domains):
        raise TypeError('Frame measurement collection requires typed qualified domains')
    first = domains[0]
    count = len(first.role_observation_ids)//2
    if (len(domains) != count
            or tuple(domain.frame_ordinal for domain in domains) != tuple(range(1, count+1))
            or any(type(domain) is not type(first) for domain in domains)
            or isinstance(first,LatticePhotoFrameDomain)
                and any(domain.lattice_input!=first.lattice_input for domain in domains)
            or any((domain.source_extent, domain.width_axis, domain.direction,
                    domain.role_observation_ids, domain.phase_anchor_observation_ids,
                    domain.integer_slot_offset)
                   != (first.source_extent, first.width_axis, first.direction,
                       first.role_observation_ids, first.phase_anchor_observation_ids,
                       first.integer_slot_offset) for domain in domains)
            or top_measurement.query.purpose != QueryPurpose.TOP_CORRIDOR
            or bottom_measurement.query.purpose != QueryPurpose.BOTTOM_CORRIDOR):
        raise ValueError('Frame measurement collection omitted or borrowed a requested Frame')
    ordered = domains if first.direction > 0 else tuple(reversed(domains))
    interiors = tuple(domain.common_interior_px for domain in ordered)
    if (any(interior is None for interior in interiors)
            or any(left.maximum >= right.minimum for left,right in zip(interiors,interiors[1:]))
            or any(parent.state != EvidenceState.SUPPORTED or not parent.coverage.complete
                   for parent in (top_measurement,bottom_measurement))
            or any(len(_trace_indices(parent.query,domain)) < 2
                   for parent in (top_measurement,bottom_measurement) for domain in domains)):
        return ()
    # Each parent contains the full original lattice, including textures
    # outside any one Frame. All views share the two complete checks.
    top_texture = _ValidatedFrameTextureParent(top_measurement, first.source_extent)
    bottom_texture = _ValidatedFrameTextureParent(bottom_measurement, first.source_extent)
    return tuple((PhotoFrameMeasurementView(top_measurement, domain, top_texture),
                  PhotoFrameMeasurementView(bottom_measurement, domain, bottom_texture)) for domain in domains)


@dataclass(frozen=True)
class PhotoFrameMeasurementScope:
    """Explicit coordinate/support scope; never a replacement source count."""

    scope_id: str
    domain: PhotoFrameDomainProof
    original_top_query: PhotoBoundaryMeasurementQuery
    original_bottom_query: PhotoBoundaryMeasurementQuery
    registered_trace_coordinates_px: tuple[int, ...]

    @cached_property
    def identity_key(self):
        return _scope_identity_key(self.domain,self.original_top_query,self.original_bottom_query,
                                   self.registered_trace_coordinates_px)

    @property
    def identity_prefix(self):
        return _domain_scope_prefix(self.domain)

    def __post_init__(self):
        if (not isinstance(self.scope_id,str) or not self.scope_id
                or not isinstance(self.domain,_DOMAIN_TYPES)
                or not isinstance(self.original_top_query,PhotoBoundaryMeasurementQuery)
                or not isinstance(self.original_bottom_query,PhotoBoundaryMeasurementQuery)
                or self.original_top_query.purpose != QueryPurpose.TOP_CORRIDOR
                or self.original_bottom_query.purpose != QueryPurpose.BOTTOM_CORRIDOR
                or self.original_top_query.query_id == self.original_bottom_query.query_id
                or self.original_top_query.boundary_axis != self.original_bottom_query.boundary_axis
                or self.original_top_query.boundary_axis == self.domain.width_axis
                or self.domain.common_interior_px is None):
            raise ValueError('Frame measurement scope lost its original queries or native domain')
        lattices=tuple(tuple(query.trace_positions_px[index] for index in _trace_indices(query,self.domain))
            for query in (self.original_top_query,self.original_bottom_query))
        if len(lattices[0]) < 2 or lattices[0] != lattices[1] or self.registered_trace_coordinates_px != lattices[0]:
            raise ValueError('Frame measurement scope changed its complete two-sided registered lattice')

    @classmethod
    def from_views(cls,top,bottom):
        if (not isinstance(top,PhotoFrameMeasurementView) or not isinstance(bottom,PhotoFrameMeasurementView)
                or top.domain != bottom.domain):
            raise ValueError('Frame measurement scope borrowed another photo view')
        prefix=_domain_scope_prefix(top.domain)
        return cls(physical_fact_id(prefix,
            *_scope_identity_key(top.domain,top.parent.query,bottom.parent.query,top.query.trace_positions_px)),
            top.domain,top.parent.query,bottom.parent.query,top.query.trace_positions_px)
