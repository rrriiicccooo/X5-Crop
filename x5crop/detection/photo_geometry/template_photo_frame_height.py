"""Source H metrology from complete independently owned native photo pairs.

The complete frozen per-Frame interpretation set is an OR envelope. Its
representative only sizes the common output; it never reruns Cross selection.
An independently measured H can also bound the aperture of a different Frame
with one native aperture anchor. That is separate evidence, not format-H rank.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .model import BoundaryRole
from .output_model import OutputBoundaryUse
from .source_geometry import SourceScanGeometry
from .template_cross_model import CrossEvidence, CrossFit, CrossRoleBinding
from .template_direct_role_aperture_domain import (
    DirectRoleApertureDomainAuthority, DirectRoleApertureDomainBasis,
    DirectRoleApertureDomainFact, DirectRoleApertureDomainFailureKind,
    assess_direct_role_aperture_domain_authority,
)
from .template_direct_role_authority import DirectRoleAuthorityBasis, DirectRoleBindingAuthority
from .template_measurement_plan_model import MAX_CROSS_PAIRS
from .template_model import SequenceRoleBinding
from .template_photo_frame_support import PhotoFrameNativeInput
from .template_photo_frame_measurement import PhotoFrameMeasurementScope
from .template_photo_support import native_sequence_projection
from .trace_support import PIXEL_CENTER_HALF_EXTENT_PX


def frame_binding_projection(binding,reference_trace_px,trace_domain):
    """Hull every marginal and original joint state on the full target span."""
    if binding.full_direction_interval_degrees is None:
        raise ValueError('native Frame metrology requires a complete measured direction')
    box=_cross_full_line_projection(binding.full_interval_px,
        binding.full_direction_interval_degrees,reference_trace_px,trace_domain)
    projected=tuple(region.project(trace)
        for region in _physical_line_regions(binding)
        for trace in (trace_domain.minimum,trace_domain.maximum))
    # A measured boundary may bend within its original departure allowance.
    # Its actual raw intervals remain protection even when no exact straight
    # joint family exists; a statistical line cannot erase those extrema.
    raw=tuple(interval for trace,interval in zip(binding.effective_trace_coordinates_px,
        binding.effective_trace_position_intervals_px,strict=True) if trace_domain.contains(float(trace)))
    return FiniteInterval(min((box.minimum,*(value.minimum for value in (*projected,*raw)))),
                          max((box.maximum,*(value.maximum for value in (*projected,*raw)))))


def _cross_full_line_projection(position_px, direction_degrees,
                                reference_trace_px, trace_domain_px):
    """Project CrossRoleBinding x(trace) states with Cross's +tan convention."""

    if (not math.isfinite(reference_trace_px)
            or direction_degrees.minimum <= -90.0
            or direction_degrees.maximum >= 90.0):
        raise ValueError('photo support requires finite native line directions')
    values = tuple(
        position + math.tan(math.radians(angle))
        * (trace - reference_trace_px)
        for position in (position_px.minimum, position_px.maximum)
        for angle in (direction_degrees.minimum, direction_degrees.maximum)
        for trace in (trace_domain_px.minimum, trace_domain_px.maximum)
    )
    return FiniteInterval(min(values), max(values))


def _physical_line_regions(binding):
    """Return original and effective joint regions without duplicate states."""

    regions = []
    for region in (
        binding.physical_line_region,
        binding.effective_physical_line_region,
    ):
        if region is not None and region not in regions:
            regions.append(region)
    return tuple(regions)


def _continuous_line_family(binding, reference_trace_px):
    """Return every retained continuous line state as ``intercept, slope``."""

    direction = binding.full_direction_interval_degrees
    if direction is None:
        raise ValueError('native Frame metrology requires a complete measured direction')
    reference = binding.full_interval_px
    lines = []
    for position in (reference.minimum, reference.maximum):
        for angle in (direction.minimum, direction.maximum):
            slope = math.tan(math.radians(angle))
            lines.append((position - slope * reference_trace_px, slope))
    for region in _physical_line_regions(binding):
        for position, slope in region.vertices:
            lines.append((position - slope * region.reference_trace_px, slope))
    if not lines:
        raise ValueError('native Frame metrology lost its continuous line family')
    return tuple(lines)


