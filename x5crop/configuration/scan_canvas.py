from __future__ import annotations

from dataclasses import dataclass

from ..formats.scan_canvas import ScanCanvasPhysicalSpec
from ..utils import require_unit_interval


@dataclass(frozen=True)
class ScanCanvasDetectionConfiguration:
    profiles: tuple[ScanCanvasPhysicalSpec, ...]
    # Matches a raster to a registered holder profile. This allowance does
    # not add uncertainty to the declared scan-window dimensions.
    profile_scale_tolerance_ratio: float = 0.035

    def __post_init__(self) -> None:
        profile_ids = tuple(profile.profile_id for profile in self.profiles)
        if len(set(profile_ids)) != len(profile_ids):
            raise ValueError(
                "scan-canvas detection profiles must be unique"
            )
        require_unit_interval(
            "scan-canvas profile matching tolerance",
            self.profile_scale_tolerance_ratio,
        )
        if self.profile_scale_tolerance_ratio <= 0.0:
            raise ValueError(
                "scan-canvas profile matching tolerance must be positive"
            )
