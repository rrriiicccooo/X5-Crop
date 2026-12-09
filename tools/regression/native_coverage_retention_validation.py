"""Replay native coverage identities from complete ordinary report parents.

Only regression/report validation runs these numerical owners. Production
DTO construction and detection never repeat fitting or membership searches.
"""

from dataclasses import replace

from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementSet
from x5crop.detection.photo_geometry.model import QueryPurpose
from x5crop.detection.photo_geometry.native_photo_peak_association import native_photo_peak_origins_complete
from x5crop.detection.photo_geometry.template_cross_model import CrossBoundaryFamilyUse
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossCollection, PhotoFrameCrossRegistrationStage,
)
from x5crop.detection.photo_geometry.template_photo_frame_measurement import PhotoFrameMeasurementView
from x5crop.detection.photo_geometry.template_photo_frame_registration import (
    prepare_photo_frame_cross_measurements, register_prepared_photo_frame_cross,
)
from x5crop.detection.photo_geometry.template_registration import apply_coherent_cross_roles
from x5crop.detection.photo_geometry.transition_peak_validation import validate_peak_source_measurements
from x5crop.report.summary import (
    complete_native_coverage_measurements, contains_native_coverage_replay,
    existing_native_coverage_measurements,
)
from x5crop.run_local_identity import source_identity_scope


def _needs_replay(registration):
    return bool(registration.registered.native_path_fits) or any(
        family.use == CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION
        for family in registration.registered.family_resolutions)


def _ordinary_roots(lane):
    """Read every independent stage/batch copy, never deduplicating scope IDs."""
    pending = [(lane, False)]
    seen = set()
    while pending:
        value, in_root = pending.pop()
        key = (id(value), in_root)
        if type(value) not in (dict, list, tuple) or key in seen:
            continue
        seen.add(key)
        if isinstance(value, dict):
            if {'budget', 'frame_scopes', 'registrations', 'work'}.issubset(value):
                if contains_native_coverage_replay(value):
                    kind = (PhotoFrameCrossCollection if 'interpretation_scope' in value
                            else PhotoFrameCrossRegistrationStage)
                    yield value, kind
                in_root = True
            if not in_root and (value.get('native_path_fits')
                    or value.get('use') == CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION.value):
                raise ValueError('ordinary native coverage retention lost its complete stage or batch parent')
            pending.extend((child, in_root) for child in value.values())
        else:
            pending.extend((child, in_root) for child in value)


def _parents(lane, *, read_proof, source_id, source_extent):
    existing = existing_native_coverage_measurements(lane)
    fallback = lane.get('native_coverage_replay_measurements')
    if existing is not None:
        if fallback is not None:
            raise ValueError('ordinary native coverage replay duplicated its existing measurement owner')
        raw = existing
    else:
        if (not isinstance(fallback, (list, tuple)) or len(fallback) != 3
                or any(not isinstance(value, dict) for value in fallback)):
            raise ValueError('ordinary native coverage fallback must contain exactly three original measurement parents')
        raw = complete_native_coverage_measurements(fallback)
        if raw is None:
            raise ValueError('ordinary native coverage replay lost its complete baseline and two corridor parents')
    parents = tuple(read_proof(value, PhotoBoundaryMeasurementSet) for value in raw)
    if (len({parent.query.query_id for parent in parents}) != 3
            or any(parent.query.lane_id != lane['lane_id'] for parent in parents)):
        raise ValueError('ordinary native coverage measurement changed its original lane or query')
    if not parents[0].peak_trace_sources or not all(native_photo_peak_origins_complete(parent) for parent in parents[1:]):
        raise ValueError('ordinary native coverage replay requires complete captured original peak sources')
    validate_peak_source_measurements(parents, source_id=source_id, source_extent=source_extent)
    return parents