def _effective_raw_intervals(binding, trace_domain):
    traces = binding.effective_trace_coordinates_px
    intervals = binding.effective_trace_position_intervals_px
    if len(traces) != len(intervals):
        raise ValueError('native Frame metrology lost effective raw trace intervals')
    return {
        float(trace): interval
        for trace, interval in zip(traces, intervals, strict=True)
        if trace_domain.contains(float(trace))
    }


def _side_height_bounds(binding, trace_px, lines, raw):
    values = [intercept + slope * trace_px for intercept, slope in lines]
    raw_interval = raw.get(trace_px)
    if raw_interval is not None:
        values.extend((raw_interval.minimum, raw_interval.maximum))
    if not values:
        raise ValueError('native Frame metrology lost a boundary state')
    return min(values), max(values)


def frame_pair_height_interval(top, bottom, reference_trace_px, trace_domain):
    """Compare TOP/BOTTOM at one common source trace over the full span.

    Continuous marginal/joint families are affine in the source trace, so
    their pairwise extrema occur at span endpoints.  Effective raw intervals
    add finite interior events; each is evaluated at its own observed trace
    without extrapolating or dropping the original family states.
    """

    if (not isinstance(top, CrossRoleBinding)
            or not isinstance(bottom, CrossRoleBinding)):
        raise TypeError('native Frame height requires typed top and bottom bindings')
    if top.role != BoundaryRole.TOP or bottom.role != BoundaryRole.BOTTOM:
        raise ValueError('native Frame height requires a top/bottom binding pair')
    if (not isinstance(trace_domain, FiniteInterval)
            or not math.isfinite(reference_trace_px)):
        raise ValueError('native Frame height requires a finite trace domain')
    top_lines = _continuous_line_family(top, reference_trace_px)
    bottom_lines = _continuous_line_family(bottom, reference_trace_px)
    top_raw = _effective_raw_intervals(top, trace_domain)
    bottom_raw = _effective_raw_intervals(bottom, trace_domain)
    trace_events = {
        trace_domain.minimum,
        trace_domain.maximum,
        *top_raw,
        *bottom_raw,
    }
    lower = []
    upper = []
    for trace_px in sorted(trace_events):
        top_minimum, top_maximum = _side_height_bounds(
            top, trace_px, top_lines, top_raw
        )
        bottom_minimum, bottom_maximum = _side_height_bounds(
            bottom, trace_px, bottom_lines, bottom_raw
        )
        lower.append(bottom_minimum - top_maximum)
        upper.append(bottom_maximum - top_minimum)
    return FiniteInterval(min(lower), max(upper))


def frame_partial_native_edge_projection(role_binding, native, trace_domain):
    """Project one partial native edge into its complete observed X interval.

    The native edge's original fact owns the Y trace span.  Its original and
    connection-effective joint regions are both retained; only identical
    regions are deduplicated.  Sequence edge projection keeps its established
    ``x(y)=p-tan(angle)*(y-reference)`` convention.
    """

    if (not isinstance(role_binding, SequenceRoleBinding)
            or not isinstance(native, PhotoFrameNativeInput)):
        raise TypeError('partial native projection requires typed role and native inputs')
    fact = native.fact
    edge = native.observation
    if (fact is None
            or fact.observation_id != role_binding.observation_id
            or fact.role_index != native.role_index
            or not fact.trace_coordinates_px
            or edge.observation_id != role_binding.observation_id):
        raise ValueError('partial native projection borrowed another role or lost its fact')
    expected_trace_domain = FiniteInterval(
        float(min(fact.trace_coordinates_px)) - PIXEL_CENTER_HALF_EXTENT_PX,
        float(max(fact.trace_coordinates_px)) + PIXEL_CENTER_HALF_EXTENT_PX,
    )
    if trace_domain != expected_trace_domain:
        raise ValueError('partial native projection changed its complete fact trace span')
    position = FiniteInterval(
        min(role_binding.full_position_interval_px.minimum,
            edge.effective_full_position_interval_px.minimum),
        max(role_binding.full_position_interval_px.maximum,
            edge.effective_full_position_interval_px.maximum),
    )
    regions = []
    for region in (
        edge.physical_line_region,
        None if edge.sequence_connection_constraint is None
        else edge.sequence_connection_constraint.physical_line_region,
    ):
        if region is not None and region not in regions:
            regions.append(region)
    projections = tuple(
        native_sequence_projection(
            position,
            edge.full_direction_interval_degrees,
            edge.reference_trace_px,
            region,
            trace_domain,
        )
        for region in regions
    )
    if not projections:
        projections = (native_sequence_projection(
            position,
            edge.full_direction_interval_degrees,
            edge.reference_trace_px,
            None,
            trace_domain,
        ),)
    return FiniteInterval(
        min(item.minimum for item in projections),
        max(item.maximum for item in projections),
    )


