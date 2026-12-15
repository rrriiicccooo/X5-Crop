"""Conservative long-edge protection from a measured leader and following seams.

These are correlated, cross-height observations. They may invalidate a Review
window's preferred position, never a competing fit or an individual raw ray.
"""

from dataclasses import dataclass, replace

from ...domain import EvidenceState, FiniteInterval
from .measurement_model import CrossHeightTransitionRegionObservation
from .native_guarded_leader import GuardedLeaderSequence, protect_guarded_leader
from .model import (
    BoundaryAxis, BoundaryEvidenceState, MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    QueryPurpose, SPATIAL_SUPPORT_REGION_COUNT,
)
from .observation_types import SeparatorBandMeasurementBasis, SeparatorBandObservation, SeparatorMaterialPolarity
from .output_model import OutputBoundaryUse
from .trace_support import PIXEL_CENTER_HALF_EXTENT_PX


@dataclass(frozen=True, slots=True)
class RegisteredDarkBand:
    material: SeparatorBandObservation
    readings: tuple[CrossHeightTransitionRegionObservation, ...]


@dataclass(frozen=True, slots=True)
class OriginalLeaderWindow:
    geometry_id: str
    mandatory: tuple[tuple[float, float], ...]
    budget: EvidenceState


@dataclass(frozen=True, slots=True)
class LeaderReviewInput:
    source_id: str
    origin_query_id: str
    query_count: int
    band_count: int
    bands: tuple[RegisteredDarkBand, ...]
    guarded: GuardedLeaderSequence | None = None
    originals: tuple[OriginalLeaderWindow, ...] = ()


def original_leader_windows(outputs, budgets):
    return tuple(OriginalLeaderWindow(o.geometry_id, o.mandatory_source_footprint, b.state)
                 for o, b in zip(outputs, budgets, strict=True))


def _registered(band):
    return (band.measurement_basis == SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE
            and band.material_polarity == SeparatorMaterialPolarity.DARK
            and band.evidence_state == BoundaryEvidenceState.SUPPORT
            and band.material_support_region_count >= MINIMUM_INDEPENDENT_SUPPORT_REGIONS
            and len(band.transition_ids) == 2 * SPATIAL_SUPPORT_REGION_COUNT)


def leader_input(prepared, source_id, materials, transitions, *, guarded=None):
    queries = prepared.phase_input.sequence_measurement_sets
    origin = []
    for item in queries:
        query = item.query
        if (not item.coverage.complete or item.state != EvidenceState.SUPPORTED
                or query.purpose != QueryPurpose.SEQUENCE_ANCHOR_WINDOW
                or query.boundary_axis != prepared.width_axis or query.lane_id != prepared.lane.domain.lane_id):
            return None
        if all(interval.minimum == 0 for interval in query.search_intervals_px):
            origin.append(query.query_id)
    if len(origin) != 1:
        return None
    bands = tuple(RegisteredDarkBand(band, tuple(transitions[str(i)] for i in band.transition_ids))
                  for band in materials if _registered(band))
    return LeaderReviewInput(source_id, origin[0], len(queries), len(materials), bands, guarded)


def _faces(record):
    """Validate the actual signed pair separately in every spatial region."""
    band, rows = record.material, record.readings
    if (not _registered(band) or tuple(row.transition_id for row in rows) != band.transition_ids
            or len(set(band.transition_ids)) != len(rows)):
        raise ValueError('leader Review changed the measured dark band or its source regions')
    left = tuple(sorted((row for row in rows if row.polarity == -1), key=lambda row: row.spatial_region_index))
    right = tuple(sorted((row for row in rows if row.polarity == 1), key=lambda row: row.spatial_region_index))
    if (len(left) != SPATIAL_SUPPORT_REGION_COUNT or len(right) != len(left)
            or len({r.query_id for r in left}) != 1 or len({r.query_id for r in right}) != 1):
        return None
    if any(a.contributing_trace_coordinates_px[-1] >= b.contributing_trace_coordinates_px[0]
           for a, b in zip(left, left[1:])):
        return None
    for i, (a, b) in enumerate(zip(left, right, strict=True)):
        if (a.spatial_region_index != i or b.spatial_region_index != i
                or a.contributing_trace_coordinates_px != b.contributing_trace_coordinates_px
                or a.trace_coordinate_px != b.trace_coordinate_px
                or a.physical_position_interval_px.maximum > b.physical_position_interval_px.minimum
                or a.right_tone_mean + 1 >= a.left_tone_mean or b.left_tone_mean + 1 >= b.right_tone_mean
                or any(2 * t.polarity_support_count <= len(t.contributing_trace_coordinates_px) for t in (a, b))):
            return None
    return left, right