def _replay(registration, maximum_runs, parents):
    scope = registration.scope
    by_purpose = {parent.query.purpose: parent for parent in parents}
    top_parent = by_purpose[QueryPurpose.TOP_CORRIDOR]
    bottom_parent = by_purpose[QueryPurpose.BOTTOM_CORRIDOR]
    if (top_parent.query != scope.original_top_query
            or bottom_parent.query != scope.original_bottom_query):
        raise ValueError('ordinary native coverage replay changed its original full query parents')
    top, bottom = (PhotoFrameMeasurementView(parent, scope.domain)
                   for parent in (top_parent, bottom_parent))
    admission = registration.membership_admission
    if admission is None:
        raise ValueError('ordinary native coverage replay lost its original registration admission')
    key = (scope.identity_prefix, scope.identity_key, scope.scope_id)
    with source_identity_scope(registered_keys=(key,)):
        prepared = prepare_photo_frame_cross_measurements(top, bottom)
        if prepared.scope != scope:
            raise ValueError('ordinary native coverage replay changed its original photo scope')
        replayed = register_prepared_photo_frame_cross(prepared,
            maximum_runs_per_role=maximum_runs,
            maximum_membership_visits=admission.initial_visit_budget,
            initial_retained_scope_prefix_bytes=admission.initial_retained_scope_prefix_bytes,
            maximum_membership_temporary_bytes=admission.available_temporary_bytes,
            maximum_membership_metadata_visits=admission.available_metadata_visits,
            native_fit_prefix=admission.native_fit_prefix)
        coherent = registration.registered.coherent_role_work
        if coherent is not None:
            replayed = replace(replayed, registered=apply_coherent_cross_roles(replayed.registered,
                top_measurement=top, bottom_measurement=bottom,
                maximum_value_visits=coherent.maximum_value_visits,
                maximum_temporary_bytes=coherent.maximum_temporary_bytes,
                persistent_input_bytes=coherent.persistent_input_bytes))
    return replayed


def validate_ordinary_native_coverage_retention(record, *, read_proof, source_extent):
    """Bind all new-use registrations to source/query facts without pixels.

    Replays are cached only by full scope and original call parameters within
    this lane's already validated complete parent triple. Every occurrence is
    still compared to the entire replayed registration, so changing a second
    same-scope copy cannot borrow the first copy's successful validation.
    """
    source_id = record['measurement']['source_id']
    for lane in record['photo_geometry']['lanes']:
        needed = contains_native_coverage_replay(lane)
        if not needed:
            if lane.get('native_coverage_replay_measurements') is not None:
                raise ValueError('ordinary native coverage replay retained unused measurement parents')
            continue
        parents = _parents(lane, read_proof=read_proof, source_id=source_id, source_extent=source_extent)
        cache = {}
        count = 0
        for raw, kind in _ordinary_roots(lane):
            root = read_proof(raw, kind)
            maximum_runs = root.budget.maximum_registered_runs_per_role
            registrations = (*root.registrations, *(assessment.registration
                for assessment in getattr(root, 'assessments', ())))
            for registration in registrations:
                if not _needs_replay(registration):
                    continue
                count += 1
                if registration.scope.domain.source_extent != source_extent:
                    raise ValueError('ordinary native coverage replay changed its source extent')
                coherent = registration.registered.coherent_role_work
                coherent_args = (None if coherent is None else
                    (coherent.maximum_value_visits, coherent.maximum_temporary_bytes, coherent.persistent_input_bytes))
                inputs = (registration.scope, maximum_runs, registration.membership_admission, coherent_args)
                bucket = cache.setdefault(registration.scope.scope_id, [])
                replayed = next((result for prior, result in bucket if prior == inputs), None)
                if replayed is None:
                    replayed = _replay(registration, maximum_runs, parents)
                    bucket.append((inputs, replayed))
                if replayed != registration:
                    raise ValueError('ordinary native coverage original producer replay changed registration geometry, receipts or work')
        if count == 0:
            raise ValueError('ordinary native coverage replay found no complete registered parent')
