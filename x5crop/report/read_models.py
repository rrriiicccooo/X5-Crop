from __future__ import annotations

from collections import OrderedDict
from dataclasses import fields, is_dataclass
from enum import Enum
from functools import lru_cache
from typing import Any

from ..detection.gate_checks import GateCheck
from ..detection.photo_geometry.line_observations import PhotoBoundaryObservation
from ..detection.photo_geometry.measurement_model import (
    BroadMaterialTraceObservation, CrossHeightTransitionRegionObservation, NativeBackgroundTexture,
    NativeBackgroundTextureQuery, PhotoBoundaryMeasurementSet, PhotoBoundaryTransition,
)
from ..detection.photo_geometry.output_model import CommonOutputFootprint, OutputFootprint
from ..detection.photo_geometry.template_adjacency_coverage import AdjacencyTraceCoverage
from ..detection.photo_geometry.template_cross_model import CrossFit
from ..detection.photo_geometry.transition_peak_source import TransitionPeakGroupSource, TransitionPeakReference
from ..detection.photo_geometry.template_measurement_plan_model import MAX_REGISTERED_QUERIES
from ..domain import Box, FiniteInterval, ObservationId, PositiveInterval


_SCALAR_TYPES = frozenset((str, int, float, bool, type(None), ObservationId))
_INTERVAL_TYPES = frozenset((FiniteInterval, PositiveInterval))
_REPLAY_MODELS = frozenset((CommonOutputFootprint, OutputFootprint, PhotoBoundaryObservation, CrossFit))
_MAX_REPLAY_TEMPLATES = 1024
_MAX_LOCAL_TEMPLATES = 4096
_CONTAINER_TYPES = frozenset((dict, list))
_MEASUREMENT_ROWS = frozenset((
    PhotoBoundaryTransition, CrossHeightTransitionRegionObservation, BroadMaterialTraceObservation,
    NativeBackgroundTextureQuery, NativeBackgroundTexture, TransitionPeakGroupSource, TransitionPeakReference,
))


@lru_cache(maxsize=256)
def _model_layout(model_type: type):
    """Cache class metadata only, in the original conversion precedence."""
    if issubclass(model_type,bytes):return 'bytes',False,()
    if issubclass(model_type,Enum):return 'enum',False,()
    if is_dataclass(model_type):
        return ('model',model_type.__dataclass_params__.frozen,
                tuple(field.name for field in fields(model_type) if not field.name.startswith('_')))
    if issubclass(model_type,dict):return 'dict',False,()
    if issubclass(model_type,(list,tuple)):return 'sequence',False,()
    return 'opaque',False,()


def typed_read_model(value: Any) -> Any:
    """Return independently mutable branches, preserving opaque leaves."""
    return _convert_read_model(value, share_frozen_templates=False)[0]


def _report_write_view(value: Any) -> Any:
    """Owned JSON/CSV snapshot; consumers must only read this private view.

    It has exactly the public projection's values and conversion rules, but
    repeated frozen facts may share converted containers within this call.
    No raw model is retained in place of a converted model, and mutable input
    containers are still copied. The existing opaque-leaf policy is unchanged.
    """
    return _convert_read_model(value, share_frozen_templates=True)[0]


def _report_write_view_with_marker_presence(value: Any, member: Enum, model: type) -> tuple[Any, bool]:
    """Check for source-replay markers during the same typed conversion."""
    return _convert_read_model(value, share_frozen_templates=True, watched_enum=member, watched_model=model)