def _leader(pair, origin, width):
    left, right = pair
    # The first scan-facing plateau must be brighter than the interior on
    # every trace, and mutually consistent to within texture + one tone code.
    return (left[0].query_id == origin
            and max(t.physical_position_interval_px.maximum for t in right) < width.minimum
            and max(t.left_tone_mean - t.left_texture_mean for t in left)
                <= min(t.left_tone_mean + t.left_texture_mean for t in left) + 1
            and min(t.left_tone_mean - t.left_texture_mean for t in left)
                > max(t.right_tone_mean + t.right_texture_mean for t in right) + 1)


def _advance(start, pair, width, pitch, previous):
    """Project a whole prefix, retaining the same width and each actual pitch.

    The current start lies in [a,b] AND [c-W,d-W]. These four bounds stay
    closed under interval addition and intersection. A seam therefore cannot
    use one start for the preceding pitch and another for the next width.
    """
    end, following = pair
    if end[0].query_id != following[0].query_id:
        return None
    lo, hi = width.minimum, width.maximum
    domains = []
    for i, (s, e, f) in enumerate(zip(start, end, following, strict=True)):
        if s.contributing_trace_coordinates_px != e.contributing_trace_coordinates_px:
            return None
        bounds = s.physical_position_interval_px
        measured = e.physical_position_interval_px
        nxt = f.physical_position_interval_px
        a, b = bounds.minimum, bounds.maximum
        c, d = measured.minimum, measured.maximum
        if previous:
            x, y, u, v = previous[i]
            a, b, c, d = max(x, a), min(y, b), max(u, c), min(v, d)
        if a > b or c > d:
            return None
        lo, hi = max(lo, c - b), min(hi, d - a)
        a, b = max(nxt.minimum, a + pitch.minimum), min(nxt.maximum, b + pitch.maximum)
        c, d = c + pitch.minimum, d + pitch.maximum
        if a > b:
            return None
        lo, hi = max(lo, c - b), min(hi, d - a)
        if lo > hi:
            return None
        domains.append((a, b, c, d))
    return FiniteInterval(lo, hi), tuple(domains)


def leading_sequence(proof, template):
    if (not proof.source_id or not proof.origin_query_id or proof.query_count < 1
            or proof.band_count < len(proof.bands) or template.direction != 1):
        return ()
    pairs = tuple(pair for band in proof.bands if (pair := _faces(band)) is not None)
    width = template.frame_width_px
    leaders = [pair for pair in pairs if _leader(pair, proof.origin_query_id, width)]
    if len(leaders) != 1:
        return ()
    path = [leaders[0]]
    previous = ()
    for _ in range(template.count - 1):
        options = [(pair, state) for pair in pairs
                   if (state := _advance(path[-1][1], pair, width, template.pitch_px, previous)) is not None]
        if not options:
            break
        if len(options) != 1:
            return ()
        pair, (width, previous) = options[0]
        path.append(pair)
    return tuple(path) if len(path) > 1 else ()


def _corners(face, axis):
    half = PIXEL_CENTER_HALF_EXTENT_PX
    for row in face:
        interval = row.physical_position_interval_px
        for x in (interval.minimum - half, interval.maximum + half):
            for t in (row.contributing_trace_coordinates_px[0] - half,
                      row.contributing_trace_coordinates_px[-1] + half):
                yield (x, t) if axis == BoundaryAxis.X else (t, x)


