"""Measure both texture directions at already registered native transitions."""

from ...domain import EvidenceState
from .measurement_model import (
    NATIVE_BACKGROUND_TEXTURE_REVISION, NATIVE_COHERENT_TEXTURE_REVISION, NativeBackgroundTexture,
    NativeBackgroundTextureQuery,
)
from .model import BoundaryAxis, QueryPurpose
from .native_texture_batch import plan_native_texture_batch
from .native_texture_profile import native_texture_profile
from .transition_peak_source import PEAK_REFERENCE_RETAINED_BYTES


NATIVE_BACKGROUND_TEXTURE_PURPOSES = frozenset((QueryPurpose.TOP_CORRIDOR,
    QueryPurpose.BOTTOM_CORRIDOR, QueryPurpose.SEQUENCE_ANCHOR_WINDOW))


def native_texture_planning_visits(count):
    # Linear query/group construction plus a conservative key-comparison
    # allowance for the complete sort, including an empty/failed plan.
    return 64 + 256 * count + 32 * count * max(1, count.bit_length())


def native_texture_batch_metadata_bytes(count, query_count):
    # Thirty-two retained query/result slots; another twenty-four slots cover
    # sorted keys/indices, run records, output and the original query index.
    return 256 * count + 192 * count + 64 * query_count


def _texture_kernel(query, spec):
    return (spec.local_window_px(query.boundary_axis_scale_px_per_mm.maximum),
            spec.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum),
            spec.local_window_px(query.trace_axis_scale_px_per_mm.maximum))


def _texture_query_at(source_extent, query, transition, kernel):
    if transition.texture_sample_coordinate_px is None:
        raise ValueError("native texture requires the original localized peak coordinate")
    return NativeBackgroundTextureQuery(query.query_id, query.boundary_axis,
        transition.trace_coordinate_px, transition.texture_sample_coordinate_px, source_extent, *kernel)


def native_background_texture_query(source_extent, query, transition, spec):
    return _texture_query_at(source_extent, query, transition, _texture_kernel(query, spec))


def native_background_texture_queries(source_extent, query, transitions, spec):
    kernel = _texture_kernel(query, spec)
    return tuple(_texture_query_at(source_extent, query, transition, kernel) for transition in transitions)


def measure_native_background_texture(field, query):
    if query.source_extent != field.source_extent:
        raise ValueError("native background texture belongs to a different source extent")
    if not query.observable:
        return NativeBackgroundTexture(query, EvidenceState.UNAVAILABLE, None, None,
            EvidenceState.UNAVAILABLE, None, None, NATIVE_COHERENT_TEXTURE_REVISION)
    box = query.requested_box
    patch = field.source_rgb[box.top:box.bottom, box.left:box.right]
    if query.boundary_axis == BoundaryAxis.X:
        patch = patch.transpose(1, 0, 2)
    if query.coherent_observable:
        from .native_coherent_texture import paired_native_texture_profiles
        texture, coherent = paired_native_texture_profiles(patch, query.gap_px)
    else:
        texture, coherent = native_texture_profile(patch), None
    center = query.window_px + query.gap_px + 1
    left_start, right_start = center-query.gap_px-query.window_px, center+query.gap_px
    coherent_count = query.window_px - 2 * query.gap_px
    coherent_left = coherent_right = None
    if query.coherent_observable:
        if coherent is None:
            raise ValueError("coherent native texture omitted an observable complete kernel")
        coherent_left = float(coherent[left_start:left_start+coherent_count].mean())
        coherent_right = float(coherent[right_start:right_start+coherent_count].mean())
    return NativeBackgroundTexture(query, EvidenceState.SUPPORTED,
        float(texture[center-query.gap_px-query.window_px:center-query.gap_px].mean()),
        float(texture[center+query.gap_px:center+query.gap_px+query.window_px].mean()),
        EvidenceState.SUPPORTED if query.coherent_observable else EvidenceState.UNAVAILABLE,
        coherent_left, coherent_right, NATIVE_COHERENT_TEXTURE_REVISION)


