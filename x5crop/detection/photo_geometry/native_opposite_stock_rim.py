"""Two measured faces of a sustained divider, independent of any proposed shared edge."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .broad_material_transition_measurement import broad_material_trace_support_qualified
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_film_material import _distance
from .native_stripe_face import _step_channels
from .robust_line_fit import physical_line_region


@dataclass(frozen=True, slots=True)
class OppositeRim:
    observation_id: ObservationId
    high: bool
    contacts: tuple[tuple[int, FiniteInterval], ...]
    position: FiniteInterval

    def __post_init__(self):
        traces = tuple(t for t, _ in self.contacts)
        if (not self.observation_id or not traces or tuple(sorted(set(traces))) != traces
                or self.position.minimum != min(r.minimum for _, r in self.contacts)
                or self.position.maximum != max(r.maximum for _, r in self.contacts)):
            raise ValueError("opposite stock face lost the envelope of its measured contacts")


@dataclass(frozen=True, slots=True)
class OppositeRimRead:
    high: bool
    additional_medians_hex: str
    face: OppositeRim | None = None

    def __post_init__(self):
        if self.face is not None and self.high != self.face.high:
            raise ValueError("opposite stock face changed sides")


def _opposite(rows, traces, edge, high, core, planes, exterior, radius, step, small, broad, reference, measured, identity):
    # Read the entire transition neighbourhood on the far side of the
    # independently confirmed wall. Do not traverse a detached island.
    window = 2*broad+1
    colors = rows[:, ::-1] if high else rows
    inside = _distance(colors, planes) == 0
    contacts, constraints = [], []
    for trace, row, mask in zip(traces, colors, inside, strict=True):
        if not mask[window:].all():
            return None
        limits = row[core:core+broad].max(axis=0)
        supported = []
        for k in range(window-broad, window+broad+1):
            flags = _step_channels(row, k, small, broad)
            if flags.bit_count() < 2 or not mask[k+1:window+broad+1].all():
                continue
            near = row[k-1-small:k-1]
            far = row[k-1-broad:k-1]
            bright = near.min(axis=0) > limits+NATIVE_CODE
            if (sum(bool(flags & (1 << c)) and bool(bright[c]) for c in range(3)) < 2
                    or np.any(np.median(near, axis=0) >= exterior-NATIVE_CODE)
                    or np.any(np.median(far, axis=0) >= exterior-NATIVE_CODE)):
                continue
            supported.append(k)
        if not supported:
            continue
        if supported[-1]-supported[0] > small*2 or any(
                not _step_channels(row, i, small, broad) for i in range(supported[0]+1, supported[-1])):
            return None
        sign = -1 if high else 1
        a, b = (edge+sign*(k-window)*step-.5 for k in (supported[0], supported[-1]))
        interval = FiniteInterval(min(a, b)-small*step, max(a, b)+small*step)
        contacts.append((trace, interval))
        constraints.extend((t, interval) for t in (trace-radius-.5, trace+radius+.5))
    selected = tuple(t for t, _ in contacts)
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    if (len(traces)-len(contacts) > SPEC.maximum_missing_lattice_steps
            or not broad_material_trace_support_qualified(traces, selected)
            or not selected[0]+radius+.5 < reference < selected[-1]-radius-.5
            or physical_line_region(tuple(constraints), slope, reference) is None):
        return None
    position = FiniteInterval(min(r.minimum for _, r in contacts), max(r.maximum for _, r in contacts))
    a, b = (measured, position) if high else (position, measured)
    if a.maximum+2*small*step >= b.minimum:
        return None
    return OppositeRim(identity, high, tuple(contacts), position)
