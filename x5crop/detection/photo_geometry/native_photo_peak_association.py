"""Bounded association of independently strong native photo peaks.

This is another measured candidate source, not a photo/role/output authority.
The original mixed and signed regions stay intact. The shared numeric search
only consumes actual native background facts and original peak intervals.
"""

from dataclasses import dataclass
import math

import numpy as np

from .line_observations import (
    PhotoBoundaryObservation, RobustLineFitReceipt,
    SideTransitionRegion, TransitionRegionMeasurementBasis,
)
from .measurement_model import PhotoBoundaryMeasurementSet, transition_background_preference_side
from .model import BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, QueryPurpose
from .physical_identity import physical_observation_id
from .cross_height_transition_measurement import spatial_region_trace_ordinals
from .physical_trace_association import (
    PhysicalAssociationResult, PhysicalAssociationState, PhysicalTracePeak,
    associate_physical_trace_peaks,
)
from .robust_line_fit import physical_line_region
from .template_photo_frame_measurement import PhotoFrameMeasurementView
from .trace_support import source_spanning_continuous_trace_support, trace_support_is_one_connected_run


@dataclass(frozen=True)
class NativePhotoPeakAssociation:
    result: PhysicalAssociationResult
    eligible_path_indices: tuple[int, ...]
    physical_domains_complete: bool

    def __post_init__(self):
        if (not isinstance(self.result, PhysicalAssociationResult)
                or type(self.physical_domains_complete) is not bool
                or not isinstance(self.eligible_path_indices, tuple)
                or any(type(index) is not int or not 0 <= index < len(self.result.paths)
                       for index in self.eligible_path_indices)
                or tuple(sorted(set(self.eligible_path_indices))) != self.eligible_path_indices
                or self.result.state != PhysicalAssociationState.COMPLETE and (
                    self.eligible_path_indices or self.physical_domains_complete)):
            raise ValueError('native photo association lost its complete numerical result')

    @property
    def complete(self):
        return self.result.state == PhysicalAssociationState.COMPLETE and self.physical_domains_complete

    @property
    def retained_byte_bound(self):
        # IDs and original intervals are references, not another image or a
        # copied raw ledger. Keep the entire result, including failed work.
        return (4096 + 64 * len(self.result.input_transition_ids)
                + 64 * len(self.result.queried_traces)
                + 16 * sum(len(path) for path in self.result.paths)
                + 16 * len(self.eligible_path_indices))


def native_photo_peak_association_work_bound(point_count, trace_count):
    """Compile the extra search, all path projections and parent checks.

    The 5P² numerical cap is unchanged. The larger metadata allowance also
    covers whole-path registration checks and their bounded parent replays.
    P always remains the full original view count, before eligibility tests.
    """
    return (128 * (point_count + trace_count + 1) ** 2
            + 128 * point_count * point_count * (trace_count + 1)
            + 512 * point_count * (trace_count + 1) ** 2)


def native_photo_peak_association_storage_bound(point_count, trace_count):
    """Additional numeric inputs/results beside the original tracking data."""
    vertices = min(point_count, trace_count) * (2 * trace_count + 4) + 4 * trace_count + 10
    return (65536 + 512 * point_count + 128 * point_count * trace_count
            + 128 * trace_count + 16 * vertices)


def _required_side(purpose):
    required = (-1 if purpose == QueryPurpose.TOP_CORRIDOR else
                1 if purpose == QueryPurpose.BOTTOM_CORRIDOR else None)
    if required is None:
        raise ValueError('native peak association requires a top/bottom query')
    return required


def _eligible_peak(point, required):
    return (point.native_background_texture is not None
            and point.polarity in (-1, 1)
            and point.gradient_z >= SPEC.gradient_z_minimum
            and max(point.tone_z, point.texture_z) >= SPEC.tone_or_texture_z_minimum
            and transition_background_preference_side(point) == required)


def _native_eligible_peaks(view):
    if not isinstance(view, PhotoFrameMeasurementView):
        raise TypeError('native peak association requires the complete scoped view')
    side = {-1: 'left', 1: 'right'}
    required = _required_side(view.query.purpose)
    lattice = view.query.trace_positions_px
    ordinals = {trace: index for index, trace in enumerate(lattice)}
    from .model import spatial_support_region_index
    return tuple(PhysicalTracePeak(
        query_id=point.query_id,
        transition_id=point.transition_id,
        trace_ordinal=ordinals[point.trace_coordinate_px],
        trace_coordinate_px=point.trace_coordinate_px,
        canonical_coordinate_px=point.coordinate_px,
        physical_position_interval_px=point.physical_position_interval_px,
        polarity=point.polarity,
        background_side=side[required],
        spatial_region_index=spatial_support_region_index(lattice, point.trace_coordinate_px),
    ) for point in view.transitions
        if _eligible_peak(point, required))