def _validate_frame_scopes(scopes):
    if not scopes or any(not isinstance(scope,PhotoFrameMeasurementScope) for scope in scopes):
        raise ValueError('native Frame evidence requires every typed measurement scope')
    first=scopes[0]
    count=len(first.domain.role_observation_ids)//2
    def ownership(scope):
        domain=scope.domain
        return (domain.source_extent,domain.width_axis,domain.direction,domain.role_observation_ids,
                domain.phase_anchor_observation_ids,domain.integer_slot_offset,
                scope.original_top_query,scope.original_bottom_query)
    if (len(scopes)!=count or tuple(scope.domain.frame_ordinal for scope in scopes)!=tuple(range(1,count+1))
            or len({scope.scope_id for scope in scopes})!=count
            or any(ownership(scope)!=ownership(first) for scope in scopes)):
        raise ValueError('native Frame evidence omitted or borrowed a requested photo')
    ordered=scopes if first.domain.direction>0 else tuple(reversed(scopes))
    interiors=tuple(scope.domain.common_interior_px for scope in ordered)
    if any(value is None for value in interiors) or any(a.maximum>=b.minimum for a,b in zip(interiors,interiors[1:])):
        raise ValueError('native Frame measurement domains overlap or collapse')


def _validate_member_fit_ledger(scopes, member_fits, *, allow_enclosing=False):
    """Validate frozen per-scope fit containers without selecting donors."""
    if (not isinstance(member_fits, tuple) or len(member_fits) != len(scopes)
            or any(not isinstance(fits, tuple) or not fits for fits in member_fits)):
        raise ValueError('native H input omitted a complete Frame interpretation set')
    for scope, fits in zip(scopes, member_fits, strict=True):
        for fit in fits:
            enclosing=(isinstance(fit,CrossFit)
                and fit.boundary_use==OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR and allow_enclosing)
            if (not isinstance(fit, CrossFit)
                    or (fit.measurement_scope_id != scope.scope_id
                        and not (enclosing and fit.measurement_scope_id is None))
                    or not enclosing and fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
                    or not enclosing and any(trace not in scope.registered_trace_coordinates_px
                           for binding in fit.direct_bindings
                           for trace in binding.effective_trace_coordinates_px)):
                raise ValueError('native H input borrowed a global or foreign Frame fit')


def _native_projection_size_bound(observation, constraint):
    """Count original inputs without constructing a connection's joint region."""
    original = observation.physical_line_region
    vertices = 0 if original is None else len(original.vertices)
    # Each of the two interval half-planes can add at most one vertex.
    # The original measurement owner has already paid for constructing this
    # region; the forecast need not read a lazy projection to bound its size.
    connected_vertices = (0 if constraint is None else
                          vertices + 2 * len(constraint.trace_coordinates_px))
    return vertices + connected_vertices


def native_photo_frame_partial_projection_bounds(scopes, member_fits):
    """Reserve every original partial-role projection before output starts.

    Both AP pairs and independent-H single anchors can consume partial facts.
    The forecast keeps all members, including those later rejected by the old
    aperture check. Raw payloads are borrowed; this bound covers new fact and
    interval objects plus the full vertex-projection workspace.
    """
    _validate_frame_scopes(scopes)
    _validate_member_fit_ledger(scopes, member_fits, allow_enclosing=True)
    visits = retained = 0
    for scope, fits in zip(scopes, member_fits, strict=True):
        partials = tuple(
            native for native in (scope.domain.start, scope.domain.end)
            if native is not None and native.fact is not None
            and DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR in native.fact.bases
        )
        if not partials:
            continue
        native_size = sum(
            len(native.fact.trace_coordinates_px)
            + _native_projection_size_bound(
                native.observation, native.observation.sequence_connection_constraint)
            for native in partials
        )
        visits += 128 * (len(scope.domain.role_observation_ids)
                         + len(scope.registered_trace_coordinates_px) + len(fits))
        for fit in fits:
            cross_size = sum(
                len(binding.effective_trace_coordinates_px)
                + _native_projection_size_bound(binding, binding.native_continuity_constraint)
                for binding in fit.direct_bindings
            )
            units = len(partials) * (64 + native_size + cross_size)
            visits += 128 * units
            retained += 2048 * len(partials) + 256 * (native_size + cross_size)
    return (4096 + visits, 16384 + retained) if visits else (0, 0)


