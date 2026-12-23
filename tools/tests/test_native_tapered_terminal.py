"""An unbroken scanner-to-stock transition can veto a fixed outer role, never locate a photo."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, EvidenceState, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.measurement_model import MaterialBackgroundSide
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState, BoundaryRole, spatial_support_region_index
from x5crop.detection.photo_geometry.native_stock_photo_contact import grid_end_contacts
from x5crop.detection.photo_geometry.template_direct_role_authority import DirectRoleAuthorityBasis
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_interior_divider import (
    DividerSideSite, InteriorDividerRead, _common_rise, entry_conflict,
)
from x5crop.detection.photo_geometry.native_interior_terminal import interior_end_conflict, measure_interior_end
from x5crop.detection.photo_geometry.native_tapered_terminal import _face, exterior_conflict, measure_stock_ends
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis
from x5crop.detection.photo_geometry.template_model import ContactRelation, SequenceBindingUse as Use


class StockEndsTest(unittest.TestCase):
    def setUp(self):
        self.source = np.full((512, 61, 3), 19000, dtype=np.uint16)
        self.traces = (8, 19, 30, 41, 52)
        self.query = Row(trace_positions_px=self.traces)
        self.edges, self.raw = {}, {}
        self.chains = [[], []]
        for high, x in enumerate((64, 447)):
            pixels = self.source[::-1] if high else self.source
            pixels[:64] = 60000
            pixels[64:88] = 1000
            sign = 2*high-1
            key = Id(f'end:{x}')
            peaks = tuple(Id(f'p:{x}:{t}') for t in self.traces)
            for p, t in zip(peaks, self.traces, strict=True):
                self.raw[p] = Row(transition_id=p, trace_coordinate_px=t, polarity=sign, query_id='q',
                    canonical_coordinate_px=x, physical_position_interval_px=Span(x-6., x+6.))
            self.edges[key] = Row(observation_id=key, evidence_state=BoundaryEvidenceState.SUPPORT, polarity=sign,
                reference_trace_px=30., canonical_position_px=x, transition_ids=peaks, trace_coordinates_px=self.traces,
                measurement_basis=Basis.DIRECT_TRACE, raw_evidence_group_id=None, sequence_connection_constraint=None,
                physical_line_region=PhysicalLineRegion(30., ((float(x), 0.),)),
                full_position_interval_px=Span(x-8., x+8.),
                effective_full_position_interval_px=Span(x-8., x+8.), position_protection_interval_px=None,
                full_direction_interval_degrees=Span(-1., 1.))
            for i, t in enumerate((19, 41)):
                a = 100+16*i
                y = 512-a-12 if high else a
                self.chains[i].append(Row(cell=Box(t-4, y, t+5, y+12), trace=t, separate_from_stock=True,
                    scene_parent_id=Id(f'c:{x}:{i}'), original_rgb_hex=_rgb_bytes(self.source[y:y+12, t])))

    def measure(self, replay=None, visits=10**8, interior=None):
        work = NativeCompartmentBudget('scan', 'lane', available_value_visits=visits,
                                       persistent_input_bytes=0, maximum_temporary_bytes=10**8)
        limits = (np.array((59000,)*3+(-1000,)*3), np.array((61000,)*3+(1000,)*3),
                  np.full(3, 58000), np.full(3, 57000))
        reads = measure_stock_ends(self.source if replay is None else None, (512, 61), self.query, 160,
            self.edges, self.raw, Row(planes=((1., 0., 0., -1000.),)), limits, (12, 24, 3),
            self.chains, work, None if replay is None else Row(terminals=replay),
            measurements=getattr(self, "measurements", ()), interior=interior)
        return reads, work.steps

    def _divider_sites(self):
        return tuple(DividerSideSite(role, t, 447 if role == 2 else 377, '00'*6, True)
                     for t in self.traces for role in (1, 2))

    def _transverse_end(self, high, replay=None, visits=10**8):
        work = NativeCompartmentBudget('scan', 'lane', available_value_visits=visits,
                                       persistent_input_bytes=0, maximum_temporary_bytes=10**8)
        limits = (np.array((59000,)*3+(-1000,)*3), np.array((61000,)*3+(1000,)*3),
                  np.full(3, 58000), np.full(3, 57000))
        chains = tuple((Row(cell=Box(t-4, 180, t+5, 192)),) for t in self.traces[0:4])
        order = Row(terminals=(Row(high=not high, face=object()),), plan=Row(maximum_gap_px=150.),
                    chains=chains[:2], reverse=chains[2:])
        read = measure_interior_end(self.source if replay is None else None, (512, 61), self.query, order,
            self.edges, self.raw, Row(planes=((1., 0., 0., -1000.),)), limits, (12, 24, 3), work, replay)
        return read, work.steps

    def test_transverse_stock_requires_a_real_continuous_cut_and_picture_on_the_inside(self):
        for high, key in ((False, Id('end:64')), (True, Id('end:447'))):
            edge = self.edges[key]
            self.raw[edge.transition_ids[0]].polarity *= -1
            read, steps = self._transverse_end(high)
            self.assertEqual((read.edge_id, read.stock_depth), (key, (66, 87)))
            self.assertEqual(self._transverse_end(high, read), (read, steps))
            self.assertIsNone(self._transverse_end(high, visits=0)[0])
            with self.assertRaises(ValueError):
                self._transverse_end(high, replace(read, stock_depth=(66, 88)))
            pixels = self.source[::-1] if high else self.source
            for region, value in (((slice(64, 88), 17), 19000), ((81, 30), 19000),
                                  ((slice(88, 125), slice(None)), 1000), ((slice(30, 42), 21), 19000)):
                before = pixels[region].copy()
                pixels[region] = value
                self.assertIsNone(self._transverse_end(high)[0].edge_id)
                pixels[region] = before
            peak = self.raw[edge.transition_ids[-1]]
            peak.physical_position_interval_px = Span.exact(peak.canonical_coordinate_px)
            self.assertIsNone(self._transverse_end(high)[0].edge_id)

    def test_transverse_end_cannot_override_a_moved_anchor_or_an_inclusive_model_limit(self):
        read, _ = self._transverse_end(True)
        key = Id('end:447')
        edge = self.edges[key]
        span = edge.full_position_interval_px = Span(439., 455.)
        line = Row(physical_position_offset_px=Span.exact(0.), observation_id=key, reference_trace_px=30.,
                   physical_line_region=edge.physical_line_region, sequence_connection_constraint=None)
        binding = Row(use=Use.PHASE_ANCHOR, observation_id=key, line_evidence=line, full_position_interval_px=span)
        fit = Row(role_bindings=(None, binding), model_full_role_intervals_px=(span, span))
        other = Row(**vars(fit))
        roles = Row(positions_by_transition={k: (v.trace_coordinate_px, v.physical_position_interval_px)
                    for k, v in self.raw.items()}, compartments=(Row(source_normal_extent_px=Span(300., 511.5)),))

        def check(limit=10**7):
            return interior_end_conflict(read, roles, (fit, other), self.edges, 6., limit, 512)

        conflict, cost = check()
        self.assertEqual(conflict.possible_photo_position, Span(300., 424.5))
        self.assertEqual(check(cost), (conflict, cost))
        self.assertIsNone(check(cost-1)[0])
        other.model_full_role_intervals_px = (span, Span(430.5, 455.))
        self.assertIsNone(check()[0])
        other.model_full_role_intervals_px = (span, span)
        line.physical_position_offset_px = Span.exact(-1.)
        self.assertIsNone(check()[0])
        line.physical_position_offset_px = Span.exact(0.)
        other.role_bindings = (None, None)
        self.assertIsNone(check()[0])
        other.role_bindings = (None, binding)
        binding.use = Use.LOCAL_REFINEMENT
        self.assertIsNone(check()[0])

    def test_transverse_veto_only_rejects_the_exact_new_local_binding_beyond_the_guard(self):
        for high, x, index in ((False, 64, 0), (True, 447, 9)):
            read, _ = self._transverse_end(high)
            key = Id(f'end:{x}')
            edge = self.edges[key]
            line = Row(physical_position_offset_px=Span.exact(0.), observation_id=key, reference_trace_px=30.,
                       physical_line_region=edge.physical_line_region, sequence_connection_constraint=None)
            binding = Row(use=Use.LOCAL_REFINEMENT, observation_id=key, line_evidence=line,
                          full_position_interval_px=edge.full_position_interval_px)
            roles = Row(positions_by_transition={k: (v.trace_coordinate_px, v.physical_position_interval_px)
                        for k, v in self.raw.items()}, compartments=(None,)*5)

            def veto(i=index, guard=6.):
                return read.local_limit.excludes_local(roles, i, edge, binding, guard)

            self.assertTrue(veto())
            self.assertFalse(veto(9-index))
            self.assertFalse(veto(guard=14.5))
            for obj, field, value in (
                    (binding, 'observation_id', Id('other')), (binding, 'use', Use.PHASE_ANCHOR),
                    (binding, 'full_position_interval_px', Span(0., 511.)),
                    (line, 'physical_position_offset_px', Span.exact(-1.)),
                    (line, 'sequence_connection_constraint', object()),
                    (edge, 'position_protection_interval_px', Span(0., 511.)),
                    (edge, 'transition_ids', edge.transition_ids[:-1])):
                old = getattr(obj, field)
                setattr(obj, field, value)
                self.assertFalse(veto())
                setattr(obj, field, old)
            peak = edge.transition_ids[0]
            roles.positions_by_transition.pop(peak)
            self.assertFalse(veto())
            roles.positions_by_transition[peak] = (8, Span.exact(x))
            self.assertFalse(veto())
            with self.assertRaises(ValueError):
                replace(read.local_limit, peaks=read.local_limit.peaks[::-1])

    def test_divider_rise_needs_both_sides_and_every_original_peak(self):
        key = Id('end:447')
        sites = self._divider_sites()
        edge = self.edges[key]

        def read(rows=sites):
            return _common_rise(self.traces, rows, self.edges, self.raw, Span(392., 410.))

        self.assertEqual(read(), key)
        self.assertIsNone(read(tuple(s for s in sites if s.role_index == 2 or s.trace > 19)))
        self.assertIsNone(read(sites[:-1]))
        self.assertIsNone(read(sites[:-1]+(replace(sites[-1], cut=421),)))
        self.assertIsNone(read(sites[:-1]+(replace(sites[-1], confirmed=False),)))
        peak = self.raw[edge.transition_ids[0]]
        peak.polarity = -1
        self.assertIsNone(read())
        peak.polarity = 1
        self.edges[Id('sibling')] = Row(**{**vars(edge), 'observation_id': Id('sibling'), 'polarity': -1})
        self.assertIsNone(read())
        del self.edges[Id('sibling')]
        edge.transition_ids = (edge.transition_ids[1],)+edge.transition_ids[1:]
        self.assertIsNone(read())

    def test_entry_refutation_keeps_full_anchor_and_shared_peer_in_every_variant(self):
        key = Id('end:447')
        edge = self.edges[key]
        span = edge.full_position_interval_px = Span(439., 455.)
        line = Row(physical_position_offset_px=Span.exact(0.), observation_id=key, reference_trace_px=30.,
                   physical_line_region=edge.physical_line_region, sequence_connection_constraint=None)
        binding = Row(use=Use.PHASE_ANCHOR, observation_id=key, line_evidence=line, full_position_interval_px=span)
        fit = Row(role_bindings=(None, binding, None), model_full_role_intervals_px=(span,)*3, adjacency_relations=())
        contact = ContactRelation(1, Id('contact'), key, key, Span(-10., -5.), -7., (key,))
        peer = Row(role_bindings=(None, binding, binding), model_full_role_intervals_px=(span, span, Span(422., 456.)),
                   adjacency_relations=(contact,))
        roles = Row(positions_by_transition={k: (v.trace_coordinate_px, v.physical_position_interval_px)
                    for k, v in self.raw.items()}, compartments=(Row(source_normal_extent_px=Span(-.5, 430.)),)*5)
        order = Row(size=Row(entry=InteriorDividerRead(self._divider_sites(), key)),
                    anchors=(Row(support=Span(392., 410.)),))

        def check(limit=10**7):
            return entry_conflict(order, roles, (fit, peer), self.edges, 2., limit)

        conflict, cost = check()
        self.assertEqual(conflict.native_position, Span(422., 456.))
        self.assertEqual(conflict.possible_photo_position, Span(-.5, 410.))
        self.assertEqual(check(cost-1), (None, 0))
        self.assertEqual(check(cost), (conflict, cost))
        peer.model_full_role_intervals_px = (span, span, Span(412., 456.))
        self.assertIsNone(check()[0])
        peer.model_full_role_intervals_px = (span,)*3
        binding.use = Use.LOCAL_REFINEMENT
        self.assertIsNone(check()[0])
        binding.use = Use.PHASE_ANCHOR
        line.physical_position_offset_px = Span.exact(1.)
        self.assertIsNone(check()[0])
        line.physical_position_offset_px = Span.exact(0.)
        peer.role_bindings = (None, binding, None)
        self.assertIsNone(check()[0])

    def test_reserved_interior_requires_four_independent_scene_reads_and_a_whole_stock_kernel(self):
        mask = np.zeros((80, 61), dtype=bool)
        mask[13:21] = mask[22:34] = True
        def face():
            return _face(False, Id('scan'), 512, 0, 30., (12, 24, 3), (mask,), whole_kernel=True)
        self.assertEqual(face().stock, Box(27, 22, 34, 34))
        mask[30, 29] = False
        self.assertIsNone(face())
        mask[22:34] = mask[48:60] = True
        self.assertIsNone(face())
        order = Row(chains=self.chains, plan=Row(maximum_gap_px=20.), size=Row(complete=True), reverse=[])
        for i, t in enumerate((15, 45)):
            order.reverse.append([Row(trace=t, cell=Box(t-3, y, t+4, y+8), separate_from_stock=True,
                scene_parent_id=Id(f'other:{i}:{y}'), original_rgb_hex=_rgb_bytes(self.source[y:y+8, t]))
                for y in (138, 366)])
        reads, steps = self.measure(interior=order)
        self.assertEqual([r.face.stock for r in reads], [Box(27, 64, 34, 88), Box(27, 424, 34, 448)])
        self.assertEqual(self.measure(reads, interior=order), (reads, steps))
        order.reverse[0][0].original_rgb_hex = 'ff'
        self.assertIsNone(self.measure(interior=order)[0][0].face)
        order.size.complete = False
        self.assertEqual(self.measure(interior=order)[0], ())

    def add_inner_faces(self):
        self.query = Row(trace_positions_px=self.traces, lane_id='lane', boundary_axis='x',
                         boundary_axis_scale_px_per_mm=Span.exact(48.), trace_axis_scale_px_per_mm=Span.exact(48.))
        q = Row(**vars(self.query), query_id='q', transition_ownership_intervals_px=(Span(0., 511.),)*5)
        parent = Row(coverage=Row(complete=True), query=q, state=EvidenceState.SUPPORTED,
                     transitions=tuple(self.raw.values()), broad_material_transitions=())
        self.measurements = (parent,)
        for high, key in enumerate(('end:64', 'end:447')):
            outer = self.edges[key]
            edge = Row(**vars(outer))
            edge.observation_id = Id(f'inner:{high}')
            edge.measurement_basis = Basis.BROAD_MATERIAL_TRACE
            edge.qualified_anchor_roles = (BoundaryRole.END if high else BoundaryRole.START,)
            edge.polarity = -outer.polarity
            x = 421. if high else 90.
            edge.canonical_position_px = x
            edge.fit_position_interval_px = Span(x-1., x+1.)
            edge.fit_direction_interval_degrees = Span.exact(0.)
            edge.effective_full_position_interval_px = Span(411., 437.) if high else Span(74., 100.)
            edge.physical_line_region = PhysicalLineRegion(30., ((x, 0.),))
            edge.trace_coordinates_px = tuple(t for t in self.traces if t != 19)
            edge.transition_ids = tuple(Id(f'b:{high}:{t}') for t in edge.trace_coordinates_px)
            self.edges[edge.observation_id] = edge
            for p, t in zip(edge.transition_ids, edge.trace_coordinates_px, strict=True):
                point = Row(transition_id=p, trace_coordinate_px=t, query_id='q', native_broad_luma=True,
                    physical_position_interval_px=Span(x-10., x+10.), canonical_coordinate_px=x,
                    spatial_region_index=spatial_support_region_index(self.traces, t),
                    polarity=edge.polarity, trace_ordinal=self.traces.index(t), window_scales_mm=(.25, .5),
                    background_side=MaterialBackgroundSide.RIGHT if high else MaterialBackgroundSide.LEFT)
                self.raw[p] = point
                parent.broad_material_transitions += (point,)
            y = 408 if high else 92
            r = self.chains[0][high]
            r.cell = Box(15, y, 24, y+12)
            # A real corner has two resolved gradients after subcell averaging.
            rows, columns = np.indices((12, 9))
            self.source[y:y+12, 15:24] = np.where((rows >= 6) ^ (columns >= 4), 37500, 9500)[..., None]
            r.original_rgb_hex = _rgb_bytes(self.source[y:y+12, r.trace])

    def test_inner_contact_requires_all_traces_and_original_colors_at_both_ends(self):
        self.add_inner_faces()
        reads, steps = self.measure()
        self.assertEqual([r.face.photo_contact.line.observation_id for r in reads], ['inner:0', 'inner:1'])
        self.assertEqual(self.measure(reads), (reads, steps))
        self.assertNotIn(19, reads[0].face.photo_contact.trace_coordinates_px)
        self.assertFalse(self.measure(visits=sum(s.value_visit_bound for s in steps)-1)[0][-1].face.photo_contact)
        self.measurements[0].coverage.complete = False
        self.assertTrue(all(not r.face.photo_contact for r in self.measure()[0]))
        self.measurements[0].coverage.complete = True
        self.raw['b:0:8'].trace_ordinal = 3
        self.assertIsNone(self.measure()[0][0].face.photo_contact)
        self.raw['b:0:8'].trace_ordinal = 0
        self.source[88:91, 16:23] = 1300
        self.assertIsNone(self.measure()[0][0].face.photo_contact)

    def test_bright_strip_without_two_dimensional_detail_cannot_confirm_a_photo(self):
        self.add_inner_faces()
        ray = self.chains[0][0]
        self.source[92:104, 15:24] = 9500
        self.source[98:104, 15:24] = 37500
        ray.original_rgb_hex = _rgb_bytes(self.source[92:104, ray.trace])
        self.assertIsNone(self.measure()[0][0].face.photo_contact)

    def test_correlated_fits_cannot_be_counted_twice_or_selected_by_order(self):
        self.add_inner_faces()
        edge = self.edges['inner:0']
        other = Row(**vars(edge))
        other.observation_id = Id('correlated')
        self.edges[other.observation_id] = other
        self.assertIsNone(self.measure()[0][0].face.photo_contact)
        other.physical_line_region = PhysicalLineRegion(30., ((99., 0.),))
        self.edges = dict(reversed(tuple(self.edges.items())))
        contact = self.measure()[0][0].face.photo_contact
        self.assertEqual(contact.correlated_edge_ids, ('correlated',))
        other.physical_line_region = PhysicalLineRegion(30., ((97., 0.),))
        self.assertIsNone(self.measure()[0][0].face.photo_contact)

    def test_contact_attaches_only_to_same_anchor_in_every_history_variant(self):
        self.add_inner_faces()
        faces = tuple(r.face for r in self.measure()[0])
        edge = self.edges['inner:0']
        binding = Row(use=Use.PHASE_ANCHOR, observation_id=edge.observation_id, evidence_group_id=edge.observation_id,
                      canonical_position_px=90., fit_position_interval_px=edge.fit_position_interval_px,
                      full_position_interval_px=edge.effective_full_position_interval_px,
                      binding_group_id=None, correlated_binding_group_ids=(), line_evidence=faces[0].photo_contact.line)
        nominal = Row(phase_anchor_role_indices=(0,), phase_anchor_observation_ids=(edge.observation_id,))
        fit = Row(template=Row(count=4, direction=1), role_bindings=(binding,)+(None,)*7,
                  calibrated_nominal_grid_fit_state=nominal)
        outer = Row(observation_id=Id('outer'), evidence_group_id=Id('group'), role=BoundaryRole.START,
                    boundary_edge_observation_id=edge.observation_id, exterior_edge_observation_id=faces[0].edge_id,
                    exterior_edge_has_intrinsic_authority=True, state=EvidenceState.SUPPORTED)
        roles = Row(direction=1, compartments=(None,)*4, stock_end_faces=faces)
        inputs = Row(source_domain=Row(native_ordinal_roles=roles), observations=(edge,), outer_material_boundaries=(outer,))
        fact = Row(role_index=0, state=EvidenceState.SUPPORTED, observation_id=edge.observation_id,
                   role=outer.role, evidence_group_id=outer.evidence_group_id, width_excluded_material_conflict_ids=(),
                   independent_support_region_count=3, trace_coordinates_px=edge.trace_coordinates_px,
                   supporting_outer_material_observation_ids=(outer.observation_id,),
                   bases=(DirectRoleAuthorityBasis.OUTER_MATERIAL_BOUNDARY,))
        phase = Row(best=fit, direct_role_binding_authority=Row(facts=(fact,)))
        self.assertEqual(grid_end_contacts(phase, inputs, (fit,))[0][:2], (0, edge.observation_id))
        fit.calibrated_nominal_grid_fit_state = None
        self.assertFalse(grid_end_contacts(phase, inputs, (fit,)))
        fit.calibrated_nominal_grid_fit_state = nominal
        nominal.phase_anchor_observation_ids = (faces[0].edge_id,)
        self.assertFalse(grid_end_contacts(phase, inputs, (fit,)))
        nominal.phase_anchor_observation_ids = (edge.observation_id,)
        for key, value in (('use', Use.LOCAL_REFINEMENT), ('canonical_position_px', 90.01),
                           ('line_evidence', replace(binding.line_evidence, physical_position_offset_px=Span.exact(.1))),
                           ('full_position_interval_px', Span(78., 100.))):
            previous = Row(**vars(binding))
            setattr(previous, key, value)
            variant = Row(template=fit.template, role_bindings=(previous,)+(None,)*7)
            self.assertFalse(grid_end_contacts(phase, inputs, (variant, fit)))
        outer.exterior_edge_observation_id = faces[1].edge_id
        self.assertFalse(grid_end_contacts(phase, inputs, (fit,)))

    def test_whole_barrier_replay_and_budget(self):
        readings, steps = self.measure()
        self.assertEqual([r.face.stock for r in readings], [Box(27, 64, 34, 88), Box(27, 424, 34, 448)])
        self.assertEqual(self.measure(readings), (readings, steps))
        visits = sum(s.value_visit_bound for s in steps)
        # The second original was already read and paid for. A missing
        # full-colour check must retain it without certifying the end.
        limited, paid = self.measure(visits=visits-1)
        self.assertEqual(limited, (readings[0], replace(readings[1], face=None)))
        self.assertLess(sum(s.value_visit_bound for s in paid), visits)
        self.assertEqual(self.measure(limited, visits=visits-1), (limited, paid))
        with self.assertRaises(ValueError):
            self.measure(readings[:1])
        with self.assertRaises(ValueError):
            replace(readings[0], high=True)

    def test_disconnected_second_wall_other_scene_or_foreign_peak_cannot_vote(self):
        original = self.source.copy()
        for area, level in (((slice(64, 88), 24), 19000), ((slice(94, 99), slice(None)), 1000),
                            ((slice(92, 116), slice(16, 23)), 1250), ((107, 19), 20000), ((23, 32), 12000)):
            self.source[:] = original
            self.source[area] = level
            reads, _ = self.measure()
            self.assertIsNone(reads[0].face)
            self.assertIsNotNone(reads[1].face)
            self.assertEqual(self.measure(reads)[0], reads)
        self.source[:] = original
        self.raw['p:64:30'].query_id = 'other'
        self.assertEqual([r.high for r in self.measure()[0]], [True])
        self.raw['p:64:30'].query_id = 'q'
        self.raw['p:64:30'].canonical_coordinate_px = 68.
        self.assertIsNone(self.measure()[0][0].face)

    def test_no_transfer_to_neighbor_or_shifted_or_wider_variant(self):
        reads, _ = self.measure()
        ends = tuple(r.face for r in reads)
        parts = (Row(source_normal_extent_px=Span(-.5, 511.5)),)*4
        for i, face in zip((0, 7), ends, strict=True):
            edge = self.edges[face.edge_id]
            line = Row(observation_id=face.edge_id, reference_trace_px=30., physical_line_region=edge.physical_line_region,
                    sequence_connection_constraint=None, physical_position_offset_px=Span.exact(0.),
                    fit_direction_interval_degrees=Span(-1., 1.))
            span = edge.effective_full_position_interval_px
            binding = Row(observation_id=face.edge_id, use=Use.PHASE_ANCHOR,
                          full_position_interval_px=span, line_evidence=line)
            fit = Row(model_full_role_intervals_px=(span,)*8)
            def conflict(role=i, variants=(fit,)):
                return exterior_conflict(ends, parts, role, edge, (binding,), 6, variants)
            self.assertEqual(conflict().observation_id, face.edge_id)
            self.assertIsNone(conflict(i ^ 1))
            fit.model_full_role_intervals_px = (Span(60., 450.),)*8
            self.assertIsNone(conflict())
            fit.model_full_role_intervals_px = (span,)*8
            binding.use = Use.LOCAL_REFINEMENT
            self.assertIsNone(conflict())
            self.assertIsNotNone(conflict(variants=()))
            line.physical_position_offset_px = Span(-1., 1.)
            self.assertIsNone(conflict(variants=()))
