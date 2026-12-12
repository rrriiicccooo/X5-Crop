"""Source-bound counterevidence for a proposed common photo boundary."""

from dataclasses import dataclass

from ...domain import FiniteInterval, ObservationId


@dataclass(frozen=True, slots=True)
class NativeContactExteriorAnchor:
    trace_px: int
    exterior_rgb: tuple[int, int, int]
    prefix_lengths: tuple[int, int]

    def __post_init__(self):
        if (type(self.trace_px) is not int or self.trace_px < 0
                or len(self.exterior_rgb) != 3
                or any(type(code) is not int or not 0 <= code <= 65535 for code in self.exterior_rgb)
                or len(self.prefix_lengths) != 2
                or any(type(length) is not int or length <= 0 for length in self.prefix_lengths)):
            raise ValueError("separator exterior anchor lost its original RGB or source ray")


@dataclass(frozen=True, slots=True)
class NativeContactSeparatorRefutation:
    source_id: str
    lane_id: str
    query_id: str
    contact_id: ObservationId
    shared_edge_id: ObservationId
    left_face_ids: tuple[ObservationId, ...]
    right_face_ids: tuple[ObservationId, ...]
    guaranteed_stock_interval: FiniteInterval
    scene_witness_ids: tuple[tuple[ObservationId, ...], tuple[ObservationId, ...]]
    exterior_anchor: NativeContactExteriorAnchor | None = None

    def __post_init__(self):
        identities = (self.contact_id, self.shared_edge_id, *self.left_face_ids, *self.right_face_ids)
        if (not self.source_id or not self.lane_id or not self.query_id
                or any(not isinstance(item, ObservationId) for item in identities)
                or not self.left_face_ids or not self.right_face_ids
                or len(set(identities)) != len(identities)
                or not isinstance(self.guaranteed_stock_interval, FiniteInterval)
                or self.guaranteed_stock_interval.width <= 0
                or self.exterior_anchor is not None and (
                    not isinstance(self.exterior_anchor, NativeContactExteriorAnchor)
                    or not self.guaranteed_stock_interval.contains(self.exterior_anchor.trace_px))
                or len(self.scene_witness_ids) != 2
                or any(len(side) != 3 or not all(isinstance(item, ObservationId) for item in side)
                       for side in self.scene_witness_ids)):
            raise ValueError("separator refutation lacks its source, positive stock gap or original scene witnesses")