def _member_trace_vertex_count(scopes, member_fits):
    """Count retained direct-binding raw traces and physical vertices."""
    trace_count = 0
    vertex_count = 0
    for scope, fits in zip(scopes, member_fits, strict=True):
        for fit in fits:
            for binding in fit.direct_bindings:
                trace_count += len(binding.effective_trace_coordinates_px)
                vertex_count += sum(
                    len(region.vertices)
                    for region in _physical_line_regions(binding)
                )
    return trace_count + vertex_count


def _member_height_projection_visit_count(scopes, member_fits):
    """Bound common-trace projection visits.

    Each fit reserves the two span endpoints, its original reference, and one
    event per effective raw trace. At every event the helper evaluates eight
    TOP/BOTTOM marginal states and every original/effective physical vertex.
    """

    visits = 0
    for fits in member_fits:
        for fit in fits:
            trace_count = 0
            vertex_count = 0
            for binding in fit.direct_bindings:
                trace_count += len(binding.effective_trace_coordinates_px)
                vertex_count += sum(
                    len(region.vertices)
                    for region in _physical_line_regions(binding)
                )
            visits += (3 + trace_count) * (8 + vertex_count)
    return visits


def native_photo_frame_height_measurement_bounds(scopes, member_fits):
    """Forecast bounded native-H indexing and retained proof state."""
    _validate_frame_scopes(scopes)
    _validate_member_fit_ledger(scopes, member_fits)
    scope_count = len(scopes)
    member_count = sum(map(len, member_fits))
    trace_vertices = _member_trace_vertex_count(scopes, member_fits)
    projection_visits = _member_height_projection_visit_count(scopes, member_fits)
    projection_index_entries = 2 * member_count + trace_vertices
    return (
        4096 + 256 * scope_count + 512 * member_count
        + 128 * (trace_vertices + projection_visits),
        16384 + 2048 * scope_count + 4096 * member_count
        + 256 * projection_index_entries,
    )


def native_frame_height_members(scopes,member_fits):
    """Measure all eligible actual native pairs, preserving every alternative."""
    _validate_frame_scopes(scopes)
    _validate_member_fit_ledger(scopes, member_fits)
    records=[]
    for scope,fits in zip(scopes,member_fits,strict=True):
        left,right=scope.domain.projected_boundaries_px
        span=FiniteInterval(left.minimum,right.maximum)
        for fit in fits:
            if not fit.direct_pair:
                continue
            if any(binding.evidence!=CrossEvidence.DIRECT or not binding.has_aperture_role_authority
                   or binding.independent_support_region_count<3
                   or not binding.effective_source_spanning_continuous
                   or not binding.effective_trace_position_intervals_px
                   or binding.measurement_scope_id!=scope.scope_id for binding in fit.direct_bindings):
                # Local pairs remain complete output obligations. They do
                # not become source-H donors without two whole-photo sides.
                continue
            top=next(binding for binding in fit.direct_bindings if binding.role==BoundaryRole.TOP)
            bottom=next(binding for binding in fit.direct_bindings if binding.role==BoundaryRole.BOTTOM)
            height=frame_pair_height_interval(
                top, bottom, fit.lane_reference_trace_px, span
            )
            if height.minimum<=0:
                raise ValueError('native H donor has no positively ordered complete pair')
            record=(scope.domain.frame_ordinal,(top.observation_id,bottom.observation_id),height)
            if record not in records:
                records.append(record)
    return tuple(records)


def native_frame_member_height_protection_intervals(scopes, member_fits):
    """Keep each frozen member's complete H protection at its own reference.

    A direct aperture pair's registered compatibility range does not include
    every state of its separately retained native joints. Those states remain
    physical protection when checking a later independent source-H size.
    This necessary interval check grants no new same-state, role or donor
    authority. Single-side and enclosing members keep their original model
    ranges; they cannot provide a new two-sided measurement here.
    """
    _validate_frame_scopes(scopes)
    _validate_member_fit_ledger(scopes, member_fits)
    records = []
    for fits in member_fits:
        intervals = []
        for fit in fits:
            if fit.direct_pair and fit.boundary_use == OutputBoundaryUse.APERTURE_PAIR:
                bindings = tuple(fit.direct_bindings)
                top = tuple(item for item in bindings if item.role == BoundaryRole.TOP)
                bottom = tuple(item for item in bindings if item.role == BoundaryRole.BOTTOM)
                if len(bindings) != 2 or len(top) != 1 or len(bottom) != 1:
                    raise ValueError('native H compatibility lost its complete direct pair')
                intervals.append(frame_pair_height_interval(
                    top[0], bottom[0], fit.lane_reference_trace_px,
                    FiniteInterval.exact(fit.lane_reference_trace_px),
                ))
            else:
                intervals.append(fit.height_compatibility_px)
        records.append(tuple(intervals))
    return tuple(records)