def protect_leading_sequence(parent, outputs, proof):
    from .template_output import protect_review_aperture, template_direct_use_budget_assessment

    if (parent.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or len(outputs) != parent.output_slot_count or parent.sequence_fit.template.count != len(outputs)
            or any(o.native_compartment_protection is not None or o.compartment_window is not None
                   or o.raster_axis_long_start_px is not None for o in outputs)):
        return None
    path = leading_sequence(proof, parent.sequence_fit.template)
    if not path:
        return protect_guarded_leader(parent, outputs, proof.guarded, proof.source_id)
    axis = parent.width_axis
    k = 0 if axis == BoundaryAxis.X else 1
    # A registered first end must actually contradict the requested window,
    # before adding pixel-cell protection. Never rank an already covered fit.
    if max(t.physical_position_interval_px.maximum for t in path[1][0]) <= max(
            p[k] for p in outputs[0].requested_source_footprint):
        return None
    contacts = [[] for _ in outputs]
    for i, (end, start) in enumerate(path):
        if i:
            contacts[i-1].extend(_corners(end, axis))
        contacts[i].extend(_corners(start, axis))
    updated = tuple(protect_review_aperture(parent, output, points, balance_width=True)
                    for output, points in zip(outputs, contacts, strict=True))
    budgets = tuple(template_direct_use_budget_assessment(parent, output) for output in updated)
    return updated, budgets


def leader_cost(query_count, band_count, outputs):
    n = len(outputs)
    v = sum(len(o.mandatory_source_footprint) for o in outputs)
    units = 8192 + 1024 * query_count + (1024 + 256 * n) * band_count + 256 * (n*n + v) + 16384 * n
    retained = 4096 + 1024 * band_count + 8192 * n + 128 * v
    return units, retained + 32768 + 1024 * (band_count + v) + 131072 * n, retained


def review_leading_sequence(qualification, proposal, parent, prepared, batch, attempt, source_id, *, phase_bytes=0):
    from .template_acceptability_features import build_placement_acceptability_features
    from .template_runtime_model import photo_frame_post_gate_retained_byte_bound

    work = qualification.work
    if (parent is None or proposal is None or proposal.placement_id != parent.placement_id
            or not proposal.output_footprints or parent.output_slot_count < 2
            or parent.cross_fit.boundary_use != OutputBoundaryUse.APERTURE_PAIR
            or parent.sequence_fit.template.direction != 1 or qualification.evidence is not None
            or qualification.scanner_stock_attempt is not None or work.retained_byte_bound
            or work.inferred_rim_work_bound):
        return qualification, proposal
    outputs = proposal.output_footprints
    units, temporary, retained = leader_cost(len(prepared.phase_input.sequence_measurement_sets),
                                              len(prepared.raw_material_bands), outputs)
    peak = photo_frame_post_gate_retained_byte_bound(batch, attempt) + phase_bytes + temporary
    if units + work.work_units > work.maximum_work_units or peak > work.maximum_temporary_bytes:
        return qualification, proposal
    work = replace(work, leader_work_bound=units, peak_temporary_byte_bound=max(work.peak_temporary_byte_bound, peak))
    raster = prepared.guarded_raster_ordinals
    proof = leader_input(prepared, source_id, prepared.raw_material_bands, prepared.transition_by_id,
                         guarded=None if raster is None else raster.measured_leader)
    result = None if proof is None else protect_leading_sequence(parent, outputs, proof)
    if result is None:
        return replace(qualification, work=work), proposal
    updated, budgets = result
    proof = replace(proof, originals=original_leader_windows(outputs, proposal.direct_use_budget_assessments))
    features = build_placement_acceptability_features(parent, updated, budgets)
    return (replace(qualification, work=replace(work, retained_byte_bound=retained), leader_review=proof),
            replace(proposal, output_footprints=updated, direct_use_budget_assessments=budgets,
                    acceptability_features=features))
