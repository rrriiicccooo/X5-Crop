"""Locate stock probes in broad dark runs without assigning any photo edge from brightness."""

from dataclasses import dataclass

from ...domain import ObservationId
from ...formats import OUTPUT_PROTECTION_SPEC
from .native_compartment_work import NativeCompartmentStage
from .observation_types import BoundaryEdgeMeasurementBasis


@dataclass(frozen=True, slots=True)
class SignedStripePlan:
    """Closed runs, including unused ones. Only the sampled cores can supply material evidence."""

    runs: tuple[tuple[int, int], ...]
    signed_parents: tuple[tuple[ObservationId, ...], ...]
    probes: tuple[tuple[int, int], ...]

    def __post_init__(self):
        marked = tuple(band for band, keys in zip(self.runs, self.signed_parents, strict=True) if keys)
        keys = tuple(k for row in self.signed_parents for k in row)
        if (not marked or len(set(keys)) != len(keys) or len(marked) != len(self.probes)
                or any(a[1] >= b[0] for a, b in zip(self.runs, self.runs[1:]))
                or any(not lo <= a < b <= hi for (a, b), (lo, hi) in zip(self.probes, marked, strict=True))):
            raise ValueError("signed stock probes lost the original closed runs or reused a native face")

    def contact_cores(self, original, local, gap):
        """For a borrowed sampling width, measure both flanks over another local kernel."""
        marked = (run for run, row in zip(self.runs, self.signed_parents, strict=True) if row)
        return tuple((max(a+gap, first-local), min(b-gap, past+local)) if run != (a, b) else (first, past)
                     for (first, past), (a, b), run in zip(original, self.probes, marked, strict=True))


def signed_stripe_plan(runs, origins, edges, raw, template, shape, windows, gap, local, work):
    """Use the polarity of the registered color donor and full native edge intervals to locate probes."""
    length, transverse = shape
    height = template.frame_height_px
    coverage = OUTPUT_PROTECTION_SPEC.maximum_protected_span_ratio
    k, n, count = len(runs), len(edges), template.count
    if (k < count-1 or len(origins) < 2 or not windows or height is None
            or height.minimum*coverage < transverse):
        return None
    peaks = sum(len(e.transition_ids) for e in edges)
    keep = 4096 + 128*k + 64*k*n
    if not work.reserve(NativeCompartmentStage.STOCK_STRIPE_PLAN,
            4096 + 64*(k+1)*(1+n+peaks) + 32*k*len(windows),
            keep+8192+128*(n+k+peaks), retain=keep):
        return None
    side = origins[0].polarity
    donor = [(a, b) for a, b in runs if all(a <= first < past <= b for _, first, past in windows)]
    if len(donor) != 1 or side not in (-1, 1) or any(o.polarity != side for o in origins):
        return None
    sample_width = donor[0][1]-donor[0][0]
    width = template.frame_width_px.minimum
    if sample_width > gap:
        return None
    parents, probes = [], []
    for first, past in runs:
        at = first if side < 0 else past
        keys = []
        for edge in edges:
            if (edge.polarity != side or edge.physical_line_region is None
                    or edge.measurement_basis not in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                                                       BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)):
                continue
            position = edge.effective_full_position_interval_px
            if (position.minimum-local <= at <= position.maximum+local
                    and any((point := raw.get(key)) is not None and point.transition_id == key and point.polarity == side
                            and point.physical_position_interval_px.minimum-local <= at
                            <= point.physical_position_interval_px.maximum+local for key in edge.transition_ids)):
                keys.append(edge.observation_id)
        parents.append(tuple(keys))
        if not keys:
            continue
        # This is a measurement location only. The rest of a dark run
        # remains possible image content right up to the proven wall.
        if past-first > gap:
            if side < 0:
                past = first+sample_width
            else:
                first = past-sample_width
        if not width <= first < past <= length-width:
            return None
        probes.append((first, past))
    if (len(probes) != count-1 or donor[0] not in probes
            or not all(any(o.observation_id in row for row in parents) for o in origins)
            or len({key for row in parents for key in row}) != sum(map(len, parents))
            or any(b[1]-a[0] < width for a, b in zip(probes, probes[1:]))):
        return None
    return SignedStripePlan(runs, tuple(parents), tuple(probes))