def validate_native_background_textures(measurement, source_extent, spec):
    coverage = measurement.coverage
    applicable = measurement.query.purpose in NATIVE_BACKGROUND_TEXTURE_PURPOSES
    if not applicable:
        if (any(t.native_background_texture is not None for t in measurement.transitions)
                or coverage.native_texture_query_count or coverage.native_texture_completed_count
                or coverage.native_texture_pixel_query_count or coverage.native_texture_bound_exceeded
                or coverage.native_texture_value_visit_bound):
            raise ValueError("native background texture belongs only to registered native windows")
        return
    if measurement.state != EvidenceState.SUPPORTED:
        if coverage.native_texture_completed_count or coverage.native_texture_pixel_query_count:
            raise ValueError("failed native texture batch exposed a completed prefix")
        if coverage.native_texture_value_visit_bound not in (
                0, native_texture_planning_visits(coverage.native_texture_query_count)):
            raise ValueError("failed native texture batch changed its planning work")
        return
    queries = []
    parent = measurement.query
    kernel = _texture_kernel(parent, spec)
    original_domain = parent.query_id, parent.boundary_axis, source_extent, *kernel, NATIVE_BACKGROUND_TEXTURE_REVISION
    for transition in measurement.transitions:
        if transition.texture_sample_coordinate_px is None:
            raise ValueError("native texture requires the original localized peak coordinate")
        evidence = transition.native_background_texture
        query = None if evidence is None else evidence.query
        if (type(query) is not NativeBackgroundTextureQuery
                or (query.query_id, query.boundary_axis, query.source_extent, query.window_px, query.gap_px,
                    query.trace_radius_px, query.basis) != original_domain
                or query.trace_coordinate_px != transition.trace_coordinate_px
                or query.boundary_coordinate_px != transition.texture_sample_coordinate_px
                or evidence.coherent_state is None
                or evidence.coherent_basis != NATIVE_COHERENT_TEXTURE_REVISION):
            raise ValueError("native background texture changed its complete registered pixel domain")
        queries.append(query)
    plan = plan_native_texture_batch(tuple(queries))
    if (not plan.numeric_domain_supported
            or coverage.native_texture_query_count != len(measurement.transitions)
            or coverage.native_texture_completed_count != len(measurement.transitions)
            or coverage.native_texture_pixel_query_count != plan.pixel_query_count
            or coverage.native_texture_value_visit_bound != native_texture_planning_visits(len(measurement.transitions))
            or coverage.peak_temporary_bytes < coverage.retained_bytes + plan.peak_temporary_bytes):
        raise ValueError("native background texture work receipt is incomplete")


def validate_native_background_texture_batches(measurements, source_extent, spec, *,
        existing_pixel_query_count=0, max_pixel_query_count, max_peak_temporary_bytes):
    """Rebuild live sibling prefixes from the complete registered ledger."""
    from .registered_measurement import registered_baseline_query_groups
    groups = registered_baseline_query_groups(tuple(m.query for m in measurements))
    by_id = {m.query.query_id: m for m in measurements}
    grouped = {q.query_id for baseline, windows in groups for q in (baseline, *windows)}
    prior = [m for m in measurements if m.query.query_id not in grouped]
    pixels = existing_pixel_query_count + sum(
        m.coverage.pixel_query_count - m.coverage.native_texture_pixel_query_count for m in measurements)
    for baseline, windows in sorted(groups, key=lambda g: g[0].purpose != QueryPurpose.CROSS_BASELINE):
        members = tuple(by_id[q.query_id] for q in (baseline, *windows))
        applicable = tuple(m for m in members if m.query.purpose in NATIVE_BACKGROUND_TEXTURE_PURPOSES
                           and (m.state == EvidenceState.SUPPORTED or m.coverage.native_texture_bound_exceeded))
        completed = tuple(m for m in applicable if not m.coverage.native_texture_bound_exceeded)
        failed = tuple(m for m in applicable if m.coverage.native_texture_bound_exceeded)
        if completed and failed:
            raise ValueError("native background texture batch exposed a completed prefix")
        for m in applicable:
            validate_native_background_textures(m, source_extent, spec)
        count = sum(m.coverage.native_texture_query_count for m in applicable)
        metadata = native_texture_batch_metadata_bytes(count, len(applicable))
        # A failed batch releases every selected raw/reference. Complete
        # source capture had a reference for every original raw; reconstruct
        # those live slots before testing the original admission, not after.
        original_source = sum(m.coverage.peak_source_retained_bytes
            + (PEAK_REFERENCE_RETAINED_BYTES * m.coverage.native_texture_query_count
               if m.coverage.native_texture_bound_exceeded and m.peak_source_groups else 0)
            for m in members)
        prefix = sum(m.coverage.retained_bytes for m in prior) + original_source
        planning = sum(native_texture_planning_visits(m.coverage.native_texture_query_count) for m in applicable)
        original_visits = (sum(m.coverage.value_visit_bound for m in prior)
                           + sum(m.coverage.peak_source_value_visit_bound for m in members))
        admitted = pixels + original_visits + planning <= max_pixel_query_count and prefix + metadata <= max_peak_temporary_bytes
        if any(m.coverage.native_texture_value_visit_bound != (
                native_texture_planning_visits(m.coverage.native_texture_query_count) if admitted else 0)
                for m in applicable):
            raise ValueError("native background texture changed its original planning admission")
        visits = sum(m.coverage.peak_source_value_visit_bound + m.coverage.native_texture_value_visit_bound
                     for m in (*prior, *members))
        new_pixels = sum(m.coverage.native_texture_pixel_query_count for m in members)
        if pixels + visits + new_pixels > max_pixel_query_count:
            raise ValueError("native background texture lost its sibling work prefix")
        if completed:
            scratch = max((plan_native_texture_batch(tuple(
                t.native_background_texture.query for t in m.transitions)).peak_temporary_bytes
                for m in completed), default=0)
            required = prefix + metadata + scratch
            if (not admitted or required > max_peak_temporary_bytes
                    or any(m.coverage.peak_temporary_bytes < required for m in completed)):
                raise ValueError("native background texture lost its sibling memory prefix")
        if failed and admitted and any(m.coverage.peak_temporary_bytes < prefix + metadata for m in failed):
            raise ValueError("failed native background texture lost its allocated planning memory")
        pixels += new_pixels
        prior.extend(members)
