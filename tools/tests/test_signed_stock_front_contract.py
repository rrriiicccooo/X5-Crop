"""A terminal wall needs one native contour and one physically attached stock component."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_signed_stock_front import (
    measure_signed_stock_front, validate_signed_stock_front_pixels,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis


class SignedStockFrontTest(unittest.TestCase):
    def setUp(self):
        self.shape = (160, 25)
        self.source = np.full((*self.shape, 3), 54000, dtype=np.uint16)
        self.source[36:] = (5000, 6000, 7000)
        self.planes = np.asarray(paired_stock_color_planes(self.source[36].astype(float)))
        self.rail = SimpleNamespace(source_trace_length=160, source_normal_length=25, source_id="source",
                                    lane_id="lane", width_axis=BoundaryAxis.X)
        self.traces = (3, 12, 21)
        self.query = SimpleNamespace(trace_positions_px=self.traces, boundary_axis=BoundaryAxis.X, lane_id="lane",
                                     query_id="baseline", boundary_axis_scale_px_per_mm=FiniteInterval.exact(16.))
        self.limits = (33, 127)
        self.witnesses = ((Box(3, 52, 8, 60), 0, ObservationId("scene")),)
        self.configure(False)

    def configure(self, reverse):
        self.reverse = reverse
        position = FiniteInterval(123., 124.) if reverse else FiniteInterval(35., 36.)
        sign = 1 if reverse else -1
        self.raw = tuple(SimpleNamespace(transition_id=ObservationId(f"peak-{x}"), trace_coordinate_px=x,
            query_id="window", polarity=sign, physical_position_interval_px=position) for x in self.traces)
        self.edge = SimpleNamespace(measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
            qualified_anchor_roles=(BoundaryRole.END if reverse else BoundaryRole.START,), polarity=sign,
            trace_coordinates_px=self.traces, physical_line_region=object(), observation_id=ObservationId("edge"),
            transition_ids=tuple(p.transition_id for p in self.raw), effective_full_position_interval_px=position)
        self.batch = SimpleNamespace(coverage=SimpleNamespace(complete=True), transitions=self.raw)
        self.polarity = SimpleNamespace(source=SimpleNamespace(measurements=(self.batch,),
            normalization_baseline=SimpleNamespace(query=self.query)), baseline_observations=(self.edge,),
            coherent_role_projection=None)
        self.near = self.wall(114 if reverse else 38)
        self.far = self.wall(76)
        self.walls = (self.far, self.near) if reverse else (self.near, self.far)

    @staticmethod
    def wall(first):
        return SimpleNamespace(first=first, support=FiniteInterval(first - .5, first + 7.5),
            material=np.ones((8, 25), dtype=bool), original_stock_columns=(2, 23))

    @staticmethod
    def budget(visits=4_000_000, memory=2_000_000):
        return NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                       persistent_input_bytes=0, maximum_temporary_bytes=memory)

    def measure(self, *, previous=None, work=None):
        return measure_signed_stock_front(None if previous is not None else
            self.source[::-1] if self.reverse else self.source, self.rail, self.walls, self.limits, self.witnesses,
            self.query, self.polarity, self.planes, self.budget() if work is None else work, replay=previous)

    def test_both_directions_retain_complete_source_and_replay_charges(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                self.configure(reverse)
                work = self.budget()
                read = self.measure(work=work)
                self.assertIsNotNone(read)
                self.assertEqual(read.increasing_side, reverse)
                self.assertEqual(read.support_interval, (114, 122) if reverse else (38, 46))
                self.assertEqual(read.read_depth, 62)
                self.assertEqual(read.original_rgb_hex, self.source[:62].astype("<u2").tobytes().hex())
                self.assertEqual([s.stage for s in work.steps], [NativeCompartmentStage.STOCK_OPTICAL_COLLAR_PLAN,
                                                               NativeCompartmentStage.STOCK_OPTICAL_COLLAR_READ])
                replay = self.budget()
                self.assertEqual(read, self.measure(previous=read, work=replay))
                self.assertEqual(work.steps, replay.steps)
                self.assertGreaterEqual(replay.retained_bytes, len(read.original_rgb_hex))
                validate_signed_stock_front_pixels(self.source[::-1] if reverse else self.source, read)

    def test_missing_raw_wrong_polarity_and_two_plausible_edges_have_no_authority(self):
        self.batch.coverage.complete = False
        self.assertIsNone(self.measure())
        self.batch.coverage.complete = True
        self.raw[1].polarity = 1
        self.assertIsNone(self.measure())
        self.raw[1].polarity = -1
        self.polarity.baseline_observations = (self.edge, self.edge)
        self.assertIsNone(self.measure())
        self.polarity.baseline_observations = (self.edge,)
        self.edge.qualified_anchor_roles = (BoundaryRole.END,)
        self.assertIsNone(self.measure())

    def test_both_near_ends_distant_support_or_crossing_scene_block_terminal_use(self):
        self.walls = self.near, self.wall(114)
        self.assertIsNone(self.measure())
        self.walls = self.wall(42), self.far
        self.assertIsNone(self.measure())
        self.walls = self.near, self.far
        for first in (31, 43):
            self.witnesses = ((Box(3, first, 8, first + 6), 0, ObservationId("scene")),)
            self.assertIsNone(self.measure())

    def test_signed_front_needs_same_registered_cut_and_same_component(self):
        self.raw[1].physical_position_interval_px = FiniteInterval.exact(34.5)
        self.assertIsNone(self.measure())
        self.raw[1].physical_position_interval_px = FiniteInterval.exact(35.5)
        self.near.material[:, 12] = False
        self.assertIsNone(self.measure())
        self.near.material[:, 12] = True
        self.source[37:39] = 0
        self.assertIsNone(self.measure())

    def test_between_ray_and_on_ray_distances_have_separate_physical_bounds(self):
        self.source[36:40, 9] = 300
        self.assertIsNotNone(self.measure())
        self.source[40, 9] = 300
        self.assertIsNone(self.measure())
        self.source[36:41, 9] = (5000, 6000, 7000)
        self.source[36:38, 12] = 300
        self.assertIsNone(self.measure())

    def test_original_suffix_and_each_intermediate_column_are_required(self):
        self.source[0, 14] = 500
        self.assertIsNone(self.measure())
        self.source[:, 14] = 54000
        self.assertIsNone(self.measure())

    def test_unpaid_reads_missing_pixels_and_rebound_metadata_are_rejected(self):
        work = self.budget()
        read = self.measure(work=work)
        self.assertIsNone(self.measure(work=self.budget(sum(s.value_visit_bound for s in work.steps) - 1)))
        self.assertIsNone(self.measure(work=self.budget(memory=work.steps[-1].live_byte_bound - 1)))
        for tampered in (replace(read, original_rgb_hex=read.original_rgb_hex[:-4]),
                         replace(read, original_rgb_hex="00" + read.original_rgb_hex[2:]),
                         replace(read, source_edge_id=ObservationId("different")),
                         replace(read, support_interval=(39, 46))):
            with self.assertRaises(ValueError):
                self.measure(previous=tampered)
        self.source[0, 0] = 123
        with self.assertRaises(ValueError):
            validate_signed_stock_front_pixels(self.source, read)