def _source_with_native_heights(source,records,height):
    identities=tuple(sorted({identity for _,pair,_ in records for identity in pair},key=str))
    return SourceScanGeometry.from_axis_states(source.frame_spec,source.width_state,
        source.height_state.intersect_observed_extent(height,observation_ids=identities),
        scale_authority=source.scale_authority)


@dataclass(frozen=True)
class NativePhotoFrameHeightCalibration:
    initial_source_geometry: SourceScanGeometry
    frame_scopes: tuple[PhotoFrameMeasurementScope,...]
    frozen_member_fits: tuple[tuple[CrossFit,...],...]
    donor_frame_ordinals: tuple[int,...]
    member_observation_pairs: tuple[tuple[ObservationId,ObservationId],...]
    member_height_intervals_px: tuple[FiniteInterval,...]
    member_height_evaluation_count: int
    height_hull_px: FiniteInterval
    source_geometry: SourceScanGeometry
    member_height_protection_intervals_px: tuple[tuple[FiniteInterval | None, ...], ...]

    def __post_init__(self):
        if (not isinstance(self.initial_source_geometry,SourceScanGeometry)
                or self.initial_source_geometry.height_state.observation_ids):
            raise ValueError('native photo H cannot replace an already observed source H')
        records=native_frame_height_members(self.frame_scopes,self.frozen_member_fits)
        if (not 1<=len(records)<=MAX_CROSS_PAIRS
                or (len(self.frame_scopes)>1 and len({ordinal for ordinal,_,_ in records})<2)
                or self.donor_frame_ordinals!=tuple(ordinal for ordinal,_,_ in records)
                or self.member_observation_pairs!=tuple(pair for _,pair,_ in records)
                or self.member_height_intervals_px!=tuple(height for _,_,height in records)
                or self.member_height_evaluation_count!=len(records)):
            raise ValueError('native photo H lost an actual donor or its complete alternatives')
        expected=FiniteInterval(min(height.minimum for _,_,height in records),
                                max(height.maximum for _,_,height in records))
        if self.height_hull_px!=expected:
            raise ValueError('native photo H replaced its complete physical OR envelope')
        source=_source_with_native_heights(self.initial_source_geometry,records,expected)
        if replace(source,geometry_id=self.source_geometry.geometry_id)!=self.source_geometry:
            raise ValueError('native photo H changed the independent source state or representative')
        protections = native_frame_member_height_protection_intervals(
            self.frame_scopes, self.frozen_member_fits)
        if self.member_height_protection_intervals_px != protections:
            raise ValueError('native photo H lost complete member physical protection')
        observed=source.height_state.extent_projection_px()
        if any(interval is None
               or interval.maximum<observed.minimum
               or interval.minimum>observed.maximum
               for intervals in protections for interval in intervals):
            raise ValueError('native photo H conflicts with a retained complete interpretation')

    @property
    def height_px(self):
        return self.source_geometry.height_state.extent_projection_px()


def native_photo_frame_height_calibration(source,scopes,member_fits):
    if source.height_state.observation_ids:
        return None
    records=native_frame_height_members(scopes,member_fits)
    if not records or len(scopes)>1 and len({ordinal for ordinal,_,_ in records})<2:
        return None
    height=FiniteInterval(min(value.minimum for _,_,value in records),max(value.maximum for _,_,value in records))
    return NativePhotoFrameHeightCalibration(source,scopes,member_fits,
        tuple(ordinal for ordinal,_,_ in records),tuple(pair for _,pair,_ in records),
        tuple(value for _,_,value in records),len(records),height,_source_with_native_heights(source,records,height),
        native_frame_member_height_protection_intervals(scopes, member_fits))