def add_native_photo_peak_regions(view, original_regions, *, reference_trace_px):
    """Preserve old candidates and append every eligible maximal raw path.

    Every new point has its own strong native outward background fact. All
    three registered regions must have strict trace majorities; the full
    lattice supplies the denominator. No format, candidate, W or H is read.
    """
    if not isinstance(original_regions, tuple):
        raise TypeError('native peak association requires the original region tuple')
    peaks = _native_eligible_peaks(view)
    result = associate_physical_trace_peaks(
        peaks, view.query.trace_positions_px,
        reference_trace_px=reference_trace_px,
        connection_px=SPEC.line_connection_allowance_px(view.query.boundary_axis_scale_px_per_mm.maximum),
        maximum_slope=math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)),
        maximum_missing_lattice_steps=SPEC.maximum_missing_lattice_steps,
    )
    if result.state != PhysicalAssociationState.COMPLETE:
        return original_regions, NativePhotoPeakAssociation(result, (), False)
    raw = {point.transition_id: point for point in view.transitions}
    represented = {frozenset(region.transition_ids) for region in original_regions}
    additions = []
    eligible = []
    physical_complete = True
    for index, path in enumerate(result.paths):
        points = tuple(raw[identity] for identity in path)
        traces = tuple(sorted(point.trace_coordinate_px for point in points))
        if (not trace_support_is_one_connected_run(view.query.trace_positions_px, traces, spec=SPEC)
                or not source_spanning_continuous_trace_support(view.query.trace_positions_px, traces, spec=SPEC)):
            continue
        physical = physical_line_region(tuple((float(point.trace_coordinate_px),
            point.physical_position_interval_px) for point in points),
            math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)), reference_trace_px)
        if physical is None:
            physical_complete = False
            continue
        eligible.append(index)
        identities = frozenset(path)
        if identities in represented:
            continue
        values = np.asarray([point.coordinate_px for point in points], dtype=np.float64)
        raw_ids = tuple(sorted(path, key=str))
        region = SideTransitionRegion(
            region_id=str(physical_observation_id('native-photo-peak-region',
                view.query.purpose.value, *(str(identity) for identity in raw_ids))),
            position_interval_px=physical.project(reference_trace_px),
            transition_ids=raw_ids,
            trace_support_count=len(points),
            queried_trace_count=len(view.query.trace_positions_px),
            independent_support_region_count=3,
            continuous_support_fraction=(traces[-1]-traces[0]) / max(
                SPEC.paired_sampling_uncertainty_px,
                view.query.trace_positions_px[-1]-view.query.trace_positions_px[0]),
            fit_residual_px=float(np.median(np.abs(values-np.median(values)))),
            mean_gradient_z=sum(point.gradient_z for point in points)/len(points),
            mean_tone_or_texture_z=sum(max(point.tone_z, point.texture_z) for point in points)/len(points),
            left_background_preference_fraction=sum(
                transition_background_preference_side(point) < 0 for point in points)/len(points),
            right_background_preference_fraction=sum(
                transition_background_preference_side(point) > 0 for point in points)/len(points),
            ambiguous=False,
            measurement_basis=TransitionRegionMeasurementBasis.DIRECT_TRACE,
        )
        additions.append(region)
        represented.add(identities)
    return ((*original_regions, *additions) if additions else original_regions,
            NativePhotoPeakAssociation(result, tuple(eligible), physical_complete))


def native_photo_peak_paths_registered(associations, registered):
    """Every path needs independently complete native geometric coverage.

    An already qualified native subset has a physical line domain containing
    the complete path's domain. This preserves every path state without
    claiming that a partial robust fit proved a complete raw union's identity.
    Existing canonical complete-union merges retain their original authority.
    """
    observations = {item.observation_id: frozenset(item.transition_ids)
                    for item in registered.observations}
    for association, bindings in zip(associations,
            (registered.top_bindings, registered.bottom_bindings), strict=True):
        if not association.complete:
            return False
        if native_photo_peak_unrepresented_paths(association, observations, (
                binding for binding in bindings if binding.measurement_scope_id is not None)):
            return False
    return True


def native_photo_peak_unrepresented_paths(association, observations, bindings):
    """Find every eligible raw path without an independently complete line."""
    canonical = tuple(observations[binding.observation_id] for binding in bindings
        if not binding.conditional_family_ids and binding.role_authorized
        and binding.independent_support_region_count == 3
        and binding.source_spanning_continuous
        and binding.physical_line_region is not None)
    missing = []
    for index in association.eligible_path_indices:
        wanted = frozenset(association.result.paths[index])
        if not any(raw <= wanted or wanted <= raw for raw in canonical):
            missing.append(index)
    return tuple(missing)


