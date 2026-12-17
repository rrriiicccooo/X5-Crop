from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from .constants import UINT8_MAX_VALUE
from ..utils import (
    RGB_CHANNEL_COUNT,
    require_nonnegative,
    require_percentile,
    require_positive,
)


GRAY_ROW_CHUNK_SIZE = 128
# Two float32 planes and one float64 plane use at most 6 MiB per normal
# block. A scan wider than this sample count still needs one complete row.
_GRAY_CHUNK_SAMPLE_LIMIT = 384 * 1024


def _luma_u16(
    rgb: np.ndarray,
    out: np.ndarray,
    scratch: np.ndarray,
    params: "BaseGrayParameters",
) -> None:
    """Evaluate registered luma with two reusable float32 planes."""

    np.multiply(
        rgb[..., 0],
        np.float32(params.red_weight),
        out=out,
        casting="unsafe",
    )
    np.multiply(
        rgb[..., 1],
        np.float32(params.green_weight),
        out=scratch,
        casting="unsafe",
    )
    np.add(out, scratch, out=out)
    np.multiply(
        rgb[..., 2],
        np.float32(params.blue_weight),
        out=scratch,
        casting="unsafe",
    )
    np.add(out, scratch, out=out)


@dataclass(frozen=True)
class BaseGrayParameters:
    """Registered-gray calibration used only by pixel measurement.

    Rec.709 luma coefficients preserve channel meaning.  Percentile clipping
    is an explicit robust display-domain normalization; it creates no edge,
    content, placement, or Gate authority.
    """
    red_weight: float = 0.2126
    green_weight: float = 0.7152
    blue_weight: float = 0.0722
    low_percentile: float = 0.2
    high_percentile: float = 99.8
    maximum_percentile_samples: int = 1_000_000

    def __post_init__(self) -> None:
        for name, value in (
            ("red luma weight", self.red_weight),
            ("green luma weight", self.green_weight),
            ("blue luma weight", self.blue_weight),
        ):
            require_nonnegative(name, value)
        if self.red_weight + self.green_weight + self.blue_weight <= 0.0:
            raise ValueError("luma weights must contain positive support")
        require_percentile("gray low percentile", self.low_percentile)
        require_percentile("gray high percentile", self.high_percentile)
        if self.high_percentile <= self.low_percentile:
            raise ValueError("gray high percentile must follow low percentile")
        require_positive(
            "gray percentile sample budget",
            self.maximum_percentile_samples,
        )


def make_base_gray_u8(
    arr: np.ndarray,
    params: BaseGrayParameters,
) -> np.ndarray:
    if (
        arr.dtype != np.dtype("uint16")
        or arr.ndim != 3
        or arr.shape[2] != RGB_CHANNEL_COUNT
    ):
        raise ValueError("registered gray requires uint16 RGB YXS input")

    height, width = arr.shape[:2]
    sample_step = max(
        1,
        math.ceil(
            height * width / params.maximum_percentile_samples
        ),
    )
    if arr.flags.c_contiguous:
        sampled_rgb = arr.reshape(-1, RGB_CHANNEL_COUNT)[::sample_step]
    elif type(arr) is np.ndarray and arr.strides[2] == arr.itemsize:
        # RGB is one contiguous record even if rows/columns run backwards
        # or the spatial axes were transposed. Sample each record only once.
        pixels = arr.view(np.dtype((np.void, RGB_CHANNEL_COUNT * arr.itemsize)))[..., 0]
        sampled_rgb = pixels.flat[::sample_step].view(arr.dtype).reshape(-1, RGB_CHANNEL_COUNT)
    else:
        sampled_rgb = np.column_stack(tuple(
            arr[..., channel].flat[::sample_step]
            for channel in range(RGB_CHANNEL_COUNT)
        ))
    finite_values = np.empty(sampled_rgb.shape[0], dtype=np.float32)
    sample_scratch = np.empty_like(finite_values)
    _luma_u16(sampled_rgb, finite_values, sample_scratch, params)
    lo, hi = np.percentile(finite_values, [params.low_percentile, params.high_percentile])
    if hi <= lo:
        hi = float(finite_values.max())
        lo = float(finite_values.min())
    del finite_values, sample_scratch, sampled_rgb
    if hi <= lo:
        out = np.zeros((height, width), dtype=np.uint8)
    else:
        out = np.empty((height, width), dtype=np.uint8)
        scale = UINT8_MAX_VALUE / (hi - lo)
        raster, output_view = arr, out
        # The percentile above follows canonical image order. Luma and gray
        # conversion are independent per pixel, so normalize along the closer
        # source stride and write through the same view of the canonical output.
        if abs(arr.strides[0]) < abs(arr.strides[1]):
            raster, output_view = arr.swapaxes(0, 1), out.T
        height, width = raster.shape[:2]
        buffer_rows = min(height, GRAY_ROW_CHUNK_SIZE, max(1, _GRAY_CHUNK_SAMPLE_LIMIT // width))
        values = np.empty((buffer_rows, width), dtype=np.float32)
        scratch = np.empty_like(values)
        normalized = np.empty((buffer_rows, width), dtype=np.float64)
        for start in range(0, height, buffer_rows):
            stop = min(height, start + buffer_rows)
            rows = stop - start
            chunk_values = values[:rows]
            chunk_scratch = scratch[:rows]
            chunk_normalized = normalized[:rows]
            _luma_u16(
                raster[start:stop],
                chunk_values,
                chunk_scratch,
                params,
            )
            np.subtract(chunk_values, lo, out=chunk_normalized)
            np.multiply(chunk_normalized, scale, out=chunk_normalized)
            np.clip(
                chunk_normalized,
                0.0,
                float(UINT8_MAX_VALUE),
                out=output_view[start:stop],
                casting="unsafe",  # truncate only after clipping in float64
            )
    return out
