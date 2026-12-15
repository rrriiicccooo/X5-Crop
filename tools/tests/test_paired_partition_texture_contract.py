from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_paired_partition_texture import (
    PairedScanEnd, _linked_texture, _scan_end, _texture_plan, _texture_supported,
)
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_material_compartments import NativeMaterialCompartment
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis


def budget(visits=10**7):
    return NativeCompartmentBudget('source', 'lane', available_value_visits=visits,
                                  persistent_input_bytes=0, maximum_temporary_bytes=10**7)


class PairedPartitionTextureTest(unittest.TestCase):
    def test_scan_end_requires_unambiguous_signed_original_contacts_and_every_supplement(self):
        traces = (3, 6, 9, 12, 15)
        rgb = np.full((5, 30, 3), 700, dtype=np.uint16)
        rgb[:, :12] = 62000
        ids = tuple(ObservationId(f"peak:{t}") for t in traces[::2])
        raw = {key: Record(trace_coordinate_px=t, polarity=-1, transition_id=key,
                           physical_position_interval_px=FiniteInterval(11., 12.))
               for key, t in zip(ids, traces[::2], strict=True)}
        edge = Record(observation_id=ObservationId("edge"), polarity=-1, measurement_basis=Basis.DIRECT_TRACE,
                      transition_ids=ids, trace_coordinates_px=traces[::2], physical_line_region=object(),
                      sequence_connection_constraint=None)

        def read(edges=(edge,), *, high=False):
            return _scan_end(rgb, high, traces, edges, raw, 100, np.full(3, 61000), np.full(3, 63000), (3, 5, 1))

        self.assertEqual(read(), (edge.observation_id, ((12, 12),)*5))
        self.assertEqual(read((edge, edge)), (None, ()))
        self.assertEqual(read(high=True), (None, ()))
        rgb[1, :] = 62000
        self.assertEqual(read(), (None, ()))
        rgb[1] = rgb[0]
        raw[ids[0]].physical_position_interval_px = FiniteInterval(12., 13.)
        self.assertEqual(read(), (None, ()))
        edge.polarity = 1
        for point in raw.values():
            point.polarity = 1
            point.physical_position_interval_px = FiniteInterval(87., 88.)
        self.assertEqual(read(high=True), (edge.observation_id, ((12, 12),)*5))

    def test_full_patch_needs_two_dimensional_texture_and_all_pixels_off_stock_and_scanner(self):
        hull = np.array(paired_stock_color_planes(np.full((3, 3), 100.)))
        # A resolved corner on every central subcell survives the same
        # four-by-four area averaging as an original occupied cell.
        rgb = np.full((20, 20, 3), 9000, dtype=np.uint16)
        rgb[5:15, 5:15] = 38000

        def check():
            return _texture_supported(rgb, rgb[:, 10], np.median(rgb, axis=(0, 1)), (hull,)*3,
                                      np.full(3, 357), np.full(3, 50000), 5, 11)

        self.assertTrue(check())
        rgb[3, 4] = 100
        self.assertFalse(check())
        rgb[3, 4] = 52000
        self.assertFalse(check())
        rgb[:] = 19000
        self.assertFalse(check())

    def test_terminal_attachment_is_paid_continuous_and_replayable(self):
        image = np.full((80, 15, 3), 20000, dtype=np.uint16)
        inner = GuardedSceneRay(1, 7, ObservationId("inner"), Box(0, 40, 15, 60), 1, "", True)
        outer = replace(inner, scene_parent_id=ObservationId("outer"), cell=Box(0, 5, 15, 20))

        def connect(src, *, target=outer, work=None, replay=()):
            return _linked_texture(src, (inner,), (target,), np.full(3, 3000), np.full(3, 50000), 5,
                                   work or budget(), 4096, replay)

        links, attached = connect(image)
        self.assertEqual(attached, (outer,))
        self.assertEqual(connect(None, replay=links), (links, attached))
        with self.assertRaises(ValueError):
            connect(None)
        self.assertEqual(connect(image, work=budget(1)), ((), ()))
        self.assertEqual(connect(image, target=replace(outer, ordinal=2)), ((), ()))
        self.assertEqual(connect(image, target=replace(outer, trace=6)), ((), ()))
        self.assertEqual(connect(image, target=replace(outer, scene_parent_id=inner.scene_parent_id)), ((), ()))
        image[32, 2] = 0
        self.assertFalse(connect(image)[1])
        image[32, 2] = 51000
        self.assertFalse(connect(image)[1])

    def test_shared_and_limit_straddling_cells_cannot_supply_terminal_texture(self):
        traces = (3, 7, 11)
        bounds = ((-.5, 120.), (126., 216.), (220., 339.5))
        indices = ((0, 1, 2), (3,), (4, 5))
        parts = tuple(NativeMaterialCompartment(i, FiniteInterval(*limits), (), group)
                      for i, (limits, group) in enumerate(zip(bounds, indices, strict=True), 1))
        rows = (12, 18, 32, 166, 290, 324, 170)
        cells = tuple((ObservationId(f"cell:{i}"), Box(5, y, 10, y+5)) for i, y in enumerate(rows))
        inventory = Record(geometry=Record(compartments=parts))
        template = Record(frame_width_px=FiniteInterval(100., 108.), pitch_px=FiniteInterval(101., 116.))
        ends = tuple(PairedScanEnd("abcdef", ObservationId(name), ((7, 8),)*3) for name in ("start", "end"))

        def plan(contacts):
            inside, outside = _texture_plan(inventory, cells, traces, contacts, template, 340, 2)
            return tuple(tuple(row[3].top for row in group) for group in (inside, outside))

        self.assertEqual(plan(ends), ((32, 166, 290), (12, 324)))
        self.assertEqual(plan(()), ((166,), ()))
        self.assertEqual(plan((ends[0], ends[0])), ((166,), ()))
        self.assertEqual(plan((ends[0], PairedScanEnd("abcdef", None, ()))), ((166,), ()))
