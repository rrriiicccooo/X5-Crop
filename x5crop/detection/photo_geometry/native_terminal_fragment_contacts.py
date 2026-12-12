"""Bind split terminal stock to one measured photo and actual scanner exterior."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .model import SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count
from .native_contact_source_faces import _full_native_sign


@dataclass(frozen=True, slots=True)
class TerminalFragmentFaceContact:
    trace_px: int
    film_components: tuple[int, ...]
    inner_face_px: FiniteInterval


@dataclass(frozen=True, slots=True)
class NativeTerminalFragmentContacts:
    film_components: tuple[int, ...]
    original_photo_component: int
    original_scanner_component: int
    original_scene_ids: tuple[ObservationId, ...]
    photo_contacts: tuple[TerminalFragmentFaceContact, ...]


def _same_original_scene_ids(plan, scenes, identity):
    result = {}
    box = plan.source_box
    for witness in plan.scene_cells:
        cell = witness.box
        pixels = scenes[cell.top - box.top:cell.bottom - box.top, cell.left - box.left:cell.right - box.left]
        if pixels.size and np.all(pixels == identity):
            result.setdefault(witness.spatial_region, witness.content_observation_id)
    if len(result) != SPATIAL_SUPPORT_REGION_COUNT:
        return ()
    return tuple(result[index] for index in range(SPATIAL_SUPPORT_REGION_COUNT))


def _original_inner_contacts(plan, profile, stock, scenes, outer_roots, ray):
    """Measure only transitions with the matching local stock on the source ray."""
    short, long = plan.short_kernel, plan.long_kernel
    top = plan.source_box.top
    column = ray.trace_px - plan.source_box.left
    first = max(long, 2 * short, math.ceil(ray.position_px.minimum + .5) - top)
    latest = min(len(profile) - max(long, 2 * short), math.floor(ray.position_px.maximum + .5) - top)
    measured = {}
    for cut in range(first, latest + 1):
        if not _full_native_sign(profile[cut-long:cut+long], short, long, plan.inner_face.polarity):
            continue
        for join in range(cut - short, cut + short + 1):
            inside, outside = slice(join, join + short), slice(join - short, join)
            if not plan.increasing:
                inside, outside = outside, inside
            film = stock[inside, column]
            photo = scenes[outside, column]
            root, scene = int(film[0]), int(photo[0])
            if (root in outer_roots and scene and np.all(film == root) and np.all(photo == scene)
                    and ray.position_px.contains(join + top - .5)):
                measured.setdefault((root, scene), []).extend((cut + top - .5, join + top - .5))
    return ray.trace_px, measured


def _original_exterior_contacts(plan, profile, stock, scanner, ray):
    short, long = plan.short_kernel, plan.long_kernel
    top = plan.source_box.top
    column = ray.trace_px - plan.source_box.left
    rgb, labels, exact = profile, stock[:, column], scanner[:, column]
    if not plan.increasing:
        rgb, labels, exact = rgb[::-1], labels[::-1], exact[::-1]
    if not exact[-1] or exact.all():
        return ray.trace_px, frozenset()
    white = len(rgb) - int(np.argmax(~exact[::-1]))
    physical = top + white - .5 if plan.increasing else plan.source_box.bottom - white - .5
    if not ray.position_px.contains(physical):
        return ray.trace_px, frozenset()
    first = max(long, white - 2 * short)
    last = min(len(rgb) - long, white + short)
    if not any(_full_native_sign(rgb[cut-long:cut+long], short, long, 1) for cut in range(first, last + 1)):
        return ray.trace_px, frozenset()
    return ray.trace_px, frozenset(int(labels[join - 1])
        for join in range(max(short, white - 2 * short), white + 1)
        if labels[join - 1] and np.all(labels[join-short:join] == labels[join - 1]))


def terminal_fragment_components(plan, profiles, material, exact_exterior, registered_traces):
    """Keep all ray-local joins when each stock fragment has the same two sides."""
    stock, _ = label(material)
    scanner, _ = label(exact_exterior & ~material)
    original_row = scanner[-1 if plan.increasing else 0]
    exterior = int(original_row[0])
    if not exterior or not np.all(original_row == exterior):
        return None
    verified = scanner == exterior
    del scanner
    rays = dict(zip(registered_traces, profiles.transpose(1, 0, 2), strict=True))
    if any(ray.trace_px not in rays for ray in (*plan.outer_face.rays, *plan.inner_face.rays)):
        return None
    outer_roots = dict(_original_exterior_contacts(plan, rays[ray.trace_px], stock, verified, ray)
                       for ray in plan.outer_face.rays)
    if (not registered_traces or set(outer_roots) != set(registered_traces)
            or any(not roots for roots in outer_roots.values())):
        return None
    original_roots = frozenset.union(*outer_roots.values())
    scenes, _ = label(~np.isin(stock, tuple(original_roots)) & ~verified)
    if any(ray.trace_px not in outer_roots for ray in plan.inner_face.rays):
        return None
    paired = tuple(_original_inner_contacts(plan, rays[ray.trace_px], stock, scenes, outer_roots[ray.trace_px], ray)
                   for ray in plan.inner_face.rays)
    if not paired or independent_spatial_support_count(registered_traces, tuple(trace for trace, _ in paired)
                                                        ) != SPATIAL_SUPPORT_REGION_COUNT:
        return None
    owners = set.intersection(*({scene for _, scene in candidates} for _, candidates in paired))
    if len(owners) != 1:
        return None
    owner, = owners
    witnesses = _same_original_scene_ids(plan, scenes, owner)
    if not witnesses:
        return None
    records = []
    for trace, candidates in paired:
        own = {root: cuts for (root, scene), cuts in candidates.items() if scene == owner}
        ray = next(ray for ray in plan.inner_face.rays if ray.trace_px == trace)
        guard = plan.short_kernel / 2
        records.append(TerminalFragmentFaceContact(trace, tuple(sorted(own)),
            FiniteInterval(max(ray.position_px.minimum, min(min(cuts) for cuts in own.values()) - guard),
                           min(ray.position_px.maximum, max(max(cuts) for cuts in own.values()) + guard))))
    used = frozenset(root for record in records for root in record.film_components)
    if used != original_roots:
        return None
    return NativeTerminalFragmentContacts(tuple(sorted(used)), owner, exterior, witnesses, tuple(records)), stock, scenes