def _partial_cross_guaranteed_aperture(anchor, reference_trace_px, trace_domain, height):
    projected = frame_binding_projection(
        anchor,
        reference_trace_px,
        trace_domain,
    )
    if anchor.role == BoundaryRole.TOP:
        low = projected.maximum
        high = projected.minimum + height.minimum
    else:
        low = projected.maximum - height.minimum
        high = projected.minimum
    if low >= high:
        return None
    return FiniteInterval(low, high)


def _scoped_direct_pair_physical_authority(
    sequence,
    scope,
    cross,
    original,
):
    """Add Frame-native physical protection to an already supported AP pair.

    The global direct-role owner remains the first gate.  This scoped owner
    can only preserve or shrink its supported interval; it never reopens an
    unavailable or contradicted result and never changes the global owner.
    """

    if (cross.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or original.state != EvidenceState.SUPPORTED):
        return original

    def unavailable(reason):
        facts = tuple(
            replace(
                item,
                guaranteed_aperture_interval_px=None,
                basis=None,
                state=EvidenceState.UNAVAILABLE,
                failure_kind=(
                    DirectRoleApertureDomainFailureKind
                    .TWO_SIDED_CROSS_DOMAIN_UNAVAILABLE
                ),
            )
            for item in original.facts
        )
        return DirectRoleApertureDomainAuthority(
            EvidenceState.UNAVAILABLE,
            facts,
            tuple(item.role_index for item in facts),
            reason,
        )

    bindings = tuple(cross.direct_bindings)
    top = tuple(item for item in bindings if item.role == BoundaryRole.TOP)
    bottom = tuple(item for item in bindings if item.role == BoundaryRole.BOTTOM)
    if (len(bindings) != 2 or len(top) != 1 or len(bottom) != 1):
        return unavailable('scoped direct pair lost its top/bottom bindings')
    top_binding, bottom_binding = top[0], bottom[0]
    if any(
        item.measurement_scope_id != scope.scope_id
        or item.evidence != CrossEvidence.DIRECT
        or not item.has_aperture_role_authority
        or item.independent_support_region_count != 3
        or not item.effective_source_spanning_continuous
        or item.full_direction_interval_degrees is None
        or item.physical_line_region is None
        or item.effective_physical_line_region is None
        for item in (top_binding, bottom_binding)
    ):
        return unavailable('scoped direct pair lacks same-Frame complete role support')

    projected_facts = []
    for original_fact in original.facts:
        binding = sequence.role_bindings[original_fact.role_index]
        native = (scope.domain.start if original_fact.role_index % 2 == 0
                  else scope.domain.end)
        if (binding is None or native is None
                or native.fact is None
                or native.fact.role_index != original_fact.role_index
                or native.fact.observation_id != original_fact.observation_id
                or binding.observation_id != original_fact.observation_id
                or native.observation.observation_id != binding.observation_id):
            return unavailable('scoped direct pair lost its same-Frame native fact')
        native_positions = frame_partial_native_edge_projection(
            binding,
            native,
            original_fact.support_trace_interval_px,
        )
        top_projected = frame_binding_projection(
            top_binding,
            cross.lane_reference_trace_px,
            native_positions,
        )
        bottom_projected = frame_binding_projection(
            bottom_binding,
            cross.lane_reference_trace_px,
            native_positions,
        )
        physical_domain = (
            None
            if top_projected.maximum >= bottom_projected.minimum
            else FiniteInterval(top_projected.maximum, bottom_projected.minimum)
        )
        old_domain = original_fact.guaranteed_aperture_interval_px
        if old_domain is None or physical_domain is None:
            projected_facts.append(
                replace(
                    original_fact,
                    guaranteed_aperture_interval_px=None,
                    state=EvidenceState.CONTRADICTED,
                    failure_kind=(
                        DirectRoleApertureDomainFailureKind.APERTURE_DOMAIN_COLLAPSED
                    ),
                )
            )
            continue
        lower = max(old_domain.minimum, physical_domain.minimum)
        upper = min(old_domain.maximum, physical_domain.maximum)
        if lower >= upper:
            projected_facts.append(
                replace(
                    original_fact,
                    guaranteed_aperture_interval_px=None,
                    state=EvidenceState.CONTRADICTED,
                    failure_kind=(
                        DirectRoleApertureDomainFailureKind.APERTURE_DOMAIN_COLLAPSED
                    ),
                )
            )
            continue
        domain = FiniteInterval(lower, upper)
        contained = (
            domain.contains(original_fact.support_trace_interval_px.minimum,
                            epsilon=1.0e-9)
            and domain.contains(original_fact.support_trace_interval_px.maximum,
                                epsilon=1.0e-9)
        )
        projected_facts.append(
            replace(
                original_fact,
                guaranteed_aperture_interval_px=domain,
                state=(EvidenceState.SUPPORTED
                       if contained else EvidenceState.CONTRADICTED),
                failure_kind=(
                    None
                    if contained
                    else DirectRoleApertureDomainFailureKind
                    .SUPPORT_OUTSIDE_APERTURE_DOMAIN
                ),
            )
        )

    facts = tuple(projected_facts)
    contradicted = tuple(
        item.role_index for item in facts
        if item.state == EvidenceState.CONTRADICTED
    )
    state = (
        EvidenceState.CONTRADICTED
        if contradicted
        else EvidenceState.SUPPORTED
    )
    reason = (
        'scoped native physical edge leaves the guaranteed aperture domain at '
        + ', '.join(map(str, contradicted))
        if contradicted
        else None
    )
    return DirectRoleApertureDomainAuthority(
        state,
        facts,
        tuple(item.role_index for item in facts if item.state != EvidenceState.SUPPORTED),
        reason,
    )


