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
class NativeOpticalRailSide:
    outer_depths: tuple[int, int]
    prefix_depth: int
    outward_rgb_minimum: tuple[int, int, int]
    outward_rgb_maximum: tuple[int, int, int]

    def __post_init__(self):
        near, far = self.outer_depths
        if (type(near) is not int or type(far) is not int
                or type(self.prefix_depth) is not int or not 0 < self.prefix_depth < near <= far
                or len(self.outward_rgb_minimum) != 3 or len(self.outward_rgb_maximum) != 3
                or any(type(lo) is not int or type(hi) is not int or not 0 <= lo <= hi <= 65535
                       for lo, hi in zip(self.outward_rgb_minimum, self.outward_rgb_maximum, strict=True))):
            raise ValueError("optical rail lost its original exterior positions or RGB floor")


@dataclass(frozen=True, slots=True)
class NativeClippedStockRail:
    clipped_at_increasing_side: bool
    opposite_rail: NativeOpticalRailSide

    def __post_init__(self):
        if type(self.clipped_at_increasing_side) is not bool or not isinstance(self.opposite_rail, NativeOpticalRailSide):
            raise ValueError("clipped stock rail requires the opposite original optical rail")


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
    optical_rail_sides: tuple[NativeOpticalRailSide, ...] = ()
    clipped_stock_rail: NativeClippedStockRail | None = None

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
                or self.optical_rail_sides and (
                    self.exterior_anchor is not None or len(self.optical_rail_sides) != 2
                    or any(not isinstance(side, NativeOpticalRailSide) for side in self.optical_rail_sides))
                or self.clipped_stock_rail is not None and (self.exterior_anchor is not None or self.optical_rail_sides
                    or not isinstance(self.clipped_stock_rail, NativeClippedStockRail))
                or len(self.scene_witness_ids) != 2
                or any(len(side) != 3 or not all(isinstance(item, ObservationId) for item in side)
                       for side in self.scene_witness_ids)):
            raise ValueError("separator refutation lacks its source, positive stock gap or original scene witnesses")
