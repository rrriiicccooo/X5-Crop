"""Separate short terminal scenes without manufacturing a frame edge or its authority."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState
from x5crop.detection.photo_geometry.native_guarded_lattice_scene import refute_guarded_bound_roles
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.native_terminal_strip_texture import (
    _full_material_lines, _screen_cells, _separate_photos,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis


class TerminalStripTextureTest(unittest.TestCase):
    @staticmethod
    def scenes(starts=(40, 180, 320)):
        return tuple(GuardedSceneRay(i, t, ObservationId(f"cell:{i}:{k}"),
            Box(t-1, start, t+2, start+3), k, "", True)
            for i, start in enumerate(starts, 1) for k, t in enumerate((3, 11, 18)))

    @staticmethod
    def measure(rays):
        return _separate_photos(("00",)*len(rays), rays, 3, FiniteInterval(90., 100.), 24, 4)

    def test_one_global_chain_and_all_three_regions_per_photo(self):
        rays = self.scenes()
        proof = self.measure(rays)
        # Equal raw ends. The central cells have the smallest projected end.
        self.assertEqual(proof.chain, tuple(r.scene_parent_id for r in rays[1::3]))
        self.assertEqual(len(proof.scene_parents), 9)
        self.assertFalse(self.measure(rays[:-1]).chain)
        self.assertFalse(self.measure((*rays[:-1], replace(rays[-1], separate_from_stock=False))).chain)
        self.assertFalse(self.measure((*rays[:-1], replace(rays[-1], scene_parent_id=rays[0].scene_parent_id))).chain)
        self.assertFalse(self.measure(self.scenes((40, 154, 320))).chain)  # Full raster guard still applies.
        # Each pair can be separated by choosing a different end of the middle photo.
        # No single ordered chain of three cells survives.
        two = self.scenes((40, 175, 265))
        other = tuple(replace(r, scene_parent_id=ObservationId(f"other:{r.region}"))
                      for r in self.scenes((40, 130, 265))[3:6])
        self.assertFalse(self.measure((*two, *other)).chain)
        with self.assertRaises(ValueError):
            replace(proof, chain=proof.chain[::-1])
        with self.assertRaises(ValueError):
            replace(proof, confirmed=proof.confirmed[:-1])

    def test_original_patch_replay_keeps_parent_median_and_all_reads(self):
        ray = self.scenes()[0]
        plan = ((1, ray.trace, ray.scene_parent_id, ray.cell, 0),)
        source = np.zeros((60, 24, 3), dtype=np.uint16)
        inv = NS(original_medians=((ray.cell, ray.scene_parent_id, (0., 0., 0.)),))
        calls = []
        def reserve(stage, cost, memory, *, retain=0):
            calls.append((cost, memory, retain))
            return True
        args = (plan, inv, (np.ones((1, 4)),), np.ones(3), np.ones(3),
                NS(boundary_axis_scale_px_per_mm=FiniteInterval.exact(75.)), NS(reserve=reserve), 0)
        samples, rays = _screen_cells(source, *args, None)
        self.assertFalse(rays)
        self.assertGreater(calls[0][2], 0)
        self.assertEqual(_screen_cells(None, *args, NS(original_cells=samples)), (samples, []))
        self.assertEqual(calls[0], calls[1])
        for original in ((), samples*2, ("ff"*54,)):
            with self.assertRaises(ValueError):
                _screen_cells(None, *args, NS(original_cells=original))

    def test_material_is_only_counterevidence_for_a_single_inward_terminal_binding(self):
        traces = (3, 11, 18)
        ids = tuple(ObservationId(f"peak:{i}") for i in traces)
        identity = ObservationId("boundary-edge:1")
        span = FiniteInterval(18., 22.)
        angle = FiniteInterval(-1., 1.)
        region = PhysicalLineRegion(11.5, ((18., -.01), (22., .01)))
        query = NS(query_id="read", trace_positions_px=traces, lane_id="lane", boundary_axis="x",
                   boundary_axis_scale_px_per_mm=75., trace_axis_scale_px_per_mm=75.)
        peaks = tuple(NS(query_id="read", native_broad_luma=True, transition_id=i, polarity=-1,
            trace_coordinate_px=t, physical_position_interval_px=span) for i, t in zip(ids, traces, strict=True))
        measurement = NS(query=query, coverage=NS(complete=True), broad_material_transitions=peaks)
        edge = NS(observation_id=identity, reference_trace_px=11.5, full_position_interval_px=span,
            full_direction_interval_degrees=angle, transition_ids=ids, trace_coordinates_px=traces,
            measurement_basis=Basis.BROAD_MATERIAL_TRACE, sequence_connection_constraint=None,
            physical_line_region=region, position_protection_interval_px=None, polarity=-1,
            evidence_state=BoundaryEvidenceState.SUPPORT, aggregate_support_id=None,
            native_broad_supports=(), added_regional_tone_role=None)

        def collect(q=query, readings=(measurement,), paid=True):
            return _full_material_lines(q, readings, (edge,), NS(reserve=lambda *a, **kw: paid))
        self.assertFalse(collect(paid=False))
        self.assertFalse(collect(readings=(measurement, measurement)))
        self.assertFalse(collect(NS(**{**vars(query), "lane_id": "other"})))
        self.assertFalse(collect(readings=(NS(**{**vars(measurement), "broad_material_transitions": peaks[:-1]}),)))
        line, = collect()
        texture = replace(self.measure(self.scenes()), material_lines=(line,))
        binding = NS(observation_id=identity, full_position_interval_px=span,
            line_evidence=NS(observation_id=identity, reference_trace_px=11.5, fit_direction_interval_degrees=angle,
                physical_position_offset_px=FiniteInterval.exact(0.), physical_line_region=region,
                sequence_connection_constraint=None))

        def run(*, saved=texture, limit=100000, role=1, related=(), bound=(identity,), direction=1):
            roles = NativeOrdinalRoleEvidence(direction, (1, 2, 3), (), (), (), original_scene_rays=saved.confirmed)
            owner = NS(partition=NS(compartments=roles.compartments), ordinal_roles=roles, source_shape=(400, 24),
                       connected_optical=NS(terminal_texture=saved, paired_texture=None))
            fit = NS(template=NS(direction=direction, count=3), adjacency_relations=related, bound_observation_ids=bound,
                role_bindings=tuple(binding if i == role else None for i in range(6)),
                model_full_role_intervals_px=(span,)*6)
            return refute_guarded_bound_roles(owner, (fit,), {identity: edge}, transition_guard_px=4, work_limit=limit)

        conflict, cost = run()
        self.assertEqual(conflict.transition_ids, ids)
        self.assertEqual(run(role=4, direction=-1)[0].role_index, 4)
        self.assertIsNone(run(limit=cost-1)[0])
        self.assertIsNone(run(related=(object(),))[0])
        self.assertIsNone(run(bound=(identity, ObservationId("other")))[0])
        self.assertIsNone(run(role=3)[0])
        self.assertIsNone(run(saved=replace(texture, material_lines=()))[0])
        wider = replace(line, positions=(*line.positions[:2], FiniteInterval(18., 42.)))
        self.assertIsNone(run(saved=replace(texture, material_lines=(wider,)))[0])