def frame_partial_role_aperture_authority(sequence,direct,scope,cross,height_calibration,measured_contacts=()):
    """Qualify only this Frame's original partial roles with independent facts."""
    if (not isinstance(scope,PhotoFrameMeasurementScope)
            or not scope.domain.matches_sequence(sequence)):
        raise ValueError('partial-role aperture proof borrowed another Frame interpretation')
    if (cross.measurement_scope_id != scope.scope_id
            and not (cross.direct_pair and cross.measurement_scope_id is None)):
        raise ValueError('partial-role aperture proof borrowed another Frame interpretation')
    first=2*(scope.domain.frame_ordinal-1)
    relevant=tuple(fact for fact in direct.facts if first<=fact.role_index<first+2)
    required=tuple(fact for fact in relevant if DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR in fact.bases)
    if not required:
        return None
    for fact in required:
        native=scope.domain.start if fact.role_index%2==0 else scope.domain.end
        if native is None or native.fact!=fact:
            raise ValueError('partial-role aperture proof changed its complete original role fact')
    unsupported_relevant=tuple(fact.role_index for fact in relevant if fact.state!=EvidenceState.SUPPORTED)
    subset_state=(EvidenceState.CONTRADICTED if any(fact.state==EvidenceState.CONTRADICTED for fact in relevant)
                  else EvidenceState.UNAVAILABLE if unsupported_relevant else EvidenceState.SUPPORTED)
    subset=DirectRoleBindingAuthority(subset_state,relevant,unsupported_relevant,
        None if not unsupported_relevant else direct.reason)
    if cross.direct_pair:
        original = assess_direct_role_aperture_domain_authority(sequence,cross,subset)
        return _scoped_direct_pair_physical_authority(
            sequence,
            scope,
            cross,
            original,
        )
    independent=(isinstance(height_calibration,NativePhotoFrameHeightCalibration)
        and scope in height_calibration.frame_scopes
        and len(set(height_calibration.donor_frame_ordinals)-{scope.domain.frame_ordinal})>=2)
    anchor=cross.direct_bindings[0] if len(cross.direct_bindings)==1 else None
    independent_anchor=(anchor is not None and anchor.evidence==CrossEvidence.DIRECT
        and anchor.has_aperture_role_authority and anchor.independent_support_region_count==3
        and anchor.effective_source_spanning_continuous and anchor.measurement_scope_id==scope.scope_id)
    independent=independent and independent_anchor
    facts=[]
    height_identities=() if not independent else tuple(dict.fromkeys((anchor.observation_id,
        *(identity for pair in height_calibration.member_observation_pairs for identity in pair))))
    for fact in required:
        binding=sequence.role_bindings[fact.role_index]
        if binding is None or binding.observation_id!=fact.observation_id or not fact.trace_coordinates_px:
            raise ValueError('partial-role aperture proof lost its original selected binding')
        traces=FiniteInterval(float(min(fact.trace_coordinates_px))-PIXEL_CENTER_HALF_EXTENT_PX,
                              float(max(fact.trace_coordinates_px))+PIXEL_CENTER_HALF_EXTENT_PX)
        domain=None;basis=None
        identities=height_identities
        state=EvidenceState.UNAVAILABLE
        failure=DirectRoleApertureDomainFailureKind.TWO_SIDED_CROSS_DOMAIN_UNAVAILABLE
        native=scope.domain.start if fact.role_index%2==0 else scope.domain.end
        contact=native.partial_contact
        if contact is None and measured_contacts:
            peer = fact.role_index + 1 if fact.role_index % 2 else fact.role_index - 1
            other = sequence.role_bindings[peer] if 0 <= peer < len(sequence.role_bindings) else None
            same_pair = tuple(proof for proof in measured_contacts if other is not None
                and (proof.observation_id,proof.other_observation_id)==(binding.observation_id,other.observation_id))
            if len(same_pair) == 1:
                contact, = same_pair
        if independent:
            if (native is None or native.observation.observation_id!=binding.observation_id
                    or native.fact!=fact):
                raise ValueError('partial-role aperture proof lost its unchanged native edge')
            # Containment concerns every original observed trace in this
            # partial edge, not an extrapolation to unobserved source tails.
            # The span comes only from the unchanged role fact above; no
            # candidate, fitted H or favorable trace subset chooses it.
            height=height_calibration.height_px
            # Keep the prior role-full aperture guarantee, then intersect it
            # with the complete native edge/joint projection. Neither source
            # can widen the other or erase an original physical state.
            old_domain = _partial_cross_guaranteed_aperture(
                anchor,
                cross.lane_reference_trace_px,
                binding.full_position_interval_px,
                height,
            )
            native_positions = frame_partial_native_edge_projection(
                binding,
                native,
                traces,
            )
            physical_domain = _partial_cross_guaranteed_aperture(
                anchor,
                cross.lane_reference_trace_px,
                native_positions,
                height,
            )
            basis=DirectRoleApertureDomainBasis.INDEPENDENT_NATIVE_FRAME_HEIGHT
            if old_domain is None or physical_domain is None:
                state=EvidenceState.CONTRADICTED
                failure=DirectRoleApertureDomainFailureKind.APERTURE_DOMAIN_COLLAPSED
            else:
                lower=max(old_domain.minimum,physical_domain.minimum)
                upper=min(old_domain.maximum,physical_domain.maximum)
                if lower>=upper:
                    state=EvidenceState.CONTRADICTED
                    failure=DirectRoleApertureDomainFailureKind.APERTURE_DOMAIN_COLLAPSED
                else:
                    domain=FiniteInterval(lower,upper)
                    contained=domain.contains(traces.minimum,epsilon=1e-9) and domain.contains(traces.maximum,epsilon=1e-9)
                    state=EvidenceState.SUPPORTED if contained else EvidenceState.CONTRADICTED
                    failure=None if contained else DirectRoleApertureDomainFailureKind.SUPPORT_OUTSIDE_APERTURE_DOMAIN
        elif independent_anchor and contact is not None:
            # Pair contact covers the original partial edge's traces. The
            # observed short side still independently restricts that support.
            observed=contact.trace_extent_px
            native_positions=frame_partial_native_edge_projection(binding,native,traces)
            projected=frame_binding_projection(anchor,cross.lane_reference_trace_px,native_positions)
            lower=max(observed.minimum,projected.maximum) if anchor.role==BoundaryRole.TOP else observed.minimum
            upper=min(observed.maximum,projected.minimum) if anchor.role==BoundaryRole.BOTTOM else observed.maximum
            if lower<traces.minimum<traces.maximum<upper:
                domain=FiniteInterval(lower,upper)
                basis=DirectRoleApertureDomainBasis.CONNECTED_NATIVE_SEPARATOR
                identities=(anchor.observation_id,)
                state=EvidenceState.SUPPORTED
                failure=None
        facts.append(DirectRoleApertureDomainFact(fact.role_index,fact.observation_id,binding.full_position_interval_px,
            traces,domain,basis,identities,state,failure))
    unsupported=tuple(fact.role_index for fact in facts if fact.state!=EvidenceState.SUPPORTED)
    state=(EvidenceState.CONTRADICTED if any(fact.state==EvidenceState.CONTRADICTED for fact in facts)
           else EvidenceState.UNAVAILABLE if unsupported else EvidenceState.SUPPORTED)
    return DirectRoleApertureDomainAuthority(state,tuple(facts),unsupported,
        None if not unsupported else 'partial native roles lack independent same-Frame aperture containment')
