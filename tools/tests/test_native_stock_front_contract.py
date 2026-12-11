import unittest
from dataclasses import replace

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId, WorkspaceExtent
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.native_photo_stock_front import (
    StockFrontOriginal, StockFrontPlan, StockFrontRay, measure_stock_front, validate_stock_front,
)
from x5crop.detection.photo_geometry.native_scoped_photo_texture import ScopedPhotoTextureSeed


def stock_front_case():
    box = Box(0, 0, 60, 80)
    traces = (5, 15, 25, 35, 45, 55)
    seeds = tuple(ScopedPhotoTextureSeed(ObservationId(f'image:{x}'), cell, cell)
                  for x in (10, 28, 48) for cell in (Box(x, 36, x + 3, 40),))
    presumed_edge = StockFrontOriginal(ObservationId('inside'), tuple(
        StockFrontRay(ObservationId(f'inner:{x}'), x, FiniteInterval(25, 26)) for x in traces[::2]),
        False, (26,) * len(seeds))
    measured_edge = StockFrontOriginal(ObservationId('front'), tuple(
        StockFrontRay(ObservationId(f'outer:{x}'), x, FiniteInterval(51, 53)) for x in traces),
        True, (53,) * len(seeds))
    plan = StockFrontPlan('native-source', WorkspaceExtent(60, 80), 'scope', 'query',
                          BoundaryRole.BOTTOM, BoundaryAxis.X, box, traces, 5, 2, 5,
                          seeds, (presumed_edge, measured_edge))
    stock = np.full((80, 60, 3), 4000, dtype=np.uint16)
    stock[:26] = 18000
    stock[26:52] = 12000
    bounds = (np.full(3, 3500), np.full(3, 4500))
    return plan, stock, bounds


class NativeStockFrontContractTest(unittest.TestCase):
    def test_rejects_only_an_edge_lying_wholly_in_the_same_photo(self):
        plan, stock, bounds = stock_front_case()
        observation = measure_stock_front(stock, plan, bounds)
        self.assertEqual(tuple(item.observation_id for item in observation.refutations), (ObservationId('inside'),))
        validate_stock_front(observation, plan)
        with self.assertRaisesRegex(ValueError, 'raw refutations'):
            validate_stock_front(replace(observation, refutations=()), plan)

    def test_requires_one_photo_body_with_whole_occupied_cells(self):
        plan, stock, bounds = stock_front_case()
        stock[:52, 30] = 3000
        self.assertFalse(measure_stock_front(stock, plan, bounds).refutations)

    def test_retains_the_competitor_if_a_registered_ray_misses_the_stock_front(self):
        plan, stock, bounds = stock_front_case()
        inside, front = plan.candidate_edges
        front = replace(front, rays=(*front.rays[:-1], replace(front.rays[-1], position_px=FiniteInterval(60, 62))))
        plan = replace(plan, candidate_edges=(inside, front))
        self.assertFalse(measure_stock_front(stock, plan, bounds).refutations)
