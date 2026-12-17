"""Terminal height needs a connected physical prefix, independent spatial support and the full interval."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import EvidenceState, FiniteInterval
from x5crop.detection.photo_geometry.native_aperture_rim import NativeRimHeightRead
from x5crop.detection.photo_geometry.native_raster_rim_height import _RimPlan
from x5crop.detection.photo_geometry.native_terminal_rim_measurement import (
    TerminalRimHeightRead, TerminalRimSection, _attached_stock, _full_support, _measured_contact,
)
from x5crop.detection.photo_geometry.template_initial_projection import (
    first_grid_available, original_measurement_scope, signed_strip_grid_candidate,
)
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse


class TerminalHeightTest(unittest.TestCase):
    def setUp(self):
        self.plan = _RimPlan(900, 120, (16, 32, 3), True, (63500, 64000, 63300))
        self.refs = tuple((r, np.array([[1., 0., 0., -500.], [0., 1., 0., -500.],
                                       [0., 0., 1., -500.]])) for r in (0, 7, 15))
        self.strip = np.full((65, 48, 3), 16000, dtype=np.uint16)
        self.strip[:, :10] = 500

    def test_narrow_physical_rim_keeps_orientation_first_pixel_and_both_full_bodies(self):
        link = _attached_stock(self.strip, self.refs, slice(0, 6), 16, 3)
        self.assertTrue(link[:, :10].all())
        self.assertFalse(link[:, 10:].any())
        patch = self.strip[15:46].transpose(1, 0, 2)
        def read(plan):
            return _measured_contact(patch, link[30], plan, self.refs)

        self.assertEqual(read(self.plan).position_px, FiniteInterval(9., 10.))
        self.assertEqual(read(replace(self.plan, scanner_increasing=False)).position_px, FiniteInterval(889., 890.))
        patch[10:26] = 65535
        self.assertIsNone(read(self.plan))
        patch[10:26] = 16000
        patch[0] = 16000
        self.assertIsNone(read(self.plan))
        patch[:5] = 500
        patch[5:10] = 16000
        self.assertIsNone(read(self.plan))

    def test_same_color_across_a_break_is_not_a_physical_connection(self):
        self.strip[22, :10] = 16000
        self.assertIsNone(_attached_stock(self.strip, self.refs, slice(0, 6), 16, 3))
        self.strip[22, 0] = 500
        self.strip[2, 0] = 16000
        self.assertIsNone(_attached_stock(self.strip, self.refs, slice(0, 6), 16, 3))

    def test_denser_sampling_does_not_create_votes_or_bridge_large_holes(self):
        def supported(points):
            side = Record(contact=True)
            rays = tuple(Record(trace=x, top=side, bottom=side) for x in points)
            return _full_support(rays, (0, 100, 200, 300, 400, 500), self.plan.kernels)

        self.assertTrue(supported((0, 100, 200, 300, 400, 500)))
        self.assertFalse(supported((0, 1, 200, 300, 400, 500)))
        self.assertFalse(supported((0, 40, 241, 300, 400, 500)))
        self.assertFalse(supported((0, 65, 200, 300, 400, 460)))

    def test_missing_or_competing_sections_cannot_supply_a_height(self):
        span = FiniteInterval(1823., 1830.)
        interior = NativeRimHeightRead((), (), None)
        traces = (0, 100, 200, 300, 400, 500)
        side = Record(budget_limited=False)
        rays = tuple(Record(trace=t, top=side, bottom=side) for t in traces)
        section = TerminalRimSection(1, traces, 'ff', True, rays, span)
        for group in ((section,), (section, replace(section, ordinal=2))):
            with self.assertRaises(ValueError):
                TerminalRimHeightRead(interior, group, ('first', 'second'), span)
        with self.assertRaises(ValueError):
            replace(section, rays=rays[:-1])
        with self.assertRaises(ValueError):
            replace(section, connected=False)


class MeasurementScopeTest(unittest.TestCase):
    def test_new_grid_requires_an_unmeasured_frame_and_the_original_absolute_bindings(self):
        prior = Record(template_id='strip', state=EvidenceState.SUPPORTED)
        measured = Record(phase_authority_px=None, adjacency_relations=(),
                          input_context=Record(calibrated_nominal_grid_prior=prior))
        anchor = Record(use=SequenceBindingUse.PHASE_ANCHOR)
        local = Record(use=SequenceBindingUse.LOCAL_REFINEMENT)
        fit = Record(template=Record(template_id='strip'), adjacency_relations=(),
                     calibrated_nominal_grid_fit_state=None, frame_width_inference=None,
                     role_bindings=(anchor, None, None, None, anchor, anchor))
        self.assertTrue(first_grid_available(fit, measured))
        for key, value in (('adjacency_relations', ('contact',)), ('frame_width_inference', 'other'),
                           ('calibrated_nominal_grid_fit_state', 'prior solve'),
                           ('role_bindings', (anchor, None, local, None, None, None)),
                           ('role_bindings', (None, None, None, None)),
                           ('role_bindings', (anchor, None, anchor, None))):
            self.assertFalse(first_grid_available(Record(**{**vars(fit), key:value}), measured))
        prior.state = EvidenceState.UNAVAILABLE
        self.assertFalse(first_grid_available(fit, measured))
        prior.state = EvidenceState.SUPPORTED
        prior.template_id = 'foreign'
        self.assertFalse(first_grid_available(fit, measured))

    def test_early_grid_uses_only_its_own_two_faces_at_the_measured_ordinal(self):
        prior = Record(template_id='strip', state=EvidenceState.SUPPORTED)
        registered = Record(source_domain=Record(native_ordinal_roles='order'), phase_authority_px=None,
                            adjacency_relations=(), input_context=Record(calibrated_nominal_grid_prior=prior))
        divider = Record(signed_strip_order='confirmed', source_id='source', roles='order',
                         connected_optical=Record(paired_strip=Record(band_ids=('a', 'b'))))
        end, start = (Record(use=SequenceBindingUse.PHASE_ANCHOR, observation_id=k) for k in ('end', 'start'))
        fit = Record(template=Record(template_id='strip', count=3, direction=1), adjacency_relations=(),
                     calibrated_nominal_grid_fit_state=None, frame_width_inference=None,
                     role_bindings=(None, end, start, None, None, None))
        band = Record(observation_id='a', left_edge_observation_id='end', right_edge_observation_id='start',
                      native_gap_bound=Record(source_id='source'))
        self.assertTrue(signed_strip_grid_candidate(fit, registered, divider, (band,)))
        for key, value in (('observation_id', 'b'), ('native_gap_bound', None),
                           ('native_gap_bound', Record(source_id='another')), ('left_edge_observation_id', 'other'),
                           ('right_edge_observation_id', 'end')):
            other = Record(**{**vars(band), key: value})
            self.assertFalse(signed_strip_grid_candidate(fit, registered, divider, (other,)))
        divider.signed_strip_order = None
        self.assertFalse(signed_strip_grid_candidate(fit, registered, divider, (band,)))

    def test_first_grid_accepts_a_frame_only_between_the_registered_inward_faces(self):
        prior = Record(template_id='strip', state=EvidenceState.SUPPORTED)
        measured = Record(source_domain=Record(native_ordinal_roles='order'), phase_authority_px=None,
            adjacency_relations=(), input_context=Record(calibrated_nominal_grid_prior=prior))
        strip = Record(band_ids=('left', 'right'))
        divider = Record(signed_strip_order='confirmed', source_id='scan', roles='order',
                         connected_optical=Record(paired_strip=strip))
        first, last = (Record(use=SequenceBindingUse.PHASE_ANCHOR, observation_id=k) for k in ('start', 'end'))
        fit = Record(template=Record(template_id='strip', count=3, direction=1), adjacency_relations=(),
                     calibrated_nominal_grid_fit_state=None, frame_width_inference=None,
                     role_bindings=(None, None, first, last, None, None))
        a = Record(observation_id='left', left_edge_observation_id='previous', right_edge_observation_id='start',
                   native_gap_bound=Record(source_id='scan'))
        b = Record(observation_id='right', left_edge_observation_id='end', right_edge_observation_id='next',
                   native_gap_bound=None)
        self.assertTrue(signed_strip_grid_candidate(fit, measured, divider, (b,a)))
        self.assertFalse(signed_strip_grid_candidate(fit, measured, divider, (a,)))
        self.assertFalse(signed_strip_grid_candidate(fit, measured, divider, (a,b,b)))
        a.native_gap_bound, b.native_gap_bound = None, a.native_gap_bound
        self.assertTrue(signed_strip_grid_candidate(fit, measured, divider, (a,b)))
        b.native_gap_bound.source_id = 'foreign'
        self.assertFalse(signed_strip_grid_candidate(fit, measured, divider, (a,b)))
        b.native_gap_bound.source_id = 'scan'
        strip.band_ids = ('right', 'left')
        self.assertFalse(signed_strip_grid_candidate(fit, measured, divider, (a,b)))

    def test_empty_constrained_scope_keeps_only_one_matching_measurement_source(self):
        data = Record(sequence_measurement_query_ids=('source',), contact_observation_ids=(),
                      overlap_observation_ids=(), separator_phase_support_ids=(), separator_center_source_ids=())
        current = Record(scope_id='current', members=(), projection_evaluated=False, bound_exceeded=False,
            phase_anchor_authority_ceiling=((1, 'edge'),), adjacency_relations=('measured',),
            source_domain=Record(native_ordinal_roles=('original',)), phase_authority_px=None,
            template=Record(count=5), holder_span_px=(0, 600), input_context=data)
        old = Record(**{**vars(current), 'scope_id':'old', 'projection_evaluated':True, 'members':('one',),
                        'phase_anchor_authority_ceiling':None, 'adjacency_relations':()})
        observed, cost = original_measurement_scope((current, old), current.scope_id)
        self.assertIs(observed, old)
        self.assertGreater(cost, 0)
        other = Record(**{**vars(old), 'scope_id':'other'})
        self.assertIsNone(original_measurement_scope((current, old, other), current.scope_id)[0])
        for key, value in (('input_context', None), ('holder_span_px', (0, 601)), ('bound_exceeded', True),
                           ('source_domain', None), ('phase_anchor_authority_ceiling', ((2, 'outside'),)),
                           ('adjacency_relations', ('new',)), ('projection_evaluated', False)):
            changed = Record(**{**vars(old), key:value})
            self.assertIsNone(original_measurement_scope((current, changed), current.scope_id)[0])
        current.members = ('live',)
        self.assertEqual(original_measurement_scope((current, old), current.scope_id), (None, 0))
