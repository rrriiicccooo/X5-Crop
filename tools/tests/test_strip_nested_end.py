"""A raw group alone cannot transfer a separator to a retained ending."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

from x5crop.domain import EvidenceState, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState, BoundaryRole
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity,
)
from x5crop.detection.photo_geometry.template_direct_role_authority import DirectRoleAuthorityBasis
from x5crop.detection.photo_geometry.template_strip_end import measure_nested_end, nested_end_site, register_nested_ends
from x5crop.detection.photo_geometry.template_strip_completion import strip_recovery_plan


class NestedStripEndTest(unittest.TestCase):
    def setUp(self):
        query = Row(query_id='original', trace_positions_px=(1, 10, 14, 20))
        positions = {}
        peaks = []

        def edge(key, position, *, start=False, subset=False):
            traces = (1, 10, 20) if subset else query.trace_positions_px
            ids = tuple(ObservationId(f"peak-{start}-{t}") for t in traces)
            if not subset:
                for t, k in zip(traces, ids, strict=True):
                    box = FiniteInterval(position-1., position+1.)
                    positions[k] = (t, box)
                    peaks.append(Row(trace_coordinate_px=t, transition_id=k, query_id=query.query_id,
                        physical_position_interval_px=box, polarity=1 if start else -1))
            return Row(observation_id=ObservationId(key), run_id=key, trace_coordinates_px=traces,
                transition_ids=ids, raw_evidence_group_id=None if start else ObservationId('group'),
                qualified_anchor_roles=(BoundaryRole.START if start else BoundaryRole.END,),
                measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE, polarity=1 if start else -1,
                evidence_state=BoundaryEvidenceState.SUPPORT, reference_trace_px=10., sequence_connection_constraint=None,
                physical_line_region=object(), full_direction_interval_degrees=FiniteInterval.exact(0.),
                effective_full_position_interval_px=FiniteInterval(position-2., position+2.),
                position_protection_interval_px=FiniteInterval(14., 24.) if subset else None)

        self.edges = self.bound, self.parent, self.start = (
            edge('bound', 20., subset=True), edge('measured', 20.), edge('start-3', 35., start=True))
        self.peaks = peaks
        self.group = Row(query=query, transitions=tuple(peaks), coverage=Row(complete=True))
        self.roles = Row(direction=1, positions_by_transition=positions)
        walls = tuple(Row(observation_id=ObservationId(f'wall-{i}'), gap_interval_px=FiniteInterval(14., 16.),
            left_edge_observation_id=ObservationId(f'end-{i}'), right_edge_observation_id=ObservationId(f'start-{i+1}'))
            for i in range(1, 5))
        self.bands = walls
        self.band = walls[1]
        self.band.left_edge_observation_id = self.parent.observation_id
        self.band.left_run_id = self.parent.run_id
        self.band.right_run_id = self.start.run_id
        self.band.transition_ids = self.parent.transition_ids + self.start.transition_ids
        self.band.material_polarity = SeparatorMaterialPolarity.DARK
        self.band.measurement_basis = SeparatorBandMeasurementBasis.DIRECT_TRACE
        self.band.evidence_state = BoundaryEvidenceState.SUPPORT
        self.band.native_gap_bound = None
        strip = Row(band_ids=tuple(b.observation_id for b in walls))
        self.divider = Row(signed_strip_order=True, roles=self.roles, partition=Row(unassigned=()),
                           connected_optical=Row(paired_strip=strip))
        line = Row(physical_position_offset_px=FiniteInterval.exact(0.), sequence_connection_constraint=None)
        slots = [Row(observation_id=ObservationId(f'{side}-{i}')) for i in range(1,6) for side in ('start','end')]
        slots[3] = Row(observation_id=self.bound.observation_id, line_evidence=line, binding_support_id='left',
                       full_position_interval_px=FiniteInterval(17., 23.))
        slots[4:6] = [None, None]
        self.fit = Row(template=Row(direction=1, count=5), role_bindings=tuple(slots), frame_width_inference=None,
                       bound_observation_ids=tuple(b.observation_id for b in slots if b))

    def measure(self):
        site = (2, self.fit.role_bindings[3], self.band)
        return measure_nested_end(site, self.edges, self.bands, (self.group,), self.roles)

    def test_one_real_gap_preserves_both_full_extents_and_exact_roles(self):
        result = self.measure()
        self.roles.compartments = (Row(original_trace_bounds=(None,)*4),)*5
        def register(ok):
            return register_nested_ends(self.divider.connected_optical.paired_strip, self.edges, self.bands,
                (self.group,), self.roles, Row(reserve=lambda *a, **kw: ok))
        self.assertEqual(register(True), (result,))
        self.assertEqual(register(False), ())
        self.divider.connected_optical.nested_ends = (result,)
        self.assertEqual(nested_end_site(self.fit, self.divider, self.bands), result)
        self.assertEqual(result.raw_gap_px, FiniteInterval(13., 17.))
        self.assertEqual(result.full_gap_px, FiniteInterval(9., 23.))
        self.assertIsNone(strip_recovery_plan(self.fit, self.divider, self.bands, ()))
        keys, wanted = strip_recovery_plan(self.fit, self.divider, self.bands, (), nested_end=result)
        self.assertEqual(keys, (self.band.observation_id, self.bands[2].observation_id))
        self.assertEqual(wanted, ((4, self.start.observation_id), (5, self.bands[2].left_edge_observation_id)))
        self.assertIsNone(strip_recovery_plan(self.fit, self.divider, self.bands, (),
                                            nested_end=replace(result, ordinal=3)))
        left = self.fit.role_bindings[3]
        right = Row(observation_id=self.start.observation_id, line_evidence=left.line_evidence,
                    binding_support_id='right', full_position_interval_px=FiniteInterval(33., 37.))
        self.fit.role_bindings = self.fit.role_bindings[:4] + (right,) + self.fit.role_bindings[5:]
        direct = Row(facts=tuple(Row(role_index=i, observation_id=b.observation_id, state=EvidenceState.SUPPORTED,
            bases=(DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,)) for i, b in enumerate((left, right), 3)))
        self.assertTrue(result.supports(self.fit, direct, ('original',)))
        self.assertFalse(result.supports(self.fit, direct, ('other',)))
        with patch.object(direct.facts[0], 'bases', ()):
            self.assertFalse(result.supports(self.fit, direct, ('original',)))
        with patch.object(right, 'full_position_interval_px', FiniteInterval(20., 37.)):
            self.assertFalse(result.supports(self.fit, direct, ('original',)))

    def test_identity_polarity_trace_and_authority_cannot_be_borrowed(self):
        for obj, key, value in (
            (self.band, 'native_gap_bound', object()), (self.band, 'evidence_state', BoundaryEvidenceState.CONTRADICTION),
            (self.band, 'material_polarity', SeparatorMaterialPolarity.LIGHT),
            (self.bound, 'raw_evidence_group_id', None), (self.bound, 'qualified_anchor_roles', ()),
            (self.bound, 'transition_ids', self.parent.transition_ids),
            (self.bound, 'position_protection_interval_px', FiniteInterval(14., 33.)),
            (self.bound, 'trace_coordinates_px', (1, 14, 20)), (self.band, 'transition_ids', self.band.transition_ids[1:]),
            (self.group.coverage, 'complete', False), (self.peaks[0], 'polarity', 1),
            (self.peaks[0], 'query_id', 'other'), (self.group, 'transitions', self.group.transitions[1:]),
            (self.group, 'transitions', self.group.transitions+(self.peaks[0],))):
            with self.subTest(field=key), patch.object(obj, key, value):
                self.assertIsNone(self.measure())
