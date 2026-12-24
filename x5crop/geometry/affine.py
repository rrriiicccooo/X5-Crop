from __future__ import annotations

from dataclasses import dataclass
import math

from ..domain import WorkspaceExtent


AFFINE_INVERTIBILITY_FLOOR = 1e-12
# Expanded rotation needs one output-raster sample cell around the mapped
# source-centre extent.  This creates only representational background corners;
# it never enlarges a physical crop envelope or its direct-use budget.
AFFINE_OUTPUT_RASTER_GUARD_PX = 1.0
# Shared bounds only. Actual correction still depends on a post-Gate observation.
MAXIMUM_CLEANUP_ANGLE_DEGREES = 0.35
MAXIMUM_CLEANUP_ENDPOINT_DISPLACEMENT_PX = 120.0


@dataclass(frozen=True)
class AffineCoordinateTransform:
    matrix: tuple[
        tuple[float, float, float],
        tuple[float, float, float],
        tuple[float, float, float],
    ]
    source_extent: WorkspaceExtent
    output_extent: WorkspaceExtent

    def __post_init__(self) -> None:
        values = tuple(value for row in self.matrix for value in row)
        if any(not math.isfinite(value) for value in values):
            raise ValueError("affine coordinate transform must be finite")
        if self.matrix[2] != (0.0, 0.0, 1.0):
            raise ValueError("image coordinate transform must be affine")
        determinant = (
            self.matrix[0][0] * self.matrix[1][1]
            - self.matrix[0][1] * self.matrix[1][0]
        )
        if abs(determinant) < AFFINE_INVERTIBILITY_FLOOR:
            raise ValueError("image coordinate transform must be invertible")

    @classmethod
    def identity(cls, width: int, height: int) -> "AffineCoordinateTransform":
        extent = WorkspaceExtent(width=width, height=height)
        return cls(
            matrix=(
                (1.0, 0.0, 0.0),
                (0.0, 1.0, 0.0),
                (0.0, 0.0, 1.0),
            ),
            source_extent=extent,
            output_extent=extent,
        )

    @classmethod
    def expanded_rotation(
        cls,
        width: int,
        height: int,
        angle_degrees: float,
    ) -> "AffineCoordinateTransform":
        if width <= 0 or height <= 0:
            raise ValueError("expanded rotation requires a positive source extent")
        if (
            not math.isfinite(angle_degrees)
        ):
            raise ValueError("expanded rotation angle must be finite")
        angle = math.radians(angle_degrees)
        cos_a = math.cos(angle)
        sin_a = math.sin(angle)
        cx = (width - 1) / 2.0
        cy = (height - 1) / 2.0
        corners = (
            (0.0, 0.0),
            (float(width - 1), 0.0),
            (0.0, float(height - 1)),
            (float(width - 1), float(height - 1)),
        )
        rotated = tuple(
            (
                (x - cx) * cos_a - (y - cy) * sin_a,
                (x - cx) * sin_a + (y - cy) * cos_a,
            )
            for x, y in corners
        )
        minimum_x = min(point[0] for point in rotated)
        maximum_x = max(point[0] for point in rotated)
        minimum_y = min(point[1] for point in rotated)
        maximum_y = max(point[1] for point in rotated)
        output_width = int(
            math.ceil(
                maximum_x
                - minimum_x
                + 2.0 * AFFINE_OUTPUT_RASTER_GUARD_PX
            )
        )
        output_height = int(
            math.ceil(
                maximum_y
                - minimum_y
                + 2.0 * AFFINE_OUTPUT_RASTER_GUARD_PX
            )
        )
        output_cx = (output_width - 1) / 2.0
        output_cy = (output_height - 1) / 2.0
        return cls(
            matrix=(
                (
                    cos_a,
                    -sin_a,
                    output_cx - cos_a * cx + sin_a * cy,
                ),
                (
                    sin_a,
                    cos_a,
                    output_cy - sin_a * cx - cos_a * cy,
                ),
                (0.0, 0.0, 1.0),
            ),
            source_extent=WorkspaceExtent(width=width, height=height),
            output_extent=WorkspaceExtent(
                width=output_width,
                height=output_height,
            ),
        )

    @property
    def is_identity(self) -> bool:
        return bool(
            self.source_extent == self.output_extent
            and self.matrix
            == (
                (1.0, 0.0, 0.0),
                (0.0, 1.0, 0.0),
                (0.0, 0.0, 1.0),
            )
        )

    def map_point(self, x: float, y: float) -> tuple[float, float]:
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("mapped image coordinate must be finite")
        return (
            self.matrix[0][0] * x
            + self.matrix[0][1] * y
            + self.matrix[0][2],
            self.matrix[1][0] * x
            + self.matrix[1][1] * y
            + self.matrix[1][2],
        )

    def inverse_map_point(self, x: float, y: float) -> tuple[float, float]:
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("inverse-mapped image coordinate must be finite")
        inverse = self.inverse_matrix
        return (
            inverse[0][0] * x
            + inverse[0][1] * y
            + inverse[0][2],
            inverse[1][0] * x
            + inverse[1][1] * y
            + inverse[1][2],
        )

    @property
    def inverse_matrix(
        self,
    ) -> tuple[
        tuple[float, float, float],
        tuple[float, float, float],
        tuple[float, float, float],
    ]:
        a, b, tx = self.matrix[0]
        c, d, ty = self.matrix[1]
        determinant = a * d - b * c
        inverse_a = d / determinant
        inverse_b = -b / determinant
        inverse_c = -c / determinant
        inverse_d = a / determinant
        return (
            (
                inverse_a,
                inverse_b,
                -(inverse_a * tx + inverse_b * ty),
            ),
            (
                inverse_c,
                inverse_d,
                -(inverse_c * tx + inverse_d * ty),
            ),
            (0.0, 0.0, 1.0),
        )
