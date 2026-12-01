"""Shared complete raw-material case with competing tail alternatives."""

from x5crop.detection.photo_geometry.measurement_model import MaterialBackgroundSide
from tools.tests.measurement_fixture_support import _broad_point


def broad_material_tail_fixture():
    traces = (429, 578, 727, 876, 1025, 1174, 1323, 1472, 1621, 1770, 1919, 2041)
    rows = (
        (0, 10903.0, 10895.5, 10910.5, 1, "left"),
        (0, 10937.5, 10922.5, 10954.5, -1, "right"),
        (1, 10886.0, 10884.5, 10887.5, 1, "left"),
        (1, 10902.0, 10901.5, 10902.5, 1, "left"),
        (1, 10933.0, 10921.5, 10948.5, -1, "right"),
        (2, 10865.0, 10864.5, 10865.5, 1, "left"),
        (2, 10886.0, 10874.5, 10892.5, 1, "left"),
        (2, 10896.0, 10894.5, 10897.5, 1, "left"),
        (2, 10925.5, 10913.5, 10943.5, -1, "right"),
        (3, 10876.0, 10874.5, 10877.5, 1, "left"),
        (3, 10879.5, 10878.5, 10880.5, 1, "left"),
        (3, 10891.5, 10886.5, 10897.5, 1, "left"),
        (3, 10921.0, 10909.5, 10938.5, -1, "right"),
        (4, 10882.0, 10870.5, 10891.5, 1, "left"),
        (4, 10918.0, 10903.5, 10934.5, -1, "right"),
        (5, 10879.0, 10867.5, 10887.5, 1, "left"),
        (5, 10917.5, 10900.5, 10933.5, -1, "right"),
        (6, 10870.5, 10869.5, 10871.5, 1, "left"),
        (6, 10877.5, 10874.5, 10880.5, 1, "left"),
        (6, 10915.0, 10899.5, 10931.5, -1, "right"),
        (7, 10878.5, 10870.5, 10886.5, 1, "left"),
        (7, 10915.5, 10899.5, 10931.5, -1, "right"),
        (8, 10877.0, 10867.5, 10886.5, 1, "left"),
        (8, 10914.0, 10899.5, 10929.5, -1, "right"),
        (9, 10876.5, 10868.5, 10884.5, 1, "left"),
        (9, 10909.5, 10896.5, 10927.5, -1, "right"),
        (10, 10872.0, 10861.5, 10880.5, 1, "left"),
        (10, 10907.5, 10893.5, 10922.5, -1, "right"),
        (11, 10873.0, 10860.5, 10882.5, 1, "left"),
        (11, 10904.5, 10891.5, 10918.5, -1, "right"),
    )
    points = tuple(_broad_point(traces, ordinal, coordinate,
        identity=f"tail-material:{index}", physical=(low, high),
        polarity=polarity, background=MaterialBackgroundSide(side))
        for index, (ordinal, coordinate, low, high, polarity, side) in enumerate(rows))
    bounds = dict(connection_px=8.44094827586207,
                  maximum_slope=0.06992681194351041,
                  maximum_missing_lattice_steps=1)
    return points, traces, bounds
