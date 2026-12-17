"""Independent Frame metrology for a common output size, never a physical cut.

Only complete, uniquely resolved native aperture pairs donate a representative.
Every other interpretation remains an output obligation in its original source
state.  The measured axis below sizes a window; it is not a placement source.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryRole
from .output_model import OutputBoundaryUse
from .source_geometry import SourceScanGeometry
from .template_cross_model import CrossEvidence, CrossFitStatus, CrossRoleBinding
from .template_measurement_plan_model import MAX_CROSS_PAIRS
from .template_photo_frame_height import frame_pair_height_interval, _native_projection_size_bound
from .template_photo_frame_measurement import PhotoFrameMeasurementScope
from .template_model import SequenceFit


@dataclass(frozen=True)
class NativePhotoOutputSizeDonor:
    frame_ordinal: int
    scope_id: str
    reference_trace_px: float
    top: CrossRoleBinding
    bottom: CrossRoleBinding
    raw_transition_ids: tuple[ObservationId, ...]
    height_px: FiniteInterval

    def __post_init__(self):
        if (type(self.frame_ordinal) is not int or self.frame_ordinal < 1
                or not isinstance(self.scope_id, str) or not self.scope_id
                or self.top.role != BoundaryRole.TOP or self.bottom.role != BoundaryRole.BOTTOM
                or self.top.observation_id == self.bottom.observation_id
                or not self.raw_transition_ids
                or len(set(self.raw_transition_ids)) != len(self.raw_transition_ids)
                or any(not isinstance(identity, ObservationId) for identity in self.raw_transition_ids)
                or any(binding.evidence != CrossEvidence.DIRECT
                       or not binding.has_aperture_role_authority
                       or binding.independent_support_region_count < 3
                       or not binding.effective_source_spanning_continuous
                       or binding.measurement_scope_id != self.scope_id
                       or binding.physical_line_region is None
                       or not binding.effective_trace_position_intervals_px
                       or binding.conditional_family_ids
                       for binding in (self.top, self.bottom))):
            raise ValueError('output-size donor requires one complete independent native aperture pair')
        expected = frame_pair_height_interval(self.top, self.bottom,
            self.reference_trace_px, FiniteInterval.exact(self.reference_trace_px))
        if self.height_px != expected or self.height_px.minimum <= 0:
            raise ValueError('output-size donor changed its full same-reference height')


def _sizing_source(source, donors, height):
    identities = tuple(sorted({binding.observation_id for donor in donors
        for binding in (donor.top, donor.bottom)}, key=str))
    return SourceScanGeometry.from_axis_states(source.frame_spec, source.width_state,
        source.height_state.intersect_observed_extent(height, observation_ids=identities),
        scale_authority=source.scale_authority)


@dataclass(frozen=True)
class NativePhotoFrameOutputSizeProof:
    physical_source_geometry: SourceScanGeometry
    frame_scope_ids: tuple[str, ...]
    frame_member_counts: tuple[int, ...]
    donors: tuple[NativePhotoOutputSizeDonor, ...]
    height_hull_px: FiniteInterval
    sizing_source_geometry: SourceScanGeometry

    def __post_init__(self):
        count = len(self.frame_scope_ids)
        if (not isinstance(self.physical_source_geometry, SourceScanGeometry)
                or self.physical_source_geometry.height_state.observation_ids
                or count == 0 or len(set(self.frame_scope_ids)) != count
                or any(not isinstance(identity, str) or not identity for identity in self.frame_scope_ids)
                or len(self.frame_member_counts) != count
                or any(type(value) is not int or value <= 0 for value in self.frame_member_counts)
                or sum(self.frame_member_counts) > MAX_CROSS_PAIRS
                or not (1 if count == 1 else 2) <= len(self.donors) <= count
                or tuple(donor.frame_ordinal for donor in self.donors)
                    != tuple(sorted({donor.frame_ordinal for donor in self.donors}))
                or any(donor.frame_ordinal > count
                       or donor.scope_id != self.frame_scope_ids[donor.frame_ordinal - 1]
                       or self.frame_member_counts[donor.frame_ordinal - 1] != 1
                       for donor in self.donors)):
            raise ValueError('native output size lost its complete source or unique donor membership')
        raw = tuple(identity for donor in self.donors for identity in donor.raw_transition_ids)
        if len(set(raw)) != len(raw):
            raise ValueError('native output size reused one raw peak across independent photos')
        expected_height = FiniteInterval(min(donor.height_px.minimum for donor in self.donors),
                                         max(donor.height_px.maximum for donor in self.donors))
        if self.height_hull_px != expected_height:
            raise ValueError('native output size changed the complete independent donor OR envelope')
        expected = _sizing_source(self.physical_source_geometry, self.donors, expected_height)
        if replace(expected, geometry_id=self.sizing_source_geometry.geometry_id) != self.sizing_source_geometry:
            raise ValueError('native output size changed its measured representative or original W')

    @property
    def fixed_size(self):
        return self.sizing_source_geometry.fixed_output_size


@dataclass(frozen=True)
class NativeSourceOutputSizeProof:
    """Measured dimensions for one unchanged source placement's Review.

    The original physical H and every original output protection remain owned
    by that placement. Unclosed Frame Cross interpretations stay in their
    original collection; this record does not qualify them or select a phase.
    """

    physical_source_geometry: SourceScanGeometry
    source_placement_id: str
    sequence_fit: SequenceFit
    frame_scopes: tuple[PhotoFrameMeasurementScope, ...]
    donors: tuple[NativePhotoOutputSizeDonor, ...]
    height_hull_px: FiniteInterval
    sizing_source_geometry: SourceScanGeometry

    def __post_init__(self):
        count = len(self.frame_scopes)
        if (not isinstance(self.physical_source_geometry, SourceScanGeometry)
                or self.physical_source_geometry.height_state.observation_ids
                or not isinstance(self.source_placement_id, str) or not self.source_placement_id
                or not isinstance(self.sequence_fit, SequenceFit)
                or not isinstance(self.frame_scopes, tuple)
                or not 1 <= count <= MAX_CROSS_PAIRS
                or count != self.sequence_fit.template.count
                or any(not isinstance(scope, PhotoFrameMeasurementScope)
                       or scope.domain.frame_ordinal != index+1
                       or not scope.domain.matches_sequence(self.sequence_fit)
                       for index,scope in enumerate(self.frame_scopes))
                or len({scope.scope_id for scope in self.frame_scopes}) != count
                or not isinstance(self.donors, tuple)
                or not (1 if count == 1 else 2) <= len(self.donors) <= count
                or any(not isinstance(donor, NativePhotoOutputSizeDonor) for donor in self.donors)
                or tuple(donor.frame_ordinal for donor in self.donors)
                   != tuple(sorted({donor.frame_ordinal for donor in self.donors}))
                or any(donor.frame_ordinal > count
                       or donor.scope_id != self.frame_scopes[donor.frame_ordinal-1].scope_id
                       for donor in self.donors)):
            raise ValueError('source Review dimensions lost their exact source, interpretation or native donors')
        raw = tuple(identity for donor in self.donors for identity in donor.raw_transition_ids)
        if len(raw) != len(set(raw)):
            raise ValueError('source Review dimensions reused raw evidence across independent photos')
        expected = FiniteInterval(min(donor.height_px.minimum for donor in self.donors),
                                  max(donor.height_px.maximum for donor in self.donors))
        if self.height_hull_px != expected:
            raise ValueError('source Review dimensions changed the complete measured OR envelope')
        sizing = _sizing_source(self.physical_source_geometry,self.donors,expected)
        if replace(sizing,geometry_id=self.sizing_source_geometry.geometry_id) != self.sizing_source_geometry:
            raise ValueError('source Review dimensions changed measured H, physical W or its representative')

    @property
    def fixed_size(self):
        return self.sizing_source_geometry.fixed_output_size


class NativeSourceSizeFailure(str, Enum):
    SOURCE_SCOPE_UNAVAILABLE = 'source_scope_unavailable'
    INDEPENDENT_DONORS_UNAVAILABLE = 'independent_donors_unavailable'
    SIZE_EVIDENCE_CONFLICT = 'size_evidence_conflict'


@dataclass(frozen=True)
class NativeSourceOutputSizeAssessment:
    source_placement_id: str
    donors: tuple[NativePhotoOutputSizeDonor,...]
    proof: NativeSourceOutputSizeProof | None
    failure: NativeSourceSizeFailure | None
    detail: str | None

    def __post_init__(self):
        if (not self.source_placement_id or not isinstance(self.donors,tuple)
                or any(not isinstance(donor,NativePhotoOutputSizeDonor) for donor in self.donors)
                or (self.proof is None) != (self.failure is not None)
                or self.failure is not None and not isinstance(self.failure,NativeSourceSizeFailure)
                or self.proof is not None and (not isinstance(self.proof,NativeSourceOutputSizeProof)
                    or self.proof.source_placement_id != self.source_placement_id
                    or self.proof.donors != self.donors)):
            raise ValueError('native source size assessment lost its original measurements or outcome')


@dataclass(frozen=True)
class NativeCommonOutputSizeProof:
    """Independent dimensions for every unchanged member of one global common output."""
    original_common_placement_id: str
    member_placement_ids: tuple[str,...]
    measurement: NativeSourceOutputSizeProof

    def __post_init__(self):
        if (not isinstance(self.measurement,NativeSourceOutputSizeProof)
                or not isinstance(self.original_common_placement_id,str) or not self.original_common_placement_id
                or len(self.member_placement_ids)<2
                or any(not isinstance(identity,str) or not identity for identity in self.member_placement_ids)
                or len(set(self.member_placement_ids))!=len(self.member_placement_ids)
                or self.original_common_placement_id in self.member_placement_ids
                or self.measurement.source_placement_id not in self.member_placement_ids):
            raise ValueError('global common dimensions lost their original complete member universe')

    @property
    def fixed_size(self):
        return self.measurement.fixed_size

    @property
    def sizing_source_geometry(self):
        return self.measurement.sizing_source_geometry

    @property
    def physical_source_geometry(self):
        return self.measurement.physical_source_geometry


def native_source_output_size_assessment(source, batch, placement, *, source_output_count):
    """Use all closed donors without claiming that every Frame Cross closed."""
    from .template_photo_frame_collection import PhotoFrameCrossCollection
    from .template_placement import FormatPlacement
    if not isinstance(batch,PhotoFrameCrossCollection) or not isinstance(placement,FormatPlacement):
        raise TypeError('source Review dimensions require the typed original collection and placement')
    count = batch.budget.frame_count
    if (source.height_state.observation_ids or source != placement.source_scan_geometry
            or source_output_count != count or placement.output_slot_count != count
            or len(batch.frame_scopes) != count or len(batch.registrations) != count
            or len(batch.assessments) != count
            or any(not scope.domain.matches_sequence(placement.sequence_fit) for scope in batch.frame_scopes)):
        return NativeSourceOutputSizeAssessment(placement.placement_id,(),None,
            NativeSourceSizeFailure.SOURCE_SCOPE_UNAVAILABLE,None)
    donors = native_photo_output_size_donors(batch)
    if len(donors) < (1 if count == 1 else 2):
        return NativeSourceOutputSizeAssessment(placement.placement_id,donors,None,
            NativeSourceSizeFailure.INDEPENDENT_DONORS_UNAVAILABLE,None)
    height = FiniteInterval(min(donor.height_px.minimum for donor in donors),
                            max(donor.height_px.maximum for donor in donors))
    try:
        proof=NativeSourceOutputSizeProof(source,placement.placement_id,placement.sequence_fit,
            batch.frame_scopes,donors,height,_sizing_source(source,donors,height))
    except ValueError as error:
        return NativeSourceOutputSizeAssessment(placement.placement_id,donors,None,
            NativeSourceSizeFailure.SIZE_EVIDENCE_CONFLICT,str(error))
    return NativeSourceOutputSizeAssessment(placement.placement_id,donors,proof,None,None)


def native_photo_frame_output_size_proof(source, batch):
    return native_photo_frame_output_size_assessment(source,batch)[0]


def native_photo_frame_output_size_assessment(source, batch):
    """Freeze all unique native donors before inspecting any output or budget.

    Completeness and source-wide ownership are checked again by CommonHOutput.
    Incompatible physical H alternatives are deliberately not filtered here:
    this proof authorizes dimensions only, never a smaller placement domain.
    """
    if not batch.complete:
        raise ValueError('native output sizing requires the entire independent Frame batch')
    if source.height_state.observation_ids:
        return None,0
    donors = native_photo_output_size_donors(batch)
    if len(donors) < (1 if len(batch.frame_scopes) == 1 else 2):
        return None,len(donors)
    height = FiniteInterval(min(donor.height_px.minimum for donor in donors),
                             max(donor.height_px.maximum for donor in donors))
    return NativePhotoFrameOutputSizeProof(source,
        tuple(scope.scope_id for scope in batch.frame_scopes),
        tuple(len(fits) for fits in batch.frozen_member_fits), donors, height,
        _sizing_source(source, donors, height)),len(donors)


def native_photo_output_size_donors(batch):
    """Measure every already closed independent pair, before output inspection.

    A different Frame's missing authority does not erase a closed measurement.
    This helper never declares the collection complete or changes its members.
    The complete-Frame consumer above retains its original completeness gate.
    """
    donors = []
    for assessment in batch.assessments:
        cross = assessment.competition
        fits = assessment.member_fits
        if (cross.status != CrossFitStatus.RESOLVED or fits is None or len(fits) != 1
                or cross.best != fits[0] or cross.enclosing_support_fits or cross.support_pair_bindings
                or not all(group.independently_supported
                           for group in (*cross.fit_groups, *cross.conditional_fit_groups))):
            continue
        fit = fits[0]
        if (fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR or not fit.direct_pair
                or len(fit.direct_bindings) != 2):
            continue
        scope = assessment.registration.scope
        bindings = fit.direct_bindings
        if any(binding.evidence != CrossEvidence.DIRECT or not binding.has_aperture_role_authority
               or binding.independent_support_region_count < 3
               or not binding.effective_source_spanning_continuous
               or binding.measurement_scope_id != scope.scope_id
               or binding.physical_line_region is None
               or not binding.effective_trace_position_intervals_px
               or binding.conditional_family_ids for binding in bindings):
            continue
        top = next(binding for binding in bindings if binding.role == BoundaryRole.TOP)
        bottom = next(binding for binding in bindings if binding.role == BoundaryRole.BOTTOM)
        observations = {observation.observation_id: observation
                        for observation in assessment.registration.registered.observations}
        raw = tuple(identity for binding in (top, bottom)
                    for identity in observations[binding.observation_id].transition_ids)
        original_raw = frozenset(assessment.registration.original_transition_ids)
        if any(identity not in original_raw for identity in raw):
            raise ValueError('native output donor lost its original registered raw parent')
        donors.append(NativePhotoOutputSizeDonor(scope.domain.frame_ordinal, scope.scope_id,
            fit.lane_reference_trace_px, top, bottom, raw,
            frame_pair_height_interval(top, bottom, fit.lane_reference_trace_px,
                                       FiniteInterval.exact(fit.lane_reference_trace_px))))
    return tuple(donors)


def native_photo_frame_output_size_bounds(batch):
    return native_photo_frame_output_size_work(batch)[0]


def native_photo_frame_output_size_work(batch):
    """Reserve complete parent indexing and same-reference donor measurement.

    All assessments and bindings are counted before any donor is chosen. The
    full registered raw universe bounds the maps used to check provenance.
    No pixel reads, extra Cross fits, or alternative representatives occur.
    """
    visits = retained = excluded_projections = 0
    for assessment in batch.assessments:
        observations = assessment.registration.registered.observations
        raw_count = len(assessment.registration.original_transition_ids)
        members = assessment.member_fits or ()
        member_count = len(members)
        visits += 512 + 128 * (len(observations) + raw_count + member_count)
        retained += 4096 + 256 * (len(observations) + raw_count + member_count)
        # Keep the original complete source reservation. For conditional
        # replay only count donor projections the metrology owner can start.
        excluded = member_count != 1 or assessment.competition.status != CrossFitStatus.RESOLVED
        for fit in members:
            trace_count = sum(len(binding.effective_trace_coordinates_px)
                              for binding in fit.direct_bindings)
            vertex_count = sum(_native_projection_size_bound(binding,binding.native_continuity_constraint)
                               for binding in fit.direct_bindings)
            projection_bound = 128 * (1 + trace_count) * (8 + vertex_count)
            visits += projection_bound
            if excluded:
                excluded_projections += projection_bound
            retained += 4096 + 256 * (trace_count + vertex_count)
    return (4096 + visits, 16384 + retained), 4096 + visits - excluded_projections
