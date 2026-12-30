"""The continuation of a scan is not a reference for the requested photos."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, EvidenceState, FiniteInterval as Span
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_profile_tail import (
    TailScanProtection, TailWallRead, _terminal_core, _broad_attachment, tail_cuts,
)
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossFailureKind, CrossFitStatus, CrossHeightInferenceBasis,
)
from x5crop.detection.photo_geometry.template_family_membership import MembershipState
from x5crop.detection.photo_geometry.template_frame_width import _partition_layout
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse, SourceFrameWidthAuthorityBasis
from x5crop.detection.photo_geometry.template_strip_output import TailWidth, strip_history_bounds, strip_supports


class TailContactTest(unittest.TestCase):
    def test_unique_unmerged_terminal_at_physical_pitch(self):
        values = np.full(800, 50000, dtype=np.int64)
        cores = ((100, 116), (240, 256), (380, 396))
        template = Row(frame_width_px=Span(100., 130.), pitch_px=Span(130., 155.))
        for a, b in cores:
            values[a//2:b//2] = 10000

        def locate():
            return _terminal_core(values, cores, template, 6, 2)

        self.assertIsNone(locate())
        values[258:270] = 6000
        self.assertEqual(locate(), (520, 536))
        values[258:270] = 8000  # Only two levels see it.
        self.assertIsNone(locate())
        values[258:270] = 6000
        values[270:272] = 9000
        values[272:280] = 6000
        self.assertIsNone(locate())  # The broadest level combines two cores.
        values[270:280] = 50000
        template.pitch_px = Span(145., 195.)
        self.assertIsNone(locate())
        values[279:291] = 6000
        template.pitch_px = Span(130., 195.)
        self.assertIsNone(locate())  # Two possible terminals, no ranking.

    def test_rail_patch_is_never_counted_as_original_stock(self):
        material = np.ones((12, 50), dtype=bool)
        wall = Row(first=0, material=material, original_stock_columns=(10, 40),
                   sides=(Row(outer_depths=(6, 9)),)*2)
        pixels = np.full((12, 50, 3), 5000, dtype=np.uint16)
        starts = np.full(12, 8, dtype=np.int32)
        for high in (0, 1):
            def connected():
                return _broad_attachment(wall, pixels, starts, high, (60000,)*3, (6, 12, 2))

            raw = pixels[:, ::-1] if high else pixels
            mask = material[:, ::-1] if high else material
            self.assertTrue(connected())
            raw[2, 9, 1] = 60000
            self.assertFalse(connected())
            raw[2, 9, 1] = 5000
            mask[2, 10:14] = False  # Connection comes too late, even with a filled prefix.
            self.assertFalse(connected())
            mask.fill(True)
            mask[5, 16:22] = False
            self.assertFalse(connected())
            mask.fill(True)
            mask[3:9, 16:22] = np.indices((6, 6)).sum(axis=0) % 2
            self.assertFalse(connected())  # Every row and column, but only half of this window.
            mask.fill(True)
            mask[:, 15] = False
            self.assertFalse(connected())
            mask.fill(True)

    def test_both_parents_must_exclude_every_remote_cell_even_with_tilt(self):
        template = Row(count=4, frame_width_px=Span(80., 100.))
        parts = tuple(Row(witness_indices=(i,)) for i in range(4))
        parts[-1].witness_indices = (3, 4, 5)
        partition = Row(compartments=parts, unassigned=())
        chains = tuple((None, None, None, Row(scene_parent_id=i, ordinal=4,
            cell=Box(10, 300+i*10, 20, 310+i*10), separate_from_stock=True)) for i in range(4))
        cells = [(Box(10, 310, 20, 320), 1)]*4 + [(Box(10, t, 20, t+10), 2) for t in (450, 480)]

        def cuts():
            return tail_cuts(template, partition, cells, chains[:2], chains[2:], (360, 376), 6)

        self.assertEqual(cuts(), (4, 5))
        for box in (Box(10, 359, 20, 365), Box(10, 370, 20, 380), Box(10, 420, 20, 430),
                    Box(450, 450, 460, 460)):
            cells[4] = (box, 2)
            self.assertIsNone(cuts())
        cells[4] = cells[5]
        partition.unassigned = (0,)
        self.assertIsNone(cuts())
        partition.unassigned = ()
        parts[1].witness_indices = ()
        self.assertIsNone(cuts())
        parts[1].witness_indices = (1,)
        parts[3].witness_indices = (4, 5)
        self.assertIsNone(cuts())
        parts[3].witness_indices = (3, 4, 5)
        chains[3][-1].separate_from_stock = False
        self.assertIsNone(cuts())
        chains[3][-1].separate_from_stock = True
        chains[1][-1].scene_parent_id = 0
        self.assertIsNone(cuts())


class TailOutputTest(unittest.TestCase):
    def setUp(self):
        measured = Row(source_id="source", lane_id="lane", pairs=("a", "b"), separator_material_ids=("s",))
        walls = tuple(Span(t-8.5, t+7.5) for t in (140, 280, 420))
        intervals = tuple((Span(a, b), Span(10., 130.)) for a, b in
                          ((11.5, 147.5), (131.5, 287.5), (271.5, 427.5), (411.5, 567.5)))
        self.scan = TailScanProtection("source", "lane", BoundaryAxis.X, (800, 150), intervals, walls,
            Span(551.5, 567.5), measured, ("top", "bottom"), Span(100., 110.), 6, (18, 19))
        self.template = Row(count=4, direction=1)

    def test_record_keeps_original_terminal_and_disjoint_measurements(self):
        data = TailWallRead((552, 568), "0"*(12*16*150), self.scan)
        for fields in (dict(core=(553, 569)), dict(original_rgb_hex=data.original_rgb_hex[:-12])):
            with self.assertRaises(ValueError):
                replace(data, **fields)
        for fields in (dict(height_ids=("s", "bottom")), dict(cut_indices=(19, 18)),
                       dict(terminal=Span(551.5, 566.5)), dict(walls=self.scan.walls[1:])):
            with self.assertRaises(ValueError):
                replace(self.scan, **fields)
        divider = Row(source_id="source", lane_id="lane", width_axis=BoundaryAxis.X, source_shape=(800, 150),
                      direction=1, width_evidence=self.scan.measured,
                      connected_optical=Row(profile_stock=Row(scan=Row(tail=data))))
        self.assertEqual(TailWidth.from_divider(divider), TailWidth(self.scan))
        divider.lane_id = "another"
        self.assertIsNone(TailWidth.from_divider(divider))

    def test_only_unbound_pre_grid_extents_can_be_intersected(self):
        fit = Row(template=self.template, role_bindings=(None,)*8, adjacency_relations=(),
                  phase_lattice_fit=Row(direction=1), calibrated_nominal_grid_fit_state=None,
                  model_full_role_intervals_px=tuple(x for x, _ in self.scan.intervals for _ in range(2)),
                  model_role_positions_px=(20., 140., 150., 270., 290., 410., 430., 555.))
        fit.model_full_role_intervals_px = (*fit.model_full_role_intervals_px[:-1], Span(500., 620.))
        self.assertEqual(strip_history_bounds(self.scan, (fit,), ())[-1].maximum, 570.5)
        fit.calibrated_nominal_grid_fit_state = Row()
        self.assertEqual(strip_history_bounds(self.scan, (fit,), ())[-1].maximum, 623.)
        fit.calibrated_nominal_grid_fit_state = None
        fit.adjacency_relations = (1,)
        self.assertFalse(strip_history_bounds(self.scan, (fit,), ()))
        fit.adjacency_relations = ()
        fit.model_role_positions_px = (*fit.model_role_positions_px[:-1], 590.)
        self.assertFalse(strip_history_bounds(self.scan, (fit,), ()))

    def test_inner_end_anchor_removes_only_impossible_grid_padding_on_the_wider_side(self):
        def anchor(k, p):
            line = Row(physical_position_offset_px=Span.exact(0.), reference_trace_px=70.,
                       fit_direction_interval_degrees=Span.exact(0.), sequence_connection_constraint=None,
                       physical_line_region=PhysicalLineRegion(70., ((p, 0.),)), observation_id=k)
            return Row(observation_id=k, use=SequenceBindingUse.PHASE_ANCHOR, canonical_position_px=p,
                       line_evidence=line, full_position_interval_px=Span(p-1., p+1.))

        self.template.roles = tuple(Row(slot_index=i//2) for i in range(8))
        grid = Row(retained_direct_constraint_rank=2, optical_compartment_limits=(), terminal_limit=None,
                   phase_anchor_role_indices=(0, 3), phase_anchor_observation_ids=("a", "b"))
        positions = (20., 135., 160., 275., 300., 415., 440., 555.)
        model = tuple(Span(p-2., p+2.) for p in positions[:-2]) + (Span(392., 445.), Span(480., 602.))
        fit = Row(template=self.template, phase_lattice_fit=Row(direction=1), adjacency_relations=(),
                  calibrated_nominal_grid_fit_state=grid, pitch_fit=Row(pitch_interval_px=Span(139., 141.)),
                  role_bindings=(anchor("a", 20.), None, None, anchor("b", 275.))+(None,)*4,
                  model_role_positions_px=positions, model_full_role_intervals_px=model)
        # The common advance constrains both missing sides. Only the excess
        # beyond the midpoint of the two real stock walls can be removed.
        self.assertEqual(strip_history_bounds(self.scan, (fit,), ())[-1], Span(389., 590.))
        prior = Row(**vars(fit))
        prior.adjacency_relations = (Row(),)
        prior.model_full_role_intervals_px = (*model[:-1], Span(510., 598.))
        self.assertEqual(strip_history_bounds(self.scan, (prior, fit), ())[-1], Span(389., 601.))
        grid.phase_anchor_observation_ids = ("a", "other")
        self.assertEqual(strip_history_bounds(self.scan, (fit,), ())[-1], Span(389., 605.))
        grid.phase_anchor_observation_ids = ("a", "b")
        fit.model_role_positions_px = (*positions[:-1], 585.)
        self.assertFalse(strip_history_bounds(self.scan, (fit,), ()))

    def test_grid_membership_and_both_opposed_apertures_are_required(self):
        for i in range(1, 8):
            anchors = tuple("a" if j == 0 else "b" if j == i else None for j in range(8))
            self.assertEqual(_partition_layout((2, 3), anchors, False, profile=True), i in (3, 5))
        grid = Row(retained_direct_constraint_rank=2, optical_compartment_limits=(), terminal_limit=None,
                   phase_anchor_role_indices=(0, 3), phase_anchor_observation_ids=("a", "b"))
        bindings = tuple(Row(canonical_position_px=p, use=SequenceBindingUse.PHASE_ANCHOR, observation_id=k)
                         for p, k in ((20., "a"), (275., "b")))
        fit = Row(template=self.template, phase_lattice_fit=Row(direction=1), adjacency_relations=(),
                  calibrated_nominal_grid_fit_state=grid, role_bindings=(bindings[0], None, None, bindings[1])+(None,)*4)
        supported, complete = EvidenceState.SUPPORTED, MembershipState.COMPLETE
        direct = Row(state=supported, aperture_domain_required_role_indices=(), supported_role_indices=(0, 3))
        phase = Row(best=fit, direct_role_binding_authority=direct)
        width = Row(state=supported, basis=SourceFrameWidthAuthorityBasis.MEASURED_PROFILE_PAIR,
                    partition_width=self.scan.measured, supporting_frame_ordinals=(2, 3),
                    matches_placement=lambda f: f is fit, observation_ids=("w",))
        geometry = Row(height_state=Row(extent_projection_px=lambda: Span(90., 110.)))
        ratio = Row(state=supported, blocks_cross_resolution=False, width_authority_basis=width.basis,
                    width_observation_ids=width.observation_ids, effective_height_px=Span(90., 110.))
        choices = tuple(Row(single_side_inferred=True, direct_bindings=(Row(role=r),),
                            boundary_use=OutputBoundaryUse.APERTURE_PAIR,
                            height_inference_basis=CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO,
                            conditional_family_ids=(), measurement_scope_id=None, bound_observation_ids=("edge-"+r.value,),
                            longitudinal_projection_authority=Row(state=supported))
                        for r in (BoundaryRole.TOP, BoundaryRole.BOTTOM))
        cross = Row(status=CrossFitStatus.UNRESOLVED, failure_kind=CrossFailureKind.PHYSICAL_GROUP_UNAVAILABLE,
                    best=choices[0], runner_up=choices[1], enclosing_output_members=(), guarded_vetoes=(),
                    aperture_aspect_ratio_authority=ratio)
        context = Row(competition=cross, source_scan_geometry=geometry, initial_source_scan_geometry=geometry,
                      membership_projection_complete=True, membership_state=complete,
                      membership_scope_states=(complete,), terminal_protection=None, cross_input=Row(template=self.template))
        self.assertTrue(strip_supports(self.scan, phase, context, width))
        for obj, field, change in (
            (context, "membership_projection_complete", False),
            (cross, "runner_up", choices[0]),
            (cross, "guarded_vetoes", ("veto",)),
            (grid, "phase_anchor_observation_ids", ("b", "a")),
            (ratio, "width_observation_ids", ("other",)),
            (width, "state", EvidenceState.UNAVAILABLE),
            (choices[0], "bound_observation_ids", ("top",)),
            (choices[1].longitudinal_projection_authority, "state", EvidenceState.UNAVAILABLE),
            (bindings[1], "canonical_position_px", 350.),
        ):
            with self.subTest(field=field):
                original = getattr(obj, field)
                setattr(obj, field, change)
                self.assertFalse(strip_supports(self.scan, phase, context, width))
                setattr(obj, field, original)
