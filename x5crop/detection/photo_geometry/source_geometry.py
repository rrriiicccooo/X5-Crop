from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
import math

from ...domain import FiniteInterval, PositiveInterval
from ...formats import FramePhysicalSpec, OUTPUT_PROTECTION_SPEC
from ...geometry.affine import MAXIMUM_CLEANUP_ANGLE_DEGREES, MAXIMUM_CLEANUP_ENDPOINT_DISPLACEMENT_PX
from .joint_axis_geometry import JointAxisGeometry
from .physical_identity import physical_fact_id
from ..evidence.scan_canvas import CanvasAxisScaleIntervals


@dataclass(frozen=True)
class SourceFixedOutputSize:
    """One source-wide aperture calibration. The target is independent of uncertainty."""

    source_geometry_id: str
    frame_width_px: float
    frame_height_px: float
    margin_ratio_per_side: float = OUTPUT_PROTECTION_SPEC.margin_ratio_per_side

    def __post_init__(self) -> None:
        if (not self.source_geometry_id
                or self.margin_ratio_per_side != OUTPUT_PROTECTION_SPEC.margin_ratio_per_side
                or any(not math.isfinite(v) or v <= 0.0
                       for v in (self.frame_width_px, self.frame_height_px))):
            raise ValueError("fixed output size requires one positive source W/H")

    @property
    def output_width_px(self) -> float:
        return self.frame_width_px * (1.0 + 2.0 * self.margin_ratio_per_side)

    @property
    def output_height_px(self) -> float:
        return self.frame_height_px * (1.0 + 2.0 * self.margin_ratio_per_side)

    @property
    def maximum_width_px(self) -> float:
        return self.frame_width_px * OUTPUT_PROTECTION_SPEC.maximum_protected_span_ratio

    @property
    def maximum_height_px(self) -> float:
        return self.frame_height_px * OUTPUT_PROTECTION_SPEC.maximum_protected_span_ratio

    def width_for_span(self, span: float) -> float:
        return min(self.maximum_width_px, max(self.output_width_px, span))

    def height_for_span(self, span: float) -> float:
        return min(self.maximum_height_px, max(self.output_height_px, span))

    def raster_target(self, source_length: int) -> tuple[float, float]:
        """Fit the nominal aspect ratio inside the final integer-pixel target.

        A rotated span is bounded by its length plus sin(angle) times the
        other dimension. Outward rounding occupies at most ceil(span)+1
        cells, independent of subpixel phase. Only optional space is spent.
        """
        angle = min(math.radians(MAXIMUM_CLEANUP_ANGLE_DEGREES),
                    math.atan(MAXIMUM_CLEANUP_ENDPOINT_DISPLACEMENT_PX / source_length))
        sine = math.sin(angle)
        w, h = self.output_width_px, self.output_height_px
        scale = max(1. / (1. + 2. * self.margin_ratio_per_side),
                    min((math.floor(w)-1)/(w+sine*h), (math.floor(h)-1)/(h+sine*w)))
        return w*scale, h*scale

    def composition_dimensions(self, required_width, required_height, target):
        """Keep each photo's full protection, failing coverage above the original limits."""
        width = min(self.maximum_width_px, max(target[0], required_width))
        height = min(self.maximum_height_px, max(target[1], required_height))
        if width < required_width or height < required_height:
            return width, height
        # An unavoidable excess can consume optional space on the other
        # axis of this photo only. Never spend the raster allowance twice.
        area = self.output_width_px * self.output_height_px
        if width * height > area:
            if width == target[0]:
                width = max(required_width, area / height)
            elif height == target[1]:
                height = max(required_height, area / width)
        return width, height


def centered_short_axis_authority_px(
    visible_authority_px: FiniteInterval,
    scale_authority_px_per_mm: PositiveInterval,
) -> FiniteInterval:
    """Return the holder-centred film axis allowed by canvas authority.

    The scan-canvas scale interval already encodes the holder's physical extent
    tolerance.  Its relative half-width is therefore the only permitted
    uncertainty in where the nominal physical centre lands in the raster.  No
    second millimetre allowance or detector-specific centre threshold exists.
    """
    scale_sum = (
        scale_authority_px_per_mm.minimum
        + scale_authority_px_per_mm.maximum
    )
    extent_error_ratio = (
        scale_authority_px_per_mm.maximum
        - scale_authority_px_per_mm.minimum
    ) / scale_sum
    center_uncertainty_px = (
        visible_authority_px.width * extent_error_ratio / 2.0
    )
    return FiniteInterval(
        visible_authority_px.center - center_uncertainty_px,
        visible_authority_px.center + center_uncertainty_px,
    )
