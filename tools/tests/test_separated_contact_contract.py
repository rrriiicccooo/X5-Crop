"""Proof boundaries for spare-film terminal contacts and original texture runs."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_separated_contact import (
    SeparatedContact, _StockSlice, _connect, _probe_start, _registered_contact,
)
from x5crop.detection.photo_geometry.native_separated_run import _continuous_run
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis


class SeparatedLinkTest(unittest.TestCase):
    def setUp(self):
        self.traces = (10, 40, 70)
        self.colors = ((np.array([[1., 0., 0., -200.]]),), np.full(3, 500), np.full(3, 63000))
        y, x = np.indices((160, 80))
        self.source = np.repeat(np.where(y >= 68, 10000+600*(y % 5+x % 5), 100)[:, :, None], 3,
                                axis=2).astype(np.uint16)

    def face(self, pos):
        return SeparatedContact(ObservationId(f"face:{pos}"),
            tuple((t, pos, FiniteInterval(pos-2., pos+1.)) for t in self.traces))

    def link(self, *, high=True, replay=None, budget=True, position=None):
        source = self.source if high else self.source[::-1]
        before, after = (40, 68) if high else (92, 120)
        y = 48 if high else 104
        wall = _StockSlice(y, np.ones((8, 80), bool), _rgb_bytes(source[y:y+8]))
        line = Row(vertices=(((after if high else before)-.5 if position is None else position, 0.),),
                   reference_trace_px=40.)
        anchors = tuple(GuardedSceneRay(3 if high else 1, t, ObservationId(f"scene:{i}"),
                        Box(t-4, 120, t+5, 130) if high else Box(t-4, 30, t+5, 40), i, "ff", True)
                        for i, t in enumerate(self.traces))
        return _connect(source if replay is None else None, source.shape[:2], high,
            (self.face(before), self.face(after)), 80, anchors, self.colors, 2, 5,
            Row(reserve=lambda *args, **kwargs: budget), 0, replay,
            wall=wall, line=line, small=2, broad=4, reach=18, radius=2)

    def test_both_directions_have_complete_replay_and_ordered_probes(self):
        for high in (True, False):
            link = self.link(high=high)
            self.assertEqual(len(link.probes), 3)
            self.assertEqual(self.link(high=high, replay=link), link)
            self.assertEqual([p.cell.top for p in link.probes], [80 if high else 75]*3)
            with self.assertRaises(ValueError):
                replace(link, anchors=(link.anchors[0],)*3)
            self.assertFalse(self.link(high=high, position=55.).probes)
            self.assertIsNone(self.link(high=high, budget=False))

    def test_one_pixel_break_constant_front_and_second_dark_band_preserve_the_negative_read(self):
        original = self.source.copy()
        for part, value in (((101, 8), 100), ((101, 42), 65535),
                            ((slice(80, 85), slice(38, 43)), 7000), ((slice(74, 78), slice(8, 13)), 100)):
            self.source[:] = original
            self.source[part] = value
            link = self.link()
            self.assertFalse(link.probes)
            self.assertEqual(self.link(replay=link), link)

    def test_changed_wall_pixel_fails_replay_even_when_the_median_is_unchanged(self):
        link = self.link()
        first, *rest = link.original_strips
        raw = bytearray.fromhex(first)
        raw[2*5*6] ^= 1
        with self.assertRaisesRegex(ValueError, "wall pixels"):
            self.link(replay=replace(link, original_strips=(raw.hex(), *rest)))

    def test_contact_needs_a_single_registered_signed_line_in_all_channels(self):
        contact = self.face(68)
        hits = dict.fromkeys(range(3), contact.contacts)
        line = Row(reference_trace_px=40., vertices=((67.5, 0.),))
        identity = contact.edge_id
        points = {ObservationId(f"point:{t}"): Row(transition_id=ObservationId(f"point:{t}"),
            query_id="same", trace_coordinate_px=t, polarity=1, canonical_coordinate_px=67.5, gradient_z=6.,
            tone_z=5., left_tone_mean=4., right_tone_mean=50., localization_interval_px=FiniteInterval(66., 69.))
            for t in self.traces}
        edge = Row(observation_id=identity, polarity=1, measurement_basis=Basis.DIRECT_TRACE,
            evidence_state=BoundaryEvidenceState.SUPPORT, sequence_connection_constraint=None, aggregate_support_id=None,
            added_regional_tone_role=None, raw_evidence_group_id=None, native_broad_supports=(),
            native_terminal_interface_id=None, physical_line_region=line, trace_coordinates_px=self.traces,
            transition_ids=tuple(points), full_position_interval_px=FiniteInterval(65., 70.),
            position_protection_interval_px=FiniteInterval(62., 76.))
        def check(edges, registered, channels):
            return _registered_contact(channels, edges, points, Row(trace_positions_px=self.traces), 2,
                                       1, True, registered)
        self.assertEqual(check((edge,), points, hits), (contact, edge))
        self.assertIsNone(check((edge, edge), points, hits))
        self.assertIsNone(check((edge,), {}, hits))
        self.assertIsNone(check((edge,), points, {0: hits[0], 1: hits[1]}))
        self.assertEqual(_probe_start(contact, edge, points, True, 2), 79)
        self.assertEqual(_probe_start(contact, edge, points, False, 2), 60)
        next(iter(points.values())).polarity = -1
        self.assertIsNone(check((edge,), points, hits))

    def test_both_cells_must_contain_detail_and_a_common_gradient_footprint(self):
        parent = ObservationId("scene:pair")
        a, b = Box(31, 0, 49, 18), Box(31, 18, 49, 36)
        row = (3, 40, parent, a, 1)
        # A central bright square supplies gradients on both axes in each
        # registered cell. Random fine grain may average out on the 4x4 grid.
        texture = np.full((36, 18, 3), 9000, dtype=np.uint16)
        for start in (0, 18):
            texture[start+5:start+13, 5:13] = 50000

        def run(data):
            encoded = {a: _rgb_bytes(data[:18]), b: _rgb_bytes(data[18:])}
            return _continuous_run(row, (a, b), encoded, self.colors, self.traces, 4, 9)

        selected = run(texture)
        self.assertIsNotNone(selected)
        self.assertEqual(selected.ray.scene_parent_id, parent)
        self.assertEqual(selected.ray.cell, Box(31, 0, 49, 36))
        with self.assertRaises(ValueError):
            replace(selected, bands=(Box(31, 0, 40, 18), Box(39, 18, 49, 36)))
        self.assertIsNone(run(np.full_like(texture, 9000)))
        split = texture.copy()
        split[:18, 10:] = 100
        split[18:, :9] = 100
        self.assertIsNone(run(split))
        texture[0, 9] = 65535
        self.assertIsNone(run(texture))
