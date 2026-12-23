"""Independent transition, scene and constant-pitch evidence in a measured strip."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState, BoundaryRole
from x5crop.detection.photo_geometry.native_partition_anchor import (
    BracketedSceneSide, PartitionReferenceConflict, refute_aggregate_wall, refute_partition_anchor,
)
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_partition_width import (
    PartitionFaceRead, PartitionWidthRead, _face_plan, _position, _signed_rows, _width_pairs,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.template_model import SeparatorRelation, SeparatorRelationKind, SequenceBindingUse


class RegionalWallConflictTest(unittest.TestCase):
    def setUp(self):
        traces = (5, 15, 25, 35, 45, 55)
        query = Record(query_id="rays", trace_positions_px=traces)
        peaks = tuple(Record(transition_id=ObservationId(f"region:{i}"), spatial_region_index=i,
            trace_coordinate_px=10+20*i, contributing_trace_coordinates_px=traces[i*2:i*2+2],
            contributing_trace_ordinals=(i*2, i*2+1), polarity=1, polarity_support_count=2,
            query_id=query.query_id, physical_position_interval_px=FiniteInterval(143., 155.)) for i in range(3))
        self.measurement = Record(query=query, cross_height_transitions=peaks)
        self.line = line = Record(observation_id=ObservationId("edge"), reference_trace_px=30.,
            physical_line_region=PhysicalLineRegion(30., ((150., .01),)), sequence_connection_constraint=None,
            physical_position_offset_px=FiniteInterval.exact(0.), fit_direction_interval_degrees=FiniteInterval(-1., 1.))
        interval = FiniteInterval(141., 156.)
        self.edge = Record(**vars(line), measurement_basis=BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
            native_broad_supports=(), added_regional_tone_role=None, raw_evidence_group_id=None,
            polarity=1, transition_ids=tuple(p.transition_id for p in peaks), trace_coordinates_px=(10, 30, 50),
            evidence_state=BoundaryEvidenceState.SUPPORT, full_position_interval_px=interval,
            effective_full_position_interval_px=interval, position_protection_interval_px=None,
            full_direction_interval_degrees=FiniteInterval(-2., 2.))
        binding = Record(observation_id=line.observation_id, line_evidence=line, use=SequenceBindingUse.PHASE_ANCHOR,
                         full_position_interval_px=interval, fit_position_interval_px=interval)
        self.fit = Record(role_bindings=(None, binding)+(None,)*6, model_full_role_intervals_px=(interval,)*8,
                          template=Record(count=4, direction=1), adjacency_relations=())
        parts = tuple(Record(ordinal=i+1, witness_indices=(i,),
            original_trace_bounds=tuple((t, FiniteInterval(a, b)) for t in traces))
            for i, (a, b) in enumerate(((0, 108), (120, 230), (240, 330), (335, 420))))
        self.gap = Record(ordinal=3, cores=((100, 121), (230, 241)), closing=object())
        self.divider = Record(roles=Record(compartments=parts, direction=1),
            partition=Record(compartments=parts, unassigned=()),
            connected_optical=Record(tapered_stock=Record(gap=self.gap)))

    def check(self, other=None, limit=100000):
        return refute_aggregate_wall(self.divider, (self.fit, other or self.fit),
            {self.edge.observation_id: self.edge}, (self.measurement,), 11, limit)

    def test_aggregate_respects_the_complete_shared_domain_and_never_uses_a_probe_as_a_face(self):
        parts = self.divider.roles.compartments
        parts[2].witness_indices = ()
        plan = Record(ordinal=3, spans=((100, 121), (225, 235), (325, 335)), applies_to=lambda fits: True)
        self.divider.roles.reserved_interior = 3
        self.divider.connected_optical = Record(tapered_stock=None, interior_order=Record(plan=plan))
        conflict, cost = self.check()
        self.assertEqual(conflict.wall, FiniteInterval(99.5, 120.5))
        self.assertIsNone(self.check(limit=cost-1)[0])
        peer = ObservationId("peer")
        step = SeparatorRelation(1, SeparatorRelationKind.NARROW, FiniteInterval.exact(-1.), -1.,
            ObservationId("band"), self.edge.observation_id, peer, FiniteInterval.exact(2.), 2.)
        self.fit.adjacency_relations = (step,)
        self.assertIsNone(self.check()[0])
        self.fit.role_bindings = (*self.fit.role_bindings[:2], Record(observation_id=peer,
            use=SequenceBindingUse.PHASE_ANCHOR), *self.fit.role_bindings[3:])
        self.assertEqual(self.check()[0], conflict)
        self.fit.adjacency_relations = (replace(step, relation_ordinal=2),)
        self.assertIsNone(self.check()[0])
        self.fit.adjacency_relations = ()
        original = parts[0].original_trace_bounds
        parts[0].original_trace_bounds = tuple((t, FiniteInterval(0., 133.)) for t, _ in original)
        self.assertIsNone(self.check()[0])
        parts[0].original_trace_bounds = original
        parts[1].witness_indices, parts[2].witness_indices = (), (2,)
        plan.ordinal = self.divider.roles.reserved_interior = 2
        self.assertIsNone(self.check()[0])

    def test_every_ray_and_every_projection_must_miss_the_same_through_wall(self):
        proof, cost = self.check()
        self.assertEqual((proof.divider_ordinal, proof.trace), (1, 25))
        self.assertEqual(self.check(limit=cost), (proof, cost))
        self.assertIsNone(self.check(limit=cost-1)[0])
        changed = Record(**vars(self.fit))
        changed.model_full_role_intervals_px = (FiniteInterval(131., 151.),)*8
        self.assertIsNone(self.check(changed)[0])
        with self.assertRaises(ValueError):
            replace(proof, original=FiniteInterval(131.5, 150.))
        self.edge.position_protection_interval_px = FiniteInterval(131.6, 160.)
        self.assertIsNone(self.check()[0])
        self.edge.position_protection_interval_px = None
        self.measurement.cross_height_transitions[0].physical_position_interval_px = FiniteInterval(111., 155.)
        self.assertIsNone(self.check()[0])

    def test_interruption_shared_texture_or_missing_contributor_cannot_disprove_an_edge(self):
        self.gap.ordinal = 1
        self.assertIsNone(self.check()[0])
        self.gap.ordinal = 3
        self.divider.partition.unassigned = (Record(intersected_ordinals=(1, 2)),)
        self.assertIsNone(self.check()[0])
        self.divider.partition.unassigned = ()
        peak = self.measurement.cross_height_transitions[2]
        peak.polarity_support_count = 1
        self.assertIsNone(self.check()[0])
        peak.polarity_support_count = 2
        peak.contributing_trace_coordinates_px = (45, 54)
        self.assertIsNone(self.check()[0])


class BracketedReferenceTest(unittest.TestCase):
    def check(self, *, direction=1, local=False, change=False, extra=False, own=False,
              missing=False, wider=False, limit=100000):
        traces = (6, 13, 26, 34)
        keys = tuple(ObservationId(f"peak:{v}") for v in traces)
        key = ObservationId("original")
        # Direct check: a trailing edge at 185 misses the scene at 200.
        # Triple: leading edge at 185 covers its own scene at 193 but
        # 100, 185, 240 cannot share a pitch even with unrelated slopes.
        at = 1 if own else 2
        if direction < 0:
            at = 5-at
        bounds = FiniteInterval(183., 187.)
        line = Record(observation_id=key, reference_trace_px=20., sequence_connection_constraint=None,
            physical_line_region=Record(reference_trace_px=20., vertices=((185., .02),)),
            physical_position_offset_px=FiniteInterval.exact(0.))
        edge = Record(**vars(line), measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
            evidence_state=BoundaryEvidenceState.SUPPORT, aggregate_support_id=None,
            added_regional_tone_role=None, native_broad_supports=(), polarity=-1 if own else 1,
            transition_ids=keys, trace_coordinates_px=traces, full_position_interval_px=bounds,
            effective_full_position_interval_px=bounds, full_direction_interval_degrees=FiniteInterval(-2., 2.),
            position_protection_interval_px=None,
            qualified_anchor_roles=(BoundaryRole.END if at % 2 else BoundaryRole.START,))
        bound = Record(observation_id=key, use=SequenceBindingUse.PHASE_ANCHOR,
                       line_evidence=line, full_position_interval_px=bounds)
        roles = [None]*6
        roles[0 if own else at-2] = Record(observation_id=ObservationId("other"), use=SequenceBindingUse.PHASE_ANCHOR)
        roles[at] = bound
        def fit():
            return Record(template=Record(direction=direction, count=3),
                phase_lattice_fit=Record(direction=direction), calibrated_nominal_grid_fit_state=None,
                adjacency_relations=(), role_bindings=tuple(roles), model_full_role_intervals_px=(bounds,)*6)
        first, other = fit(), fit()
        if change:
            other.role_bindings = (None,)*6
        if local:
            other.adjacency_relations = (Record(),)
        if wider:
            other.model_full_role_intervals_px = (FiniteInterval(160., 210.),)*6
        cells = tuple((Box(x, y, x+2, y+2), region) for y in (100, 200, 193, 230, 240, 300)
                      for region, x in enumerate((4, 12, 28)))
        data = dict(zip(keys, ((t, bounds) for t in traces), strict=True))
        if extra:
            data[keys[1]] = (13, FiniteInterval(120., 240.))
        if missing:
            del data[keys[0]]
        source = Record(direction=direction, original_witnesses=cells,
            original_scene_parents=tuple(ObservationId(f"cell:{i}") for i in range(len(cells))),
            compartments=(Record(original_trace_bounds=tuple((t, None) for t in traces)),)*3, scan_end_faces=None,
            connected_scene_sides=tuple(Record(witnesses=(i, i+1, i+2)) for i in range(0, 18, 3)),
            positions_by_transition=data)
        divider = Record(roles=source, source_shape=(360, 41), partition=Record(unassigned=()),
                         connected_optical=Record(connected_rails=Record(), partition_scenes=Record()))
        return refute_partition_anchor(divider, (first, other), {key: edge}, (edge,), (), guard=4, work_limit=limit)

    def test_all_variants_and_all_native_peaks_must_disagree(self):
        for own in (True, False):
            for direction in (1, -1):
                fact, cost = self.check(own=own, direction=direction)
                self.assertIsInstance(fact, PartitionReferenceConflict)
                self.assertEqual(len(fact.scene_sides), 1 if own else 2)
                self.assertIsNone(self.check(own=own, direction=direction, limit=cost-1)[0])
                for flag in ("extra", "missing", "wider", "change"):
                    self.assertIsNone(self.check(own=own, direction=direction, **{flag: True})[0])
                with self.assertRaises(ValueError):
                    replace(fact, guard_px=50)
        self.assertIsNone(self.check(local=True)[0])

    def test_all_regions_have_to_bracket_the_reference(self):
        parents = tuple(ObservationId(f"parent:{i}") for i in range(3))
        boxes = (Box(1, 90, 5, 100), Box(9, 110, 12, 120), Box(29, 100, 35, 110))
        scene = BracketedSceneSide(0, parents, boxes)
        self.assertGreater(scene.limit(20., False), 110.)
        self.assertLess(scene.limit(20., True), 100.)
        self.assertIsNone(scene.limit(10., True))
        self.assertIsNone(scene.limit(36., False))
        self.assertIsNone(replace(scene, parent_ids=(parents[0],)*3).limit(20., False))


class PartitionFaceTest(unittest.TestCase):
    def test_cut_plan_respects_previous_reads_and_source_end(self):
        bounds = tuple(Record(extent=Box(0, i, 100, i+300)) for i in (40, 490, 900))
        plan = _face_plan(bounds, (1300, 100), (8, 16, 2), ((458, 479),))
        self.assertEqual(plan, ((22, 38), (342, 358), (480, 488), (792, 808)))
        self.assertFalse(_face_plan(bounds, (1300, 100), (8, 16, 2), ((458, 485),)))
        crowded = (bounds[0], Record(extent=Box(0, 450, 100, 750)), bounds[-1])
        self.assertFalse(_face_plan(crowded, (1300, 100), (8, 16, 2), ((418, 439),)))
        self.assertFalse(_face_plan(bounds[1:], (1300, 100), (8, 16, 2), ()))

    def test_signed_scene_uses_first_transition_and_all_regions(self):
        traces = (4, 8, 15, 18, 24, 29, 35, 40, 48)
        pixels = np.zeros((len(traces), 48, 3))
        pixels[:, 8:] = 4096.
        plane = np.array([[1., 0., 0., -100.]])
        def read():
            return _signed_rows(pixels, 4, 12, False, (4, 8, 2), plane, np.zeros(3), np.full(3, 65535.))
        rows = read()
        self.assertEqual(rows, (20,)*len(traces))
        self.assertEqual(_position(rows, traces, 26., 1, 4, 12, False), FiniteInterval(3.5, 19.5))
        pixels[:3, 8:12, 1] = 0.
        self.assertEqual(read()[:3], (None,)*3)
        self.assertIsNone(_position(read(), traces, 26., 1, 4, 12, False))
        pixels[5, 3] = 4096.
        self.assertFalse(read())

    def test_measurements_cannot_reuse_a_face_or_merely_repeat_the_prior(self):
        query = Record(query_id="query", lane_id="lane")
        def face(x, high):
            start = x if high else x-4
            return PartitionFaceRead(start, start+4, "aa", (), FiniteInterval(x-4., x+4.))
        faces = (face(10, False), face(110, True), face(151, False), face(251, True))
        for direction in (-1, 1):
            template = Record(frame_width_px=FiniteInterval(90., 110.), direction=direction)
            width = _width_pairs(faces, query, template, "source")
            self.assertEqual(len(width.pairs), 2)
            self.assertEqual(width.pairs[0].width_px, FiniteInterval(92., 108.))
            self.assertTrue(width.pairs[0].evidence_group_ids.isdisjoint(width.pairs[1].evidence_group_ids))
            PartitionWidthRead(faces, width)
            with self.assertRaises(ValueError):
                PartitionWidthRead(faces[:-1], width)
            self.assertIsNone(_width_pairs((*faces[:2], *faces[:2]), query, template, "source"))
            self.assertIsNone(_width_pairs((*faces[:3], face(240, True)), query, template, "source"))
            self.assertIsNone(_width_pairs((*faces[:3], replace(faces[-1], position_px=None)), query, template, "source"))
