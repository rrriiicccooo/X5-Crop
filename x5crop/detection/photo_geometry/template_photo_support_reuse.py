"""Share measured rejection of a Cross family batch within one source lane."""

from dataclasses import dataclass

from ...domain import WorkspaceExtent
from .line_observations import PhotoBoundaryObservation
from .model import BoundaryAxis, SPATIAL_SUPPORT_REGION_COUNT
from .template_photo_support import PhotoSupportNativeBoundary


MAX_RETAINED_BYTES = 128 * 1024


@dataclass(frozen=True, slots=True)
class _FrameEvidence:
    source_extent: WorkspaceExtent
    width_axis: BoundaryAxis
    ordinal: int
    direction: int
    start: PhotoSupportNativeBoundary
    end: PhotoSupportNativeBoundary

    @classmethod
    def from_domain(cls, domain):
        return cls(domain.source_extent, domain.width_axis, domain.frame_ordinal,
                   domain.direction, domain.start, domain.end)

    @property
    def lookup_key(self):
        return (self.source_extent, self.width_axis, self.ordinal, self.direction,
                self.start.fact.observation_id, self.end.fact.observation_id)


@dataclass(frozen=True, slots=True)
class _RejectedBatch:
    scope_id: str
    record_ordinal: int
    frame: _FrameEvidence
    observations: tuple[PhotoBoundaryObservation, ...]
    missing_count: int


class PhotoDomainSupportPreparation:
    """Reuse only a fully evaluated necessary condition that already failed.

    A run owns one immutable raw source. An exact match of both boundaries of
    one frame is sufficient only when that frame rejected every original
    family that had complete raw inputs. A miss uses the ordinary work.
    """

    def __init__(self, *, edges, top, bottom):
        self._edges = edges
        self._top = top
        self._bottom = bottom
        self._negative = {}
        self.retained_bytes = 0

    def owns(self, edges, top, bottom):
        return edges is self._edges and top is self._top and bottom is self._bottom

    def rejection(self, domains, observations):
        for domain in domains:
            frame = _FrameEvidence.from_domain(domain)
            parent = self._negative.get(frame.lookup_key)
            if parent is not None and parent.frame == frame and parent.observations == observations:
                return parent
        return None

    def record(self, key, domains, observations, checked):
        if not checked or all(votes is None for votes in checked):
            return
        # A positive vote on one frame invalidates its reuse across complete
        # source interpretations even if each individual full batch failed.
        eligible = set(range(len(domains)))
        missing = 0
        for votes in checked:
            if votes is None:
                missing += 1
                continue
            eligible.intersection_update(index for index, vote in enumerate(votes)
                if not _supports_frame(vote))
            if not eligible:
                return
        bytes_per_frame = 1024 + 64 * len(observations)
        for index in sorted(eligible):
            frame = _FrameEvidence.from_domain(domains[index])
            if self.retained_bytes + bytes_per_frame > MAX_RETAINED_BYTES:
                break
            if frame.lookup_key not in self._negative:
                self._negative[frame.lookup_key] = _RejectedBatch(*key, frame, observations, missing)
                self.retained_bytes += bytes_per_frame


def _supports_frame(vote):
    _, regions, count, correct, complete = vote
    return regions == SPATIAL_SUPPORT_REGION_COUNT and count > 0 and 2 * correct > count and complete