@dataclass(frozen=True)
class SourceScanGeometry:
    geometry_id: str
    frame_spec: FramePhysicalSpec
    scale_authority: CanvasAxisScaleIntervals
    width_state: JointAxisGeometry
    height_state: JointAxisGeometry

    @cached_property
    def fixed_output_size(self) -> SourceFixedOutputSize:
        return SourceFixedOutputSize(
            source_geometry_id=self.geometry_id,
            frame_width_px=(self.width_state.design_extent_mm
                            * self.width_state.canonical_state()[1]),
            frame_height_px=(self.height_state.design_extent_mm
                             * self.height_state.canonical_state()[1]),
        )

    @classmethod
    def create(
        cls,
        frame_spec: FramePhysicalSpec,
        *,
        scale_authority: CanvasAxisScaleIntervals,
    ) -> "SourceScanGeometry":
        if not isinstance(scale_authority, CanvasAxisScaleIntervals):
            raise TypeError('source geometry requires its complete scan-window authority')
        width_factor_minimum, width_factor_maximum = (
            frame_spec.width_factor_bounds
        )
        height_factor_minimum, height_factor_maximum = (
            frame_spec.height_factor_bounds
        )
        width = JointAxisGeometry.create(
            axis_name="width",
            design_extent_mm=frame_spec.frame_width_mm,
            scale_interval_px_per_mm=scale_authority.width_axis_px_per_mm,
            factor_interval=PositiveInterval(
                width_factor_minimum,
                width_factor_maximum,
            ),
        )
        height = JointAxisGeometry.create(
            axis_name="height",
            design_extent_mm=frame_spec.frame_height_mm,
            scale_interval_px_per_mm=scale_authority.height_axis_px_per_mm,
            factor_interval=PositiveInterval(
                height_factor_minimum,
                height_factor_maximum,
            ),
        )
        return cls(
            geometry_id=physical_fact_id(
                "source-scan-geometry",
                frame_spec.identity_fields,
                scale_authority,
            ),
            frame_spec=frame_spec,
            scale_authority=scale_authority,
            width_state=width,
            height_state=height,
        )

    def __post_init__(self) -> None:
        if (
            not self.geometry_id
            or self.width_state.axis_name != "width"
            or self.height_state.axis_name != "height"
            or self.width_state.design_extent_mm != self.frame_spec.frame_width_mm
            or self.height_state.design_extent_mm
            != self.frame_spec.frame_height_mm
        ):
            raise ValueError("source scan geometry is invalid")
        self.validate_scale_authority()

    def validate_scale_authority(self):
        if (not isinstance(self.scale_authority, CanvasAxisScaleIntervals)
                or self.width_state.scale_authority != self.scale_authority.width_axis_px_per_mm
                or self.height_state.scale_authority != self.scale_authority.height_axis_px_per_mm):
            raise ValueError('source axes changed their original scan-window authority')

    @classmethod
    def from_axis_states(
        cls,
        frame_spec: FramePhysicalSpec,
        width_state: JointAxisGeometry,
        height_state: JointAxisGeometry,
        *,
        scale_authority: CanvasAxisScaleIntervals,
    ) -> "SourceScanGeometry":
        """Create one source owner for shared W_px and H_px feasibility.

        The declared window establishes paired axis authority in ``create``.
        Once photograph edges are observed, a small camera-aperture
        difference and a small scan-scale difference are indistinguishable to
        this cropper.  Direct width evidence therefore narrows W_px and direct
        height evidence narrows H_px.  This constructor never turns one into
        evidence for the other; the separate ``ApertureAspectRatioAuthority``
        may later derive one correlated H interval without adding direct rank.
        Both direct states are intersected across lanes below.
        """

        if (
            width_state.axis_name != "width"
            or height_state.axis_name != "height"
            or width_state.design_extent_mm != frame_spec.frame_width_mm
            or height_state.design_extent_mm != frame_spec.frame_height_mm
        ):
            raise ValueError("source W/H states describe different frame physics")
        return cls(
            geometry_id=physical_fact_id(
                "source-scan-geometry",
                frame_spec.identity_fields,
                scale_authority,
                width_state.vertices,
                height_state.vertices,
                width_state.observation_ids,
                height_state.observation_ids,
            ),
            frame_spec=frame_spec,
            scale_authority=scale_authority,
            width_state=width_state,
            height_state=height_state,
        )

    def intersect_source_state(
        self,
        other: "SourceScanGeometry",
    ) -> "SourceScanGeometry":
        if self.frame_spec != other.frame_spec or self.scale_authority != other.scale_authority:
            raise ValueError("source geometries use different frame specs or scan-window authority")
        return SourceScanGeometry.from_axis_states(
            self.frame_spec,
            self.width_state.intersect_state(other.width_state),
            self.height_state.intersect_state(other.height_state),
            scale_authority=self.scale_authority,
        )


@dataclass(frozen=True)
class SourceGeometryReconciliation:
    """The existing source intersection, with its actual lane parents retained.

    This does not make any parent's conditional photograph interpretation
    authoritative. Source selection still requires every lane's own proofs.
    """

    lane_ids: tuple[str, ...]
    source_geometries: tuple[SourceScanGeometry, ...]
    source_geometry: SourceScanGeometry | None = field(init=False)
    failure: str | None = field(init=False)

    def __post_init__(self):
        if (not 1 <= len(self.lane_ids) <= 2
                or len(self.lane_ids) != len(self.source_geometries)
                or len(set(self.lane_ids)) != len(self.lane_ids)
                or any(not identity for identity in self.lane_ids)
                or any(not isinstance(source, SourceScanGeometry) for source in self.source_geometries)):
            raise ValueError('source reconciliation lost its actual lane parents')
        source = self.source_geometries[0]
        failure = None
        try:
            for other in self.source_geometries[1:]:
                source = source.intersect_source_state(other)
        except ValueError as error:
            source, failure = None, str(error)
        object.__setattr__(self, 'source_geometry', source)
        object.__setattr__(self, 'failure', failure)

    def source_for_lane(self, lane_id):
        return self.source_geometries[self.lane_ids.index(lane_id)]

    @property
    def retained_byte_bound(self):
        # Parents and the intersection are the original source objects. Only
        # this receipt and its two bounded reference tuples are additional.
        return 512 + 64 * len(self.lane_ids)
