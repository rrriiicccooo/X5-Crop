"""Foreign keys to a stock-delimited sequence ending at the scanner, in source order."""

from dataclasses import dataclass
import math

from ...domain import FiniteInterval, ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC


@dataclass(frozen=True, slots=True)
class ScanEndFaces:
    source_shape: tuple[int, int]
    entrance_id: ObservationId
    opaque_end_id: ObservationId
    photo_start_ids: tuple[ObservationId, ...]
    scanner_end_id: ObservationId
    stock_cores: tuple[tuple[int, int], ...]
    start_intervals: tuple[FiniteInterval, ...]
    opaque_interval: tuple[int, int]
    guard: int

    def __post_init__(self):
        keys = (self.entrance_id, self.opaque_end_id, *self.photo_start_ids, self.scanner_end_id)
        length, across = self.source_shape
        if (len(keys) != len(set(keys)) or not all(isinstance(k, ObservationId) for k in keys)
                or len(self.photo_start_ids) < 3 or len(self.photo_start_ids) != len(self.stock_cores)
                or len(self.start_intervals) != len(self.stock_cores) or min(length, across, self.guard) <= 0
                or any(not 0 < a < b < length for a, b in self.stock_cores)
                or not 0 < self.opaque_interval[0] < self.opaque_interval[1] < self.stock_cores[0][0]
                or any(a[1] >= b[0] for a, b in zip(self.stock_cores, self.stock_cores[1:]))
                or any(a.maximum >= b.minimum for a, b in zip(self.start_intervals, self.start_intervals[1:]))
                or any(not a - self.guard <= bound.minimum <= bound.maximum < length
                       for (a, _), bound in zip(self.stock_cores, self.start_intervals, strict=True))):
            raise ValueError('scan sequence requires distinct original boundaries in full stock order')

    def clips_last_photo(self, template):
        # Even a picture starting at the near edge of the wall cannot end
        # inside the scan. Allow the maximum tilt over the entire short axis.
        length, across = self.source_shape
        tilt = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)) * across
        remaining = length - self.stock_cores[-1][0] + tilt + self.guard
        return (template.direction == 1 and template.count == len(self.stock_cores)
                and remaining + 1e-7 < template.frame_width_px.minimum)


@dataclass(frozen=True, slots=True)
class ScanEndRead:
    faces: ScanEndFaces
    front_rgb_hex: str
    opaque_row_maxima_hex: str
    entrance_rgb_hex: str
    exit_rgb_hex: str
    leader_rgb_hex: str