def _convert_read_model(
    value: Any, *, share_frozen_templates: bool, watched_enum: Enum | None = None,
    watched_model: type | None = None,
) -> tuple[Any, bool]:
    # One call-local bounded template memo. Public projections copy on hits;
    # the private write-only snapshot can retain the same converted template.
    memo: OrderedDict[int, tuple[object, dict[str, Any] | list[Any]]] = OrderedDict()
    registered_measurements: dict[int, tuple[object, dict[str, Any]]] = {}
    replay: dict[int, tuple[object, dict[str, Any] | list[Any]]] = {}
    opaque_containers: set[int] = set()
    marker_seen = False

    def copy_tree(item):
        kind = type(item)
        if kind is dict and id(item) not in opaque_containers:
            result = item.copy()
            for key, child in item.items():
                child_type = type(child)
                if child_type is dict or child_type is list:
                    result[key] = copy_tree(child)
            return result
        if kind is list and id(item) not in opaque_containers:
            return [copy_tree(child) if type(child) in _CONTAINER_TYPES else child for child in item]
        return item

    def convert(item):
        nonlocal marker_seen
        item_type = type(item)
        if item_type in _SCALAR_TYPES:
            return item
        if item_type is Box and (type(item.left) is int and type(item.top) is int
                                 and type(item.right) is int and type(item.bottom) is int):
            if item_type is watched_model:
                marker_seen = True
            return {"left": item.left, "top": item.top, "right": item.right, "bottom": item.bottom}
        if item_type in _INTERVAL_TYPES:
            # Fixed value objects have only these two public fields. A fresh
            # leaf dict is cheaper than occupying a frozen graph memo slot.
            minimum, maximum = item.minimum, item.maximum
            return {"minimum": minimum if type(minimum) in _SCALAR_TYPES else convert(minimum),
                    "maximum": maximum if type(maximum) in _SCALAR_TYPES else convert(maximum)}
        # Exact built-in containers have no model fields. Subclasses still
        # use the original dataclass-before-container conversion precedence.
        if item_type is tuple or item_type is list:
            # Phase and adjacency assessments can use the same immutable
            # trace vector even when their inference permissions differ.
            if (share_frozen_templates and item_type is tuple and len(item) > 1
                    and type(item[0]) in (FiniteInterval, AdjacencyTraceCoverage)):
                key = id(item)
                row_type = type(item[0])
                # Coverage is shared locally within a member. Use the
                # ordinary LRU, leaving long-distance replay slots intact.
                cache = memo if row_type is AdjacencyTraceCoverage else replay
                previous = cache.get(key)
                if previous is not None and previous[0] is item:
                    if cache is memo:
                        memo.move_to_end(key)
                    return previous[1]
                result = [convert(child) for child in item]
                if all(type(child) is row_type for child in item):
                    if cache is memo:
                        memo[key] = item, result
                        if len(memo) > _MAX_LOCAL_TEMPLATES:
                            memo.popitem(last=False)
                    elif len(replay) < _MAX_REPLAY_TEMPLATES:
                        replay[key] = item, result
                return result
            return [child if type(child) in _SCALAR_TYPES else convert(child) for child in item]
        if item_type is dict:
            return {str(key): child if type(child) in _SCALAR_TYPES else convert(child)
                    for key, child in item.items()}
        kind,frozen,names = _model_layout(item_type)
        if kind == 'bytes':
            return f"<bytes:{len(item)}>"
        if kind == 'enum':
            if item is watched_enum:
                marker_seen = True
            result = item.value
            if type(result) in (dict, list):
                opaque_containers.add(id(result))
            return result
        if kind == 'model':
            if isinstance(item,type):return item
            if item_type is watched_model:
                marker_seen = True
            # Registered measurements are already memoized as a whole.
            # Thousands of distinct rows would evict the shared parents.
            # Only project declared fields, never cached properties.
            if share_frozen_templates and item_type in _MEASUREMENT_ROWS:
                values = item.__dict__
                return {name: child if type(child := values[name]) in _SCALAR_TYPES else convert(child)
                        for name in names}
            key = id(item)
            registered = share_frozen_templates and item_type is PhotoBoundaryMeasurementSet
            repeated = share_frozen_templates and item_type in _REPLAY_MODELS
            if repeated:
                previous = replay.get(key)
                if previous is not None and previous[0] is item:
                    return previous[1]
            if registered:
                previous = registered_measurements.get(key)
                if previous is not None and previous[0] is item:
                    return previous[1]
            previous = memo.get(key)
            if previous is not None and previous[0] is item:
                memo.move_to_end(key)
                return previous[1] if share_frozen_templates else copy_tree(previous[1])
            result = {name: child if type(child := getattr(item, name)) in _SCALAR_TYPES else convert(child)
                      for name in names}
            if registered and len(registered_measurements) < MAX_REGISTERED_QUERIES:
                # A second proof may reference this complete measurement
                # after thousands of descendant transitions evict the LRU.
                registered_measurements[key] = item, result
            elif repeated and len(replay) < _MAX_REPLAY_TEMPLATES:
                # The original registration and the final output can be
                # separated by thousands of unrelated historical facts.
                replay[key] = item, result
            elif frozen:
                memo[key] = item, result
                if len(memo) > _MAX_LOCAL_TEMPLATES:
                    memo.popitem(last=False)
            return result
        if kind == 'dict':
            return {str(key): child if type(child) in _SCALAR_TYPES else convert(child)
                    for key, child in item.items()}
        if kind == 'sequence':
            return [child if type(child) in _SCALAR_TYPES else convert(child) for child in item]
        return item

    try:
        converted = convert(value)
        return converted, marker_seen
    finally:
        # Recursive closures would otherwise pin both the typed inputs and
        # their projected trees until a cyclic collection, even on success.
        del convert, copy_tree


def gate_check_read_model(check: GateCheck) -> dict[str, Any]:
    return {
        "code": check.code,
        "stage": check.stage.value,
        "state": check.state.value,
        "gap": None if check.gap is None else check.gap.value,
        "failure": typed_read_model(check.failure),
        "final_review_reason": check.final_review_reason,
        "evaluated": bool(check.evaluated),
        "blocks": bool(check.blocks),
    }


def gate_read_model(gate: Any) -> dict[str, Any]:
    return {
        "passed": bool(gate.passed),
        "checks": [
            gate_check_read_model(check)
            for check in gate.checks
        ],
    }