def native_photo_peak_origins_complete(parent):
    """Require actual captured original peaks before preserving consumed cores.

    Receipt/length checks are constant-time. The typed measurement already
    binds the exact reference count, every reference/group and their complete
    retained/value lower bounds; no new source scan or fabricated origin is
    introduced here. Uncaptured measurements keep the original registration.
    """
    if not isinstance(parent, PhotoBoundaryMeasurementSet):
        return False
    coverage = parent.coverage
    return (parent.query.purpose in (QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR)
            and coverage.peak_source_capture_attempted
            and not coverage.peak_source_bound_exceeded
            and coverage.peak_source_reference_count == len(parent.transitions) > 0
            and bool(parent.peak_source_groups)
            and parent.transitions[0].peak_source is not None)


def native_photo_peak_coverage_retention_indices(association, members, union):
    """Find complete paths whose existing independent core would be consumed.

    This only preserves an already measured observation.  A complete union
    must equal an entire original typed observation, so
    retaining all members cannot increase the canonical input cardinality.
    No path domain, fit, direction or pixel value is reconstructed here.
    """
    if association is None:
        return ()
    if not isinstance(association, NativePhotoPeakAssociation) or not association.complete:
        raise ValueError('native coverage retention requires a complete original peak association')
    if not association.eligible_path_indices:
        return ()
    if (not isinstance(union, PhotoBoundaryObservation)
            or union.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
            or not any(item == union for item in members)):
        return ()
    union_raw = frozenset(union.transition_ids)
    cores = tuple(frozenset(item.transition_ids) for item in members
        if isinstance(item, PhotoBoundaryObservation)
        and isinstance(item.fit_receipt, RobustLineFitReceipt)
        and item.role == union.role
        and item.independent_support_region_count == 3
        and item.source_spanning_continuous
        and item.physical_line_region is not None
        and (item.left_background_preference_fraction if item.role == BoundaryRole.TOP
             else item.right_background_preference_fraction) > 0.5)
    retained = []
    for index in association.eligible_path_indices:
        wanted = frozenset(association.result.paths[index])
        if wanted.issubset(union_raw) or union_raw.issubset(wanted):
            continue
        if any(raw.issubset(wanted) for raw in cores):
            retained.append(index)
    return tuple(retained)


def validate_native_photo_peak_coverage_retention(associations, registered):
    """Bind every preserved core to its complete same-photo path parent."""
    from .template_cross_model import CrossBoundaryFamilyUse

    retained = tuple(family for family in registered.family_resolutions
        if family.use == CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION)
    if not retained:
        return
    if len(associations) != 2 or any(not item.complete for item in associations):
        raise ValueError('native coverage retention lost its complete original path parents')
    parents = dict(zip((BoundaryRole.TOP, BoundaryRole.BOTTOM), associations, strict=True))
    observations = {item.observation_id: item for item in registered.observations}
    bindings = {item.observation_id: item
        for item in (*registered.top_bindings, *registered.bottom_bindings)}
    for family in retained:
        members = tuple(observations[identity] for identity in family.member_observation_ids)
        if any(bindings[item.observation_id].conditional_family_ids for item in members):
            raise ValueError('native coverage retention cannot promote a conditional core')
        expected = native_photo_peak_coverage_retention_indices(parents[family.role], members,
            observations[family.final_observation_ids[0]])
        if expected != family.native_peak_coverage_path_indices:
            raise ValueError('native coverage retention changed its complete independent path obligations')


def validate_native_photo_peak_association(association, measurement, *, registered_traces, reference_trace_px):
    """Bind the measured numeric universe without repeating its search."""
    if not isinstance(association, NativePhotoPeakAssociation):
        raise TypeError('native photo association requires its typed result')
    required = _required_side(measurement.query.purpose)
    traces = frozenset(registered_traces)
    raw = {point.transition_id:point for point in measurement.transitions
           if point.trace_coordinate_px in traces and _eligible_peak(point, required)}
    if (association.result.input_transition_ids != tuple(sorted(raw, key=str))
            or association.result.queried_traces != registered_traces
            or association.result.reference_trace_px != reference_trace_px):
        raise ValueError('native photo association changed its complete original eligible input')
    lattice_ordinals = {trace:index for index,trace in enumerate(registered_traces)}
    regions = spatial_region_trace_ordinals(registered_traces)
    eligible = []
    for index,path in enumerate(association.result.paths):
        points = tuple(raw[identity] for identity in path)
        ordinals = tuple(lattice_ordinals[point.trace_coordinate_px] for point in points)
        if (tuple(sorted(set(ordinals))) != ordinals
                or len({point.polarity for point in points}) != 1
                or not regions
                or any(sum(ordinal in region for ordinal in ordinals) <= len(region)//2
                       for region in regions)):
            raise ValueError('native photo association lost its registered trace-majority support')
        support = tuple(point.trace_coordinate_px for point in points)
        if (trace_support_is_one_connected_run(registered_traces,support,spec=SPEC)
                and source_spanning_continuous_trace_support(registered_traces,support,spec=SPEC)):
            eligible.append(index)
    if association.complete and association.eligible_path_indices != tuple(eligible):
        raise ValueError('native photo association dropped an eligible complete original path')
