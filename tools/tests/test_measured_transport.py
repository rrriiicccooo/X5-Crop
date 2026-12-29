"""A measured frame may discharge only its own reserve in an already safe strip."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest
from unittest import mock

from tools.tests.test_direct_composition import photo, rectangle
from x5crop.domain import EvidenceState, FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.direct_composition import (
    WindowGuard, compose_source, _contain_contour_centers,
)
from x5crop.detection.photo_geometry.inferred_contact import (
    InferredContact, _contacts, aperture_contacts, contacts_from_measurements, stock_corridor,
)
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.measured_transport import (
    MeasuredTransportPair, _anchored_reserve, _bracketed_edges, _guarded_window, _separated_margin,
    ApertureMargin, _balanced_window, _paired_reserve, _scanner_window, measured_transport_windows,
    paired_width_windows, reserve_inferred_contacts,
)
from x5crop.detection.photo_geometry.measurement_model import BroadMaterialTraceObservation, MaterialBackgroundSide
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, PositionSource
from x5crop.detection.photo_geometry.native_terminal_stock_protection import TerminalStockProtection
from x5crop.detection.photo_geometry.output_model import SequenceProjectionConstraintBasis, fixed_output_rectangle
from x5crop.detection.photo_geometry.template_model import (
    SeparatorRelation, SeparatorRelationKind, SequenceBindingUse, SequenceRoleBinding, SequenceRoleLineEvidence,
    SourceFrameWidthAuthorityBasis,
)


def anchor(x):
    key = ObservationId(f"anchor-{x}")
    line = SequenceRoleLineEvidence(key, 75., Span.exact(x), Span.exact(0.), PhysicalLineRegion(75., ((x, 0.),)))
    return SequenceRoleBinding(SequenceBindingUse.PHASE_ANCHOR, key, key, x, Span.exact(x), Span(x-1, x+1), line)


def frame_for(row, bindings):
    def edge(role, b):
        return NS(role=role, position_source=PositionSource.OBSERVED_TRANSITION,
                  position_observation_ids=(b.observation_id,), canonical_position_px=b.canonical_position_px,
                  full_position_interval_px=b.full_position_interval_px, line_evidence=b.line_evidence)
    fit = NS(role_bindings=bindings, template=NS(frame_width_px=Span(97., 103.)), frame_width_inference=None)
    frame = NS(lane_ordinal=1, start=edge(BoundaryRole.START, bindings[0]), end=edge(BoundaryRole.END, bindings[1]))
    placement = NS(placement_id=row.envelope.placement_id, frames=(frame,), sequence_fit=fit)
    output = NS(members=(row,), compartment_window=None, geometry_id=row.geometry_id, width_axis=row.width_axis,
                sequence_direction=row.sequence_direction, source_extent=row.source_extent,
                mandatory_source_footprint=row.mandatory_source_footprint, boundary_use=row.boundary_use)
    return NS(output_footprints=(output,), placements=(placement,), frame_member_indices=(),
              sequence_fit=fit, budget_supported=True)


class PairedWidthTests(unittest.TestCase):
    def test_raw_peak_only_locks_its_own_inferred_side_and_never_relocates(self):
        owner, _, plan = self.strip()
        original = plan.windows[0]
        owner.frame_member_indices = ()
        owner.placements = (owner,)
        left = min(x for x, _ in original.required_source_footprint)
        def read(x, sign, trace=300.):
            return NS(trace_coordinate_px=trace, polarity=sign, physical_position_interval_px=Span(x-1., x+1.))
        raw = (read(left+10, 1), read(left, -1), read(left-2, 1), read(left, 1, 0.), read(left+1050., -1))
        contacts = contacts_from_measurements((NS(broad_material_transitions=raw),))
        self.assertIs(reserve_inferred_contacts(owner, 0, original, contacts), original)
        owner.frames[0].start.position_source = PositionSource.INFERRED_SEQUENCE
        w = reserve_inferred_contacts(owner, 0, original, contacts)
        self.assertEqual(w.guard.length.maximum, 1100.)
        self.assertLess(w.guard.length.minimum, left+9.)
        self.assertGreater(w.guard.length.minimum, left)
        self.assertEqual(replace(w, guard=original.guard), original)
        # The same physical side in reverse film order.
        owner.frames[0].start, owner.frames[0].end = owner.frames[0].end, owner.frames[0].start
        reverse = replace(original, sequence_direction=-1)
        self.assertEqual(reserve_inferred_contacts(owner, 0, reverse, contacts).guard, w.guard)

    def test_middle_uses_two_different_signed_gaps_and_opposite_independent_widths(self):
        for direction in (-1, 1):
            owner, rows, plan = self.strip(direction=direction)
            fit = owner.sequence_fit
            edges = list(fit.role_bindings)
            joins = []
            for index in (1, 2):
                j = 2*index
                band = ObservationId(f"band-{index}")
                for pos in (j-1, j):
                    edges[pos] = replace(edges[pos], evidence_group_id=band)
                joins.append(SeparatorRelation(index, SeparatorRelationKind.NORMAL, Span.exact(0.), 0.,
                    band, edges[j-1].observation_id, edges[j].observation_id, Span(198., 202.), 200.))
            fit.role_bindings = tuple(edges)
            fit.adjacency_relations = tuple(joins)
            w = paired_width_windows(owner, rows, plan).windows[1]
            proof = w.measured_transport
            self.assertTrue(proof.covers(w, 0.))
            self.assertEqual(len(proof.anchor_ids), 6)
            self.assertFalse(replace(proof, flanking_separator_ids=()).covers(w, 0.))
            self.assertFalse(replace(proof, peer_ordinal=3).covers(w, 0.))
            self.assertFalse(replace(proof, anchor_ids=proof.anchor_ids[:4]).covers(w, 0.))
            fit.adjacency_relations = (joins[0], replace(joins[1], separator_band_observation_id=ObservationId("other")))
            self.assertIs(paired_width_windows(owner, rows, plan).windows[1], plan.windows[1])
            fit.adjacency_relations = tuple(joins)
            edges[5] = replace(edges[5], evidence_group_id=edges[2].evidence_group_id)
            fit.role_bindings = tuple(edges)
            self.assertIs(paired_width_windows(owner, rows, plan).windows[1], plan.windows[1])

    def strip(self, *, direction=1, changed_anchor=None):
        from tools.tests.test_aperture_height_margin import example
        from x5crop.detection.photo_geometry.template_placement import FormatPlacement

        originals = [example(i)[0] for i in (1, 2, 3)]
        rows = tuple(replace(r, sequence_direction=direction,
                     envelope=replace(r.envelope, lane_ordinal=i))
                     for i, r in enumerate(originals[::direction], 1))
        fit = NS(template=NS(direction=direction, frame_width_px=Span(990., 1010.)),
                 pitch_fit=NS(frame_width_px=Span(995., 1005.)), frame_width_inference=None,
                 adjacency_relations=tuple(SeparatorRelation(i, SeparatorRelationKind.NOMINAL,
                                           Span.exact(0.), 0.) for i in (1, 2)))
        placement = mock.Mock(spec=FormatPlacement)
        placement.output_slot_count = len(rows)
        placement.sequence_fit = fit
        placement.placement_id = rows[0].envelope.placement_id
        placement.lane_id = rows[0].lane_id
        placement.native_support_protections = placement.native_support_connections = ()
        placement.photo_frame_measurement_scope = None
        placement.source_scan_geometry = NS(scale_authority=NS(width_axis_px_per_mm=NS(maximum=20.)))
        anchors, frames = [], []
        for i, row in enumerate(rows):
            x = min(p[0] for p in row.mandatory_source_footprint)
            pair = (anchor(x), anchor(x+1000.))[::direction]
            if i == 2 and changed_anchor:
                pair = (changed_anchor(pair[0], anchors[0]), pair[1])
            anchors.extend(pair)
            frame = frame_for(row, pair).placements[0].frames[0]
            frame.lane_ordinal = i+1
            frames.append(frame)
        placement.frames = tuple(frames)
        fit.role_bindings = tuple(anchors)
        return placement, rows, compose_source(rows)

    def test_paired_width_keeps_an_unchanged_orthogonal_guard(self):
        owner, rows, plan = self.strip()
        first = plan.windows[0]
        ys = [p[1] for p in first.required_source_footprint]
        keep = WindowGuard(cross=Span(min(ys), max(ys)))
        guarded = replace(plan, windows=(replace(first, guard=keep), *plan.windows[1:]))
        w = paired_width_windows(owner, rows, guarded).windows[0]
        self.assertEqual(w.guard, keep)
        self.assertTrue(w.measured_transport.covers(w, 0.))
        for other in (WindowGuard(), WindowGuard(cross=Span(min(ys)-1, max(ys))),
                      WindowGuard(length=Span.exact(w.required_source_footprint[0][0]))):
            self.assertFalse(w.measured_transport.covers(replace(w, guard=other), 0.))

    def test_disjoint_width_replays_the_original_direct_pair_before_symmetric_trim(self):
        for direction in (1, -1):
            owner, rows, plan = self.strip(direction=direction)
            row, w = rows[0], plan.windows[0]
            edges = owner.sequence_fit.role_bindings[:2]
            shifted = tuple((x-4., y) for x, y in w.required_source_footprint)
            prior = MeasuredTransportPair(*(b.observation_id for b in edges),
                *(b.full_position_interval_px for b in edges), (row.geometry_id,), 0.,
                Span(min(x for x, _ in shifted), max(x for x, _ in shifted)),
                *(Span.exact(b.canonical_position_px) for b in edges))
            original = replace(w, required_source_footprint=shifted, requested_source_footprint=shifted)
            centered = _balanced_window(row, original, (row,), prior, None)
            self.assertLess(centered.joint_spans_px[0], w.joint_spans_px[0])
            stage = replace(plan, windows=(centered, *plan.windows[1:]))
            result = paired_width_windows(owner, rows, stage).windows[0]
            proof = result.measured_transport
            self.assertIs(proof.prior_transport, prior)
            self.assertEqual(proof.original_span_px, prior.original_span_px)
            self.assertTrue(prior.direct_covers(result))
            self.assertLess(result.joint_spans_px[0], centered.joint_spans_px[0])
            target = result.fixed_size.raster_target(3800)
            self.assertEqual(result.expected_dimensions(0., target), result.joint_spans_px)
            self.assertEqual(proof.balanced_span(result, None).center, prior.balanced_span(result, None).center)
            self.assertFalse(replace(proof, prior_transport=None).covers(result, 0.))
            for invalid in (replace(prior, cycle_px=1100.), replace(prior, member_ids=()),
                            replace(prior, start_id=proof.anchor_ids[2]),
                            replace(prior, start_px=Span(prior.start_px.minimum-1, prior.start_px.maximum)),
                            replace(prior, guarded_contacts=((prior.start_id,), (prior.end_id,)))):
                self.assertFalse(replace(proof, prior_transport=invalid).covers(result, 0.))
                blocked = replace(centered, measured_transport=invalid)
                check = replace(stage, windows=(blocked, *stage.windows[1:]))
                self.assertIs(paired_width_windows(owner, rows, check).windows[0], blocked)

    def test_both_orders_keep_maximum_width_from_either_end_and_skip_adjacent_peer(self):
        for direction in (1, -1):
            owner, rows, plan = self.strip(direction=direction)
            trial = paired_width_windows(owner, rows, plan)
            self.assertIs(trial.windows[1], plan.windows[1])
            for i in (0, 2):
                w, prev = trial.windows[i], plan.windows[i]
                proof = w.measured_transport
                self.assertTrue(proof.covers(w, 0.))
                self.assertEqual(proof.peer_ordinal, 3-i)
                self.assertEqual(w.mandatory_source_footprint, prev.mandatory_source_footprint)
                self.assertEqual(w.expected_dimensions(0., rows[0].fixed_size.raster_target(3800)), w.joint_spans_px)
                self.assertLess(w.joint_spans_px[0], prev.joint_spans_px[0])
                self.assertEqual(w.joint_spans_px[1], prev.joint_spans_px[1])
                left, right = (proof.start_px, proof.end_px)[::direction]
                a, b = min(x for x, _ in w.required_source_footprint), max(x for x, _ in w.required_source_footprint)
                self.assertAlmostEqual((a+b)/2, proof.original_span_px.center)
                self.assertLessEqual(a, right.minimum-1010.-proof.guard_px)
                self.assertGreaterEqual(b, left.maximum+1010.+proof.guard_px)
                self.assertFalse(replace(proof, peer_ordinal=2).covers(w, 0.))
                self.assertFalse(replace(proof, anchor_ids=proof.anchor_ids[:2]*2).covers(w, 0.))
                self.assertFalse(replace(proof, maximum_width_px=1050.).covers(w, 0.))
                self.assertFalse(proof.covers(replace(w, guard=WindowGuard(cross=Span(100., 600.))), 0.))
            self.assertIs(paired_width_windows(owner, rows, trial), trial)

    def test_paired_width_projects_over_original_height_after_cross_reduction(self):
        from tools.tests.test_aperture_height_margin import example
        from x5crop.detection.photo_geometry import measured_transport as transport
        from x5crop.detection.photo_geometry.aperture_height_margin import _confirmed_windows, _slot

        owner, rows, plan = self.strip()
        pairs = [_slot(row, w, (example(i)[1],), 500.) for i, (row, w) in enumerate(zip(rows, plan.windows), 1)]
        shorter = _confirmed_windows(rows, plan, pairs)
        with mock.patch.object(transport, "_extent", wraps=transport._extent) as projection:
            both = paired_width_windows(owner, rows, shorter)
        self.assertTrue(both.supported)
        self.assertEqual(projection.call_count, 4)
        for i in (0, 2):
            w = both.windows[i]
            self.assertIs(w.aperture_height, shorter.windows[i].aperture_height)
            self.assertLess(w.joint_spans_px[0], plan.windows[i].joint_spans_px[0])
            self.assertLess(w.joint_spans_px[1], plan.windows[i].joint_spans_px[1])
            for call in projection.call_args_list[i:i+2]:
                self.assertEqual(call.args[1], w.aperture_height.original_normal_px)
            self.assertEqual(w.expected_dimensions(0., w.fixed_size.raster_target(3800)), w.joint_spans_px)
            with self.assertRaises(ValueError):
                replace(w, measured_transport=replace(w.measured_transport, peer_ordinal=2)).expected_dimensions(
                    0., w.fixed_size.raster_target(3800))

    def test_shared_observation_incomplete_adjacency_or_inconsistent_width_cannot_confirm(self):
        for rewrite in (
            lambda b, a: replace(b, evidence_group_id=a.evidence_group_id),
            lambda b, _: replace(b, use=SequenceBindingUse.LOCAL_REFINEMENT),
            lambda b, _: anchor(b.canonical_position_px+8.),
        ):
            owner, rows, plan = self.strip(changed_anchor=rewrite)
            self.assertIs(paired_width_windows(owner, rows, plan), plan)
        owner, rows, plan = self.strip()
        owner.sequence_fit.adjacency_relations = owner.sequence_fit.adjacency_relations[:1]
        self.assertIs(paired_width_windows(owner, rows, plan), plan)


class MeasuredTransportTest(unittest.TestCase):
    def setUp(self):
        self.row = photo(1, 20., 100., 50.)
        self.plan = compose_source((self.row,), cycle=109.)
        self.pair = (anchor(20.), anchor(120.))

    def test_measured_aperture_retains_both_ends_and_needs_an_independent_width(self):
        original, = self.plan.windows
        points = [x for x, _ in original.required_source_footprint]
        prior = Span(min(points), max(points))
        target = original.fixed_size.raster_target(400)[0]
        proof = ApertureMargin(3, ('p', 'q'), (('a', 'b'), ('c', 'd')),
                               Span(prior.minimum+2, prior.maximum-3), Span(96., 103.), 1,
                               (self.row.geometry_id,), self.plan.inferred_cycle_px, prior)
        trial = _balanced_window(self.row, original, (self.row,), proof, target)
        self.assertTrue(proof.covers(trial, self.plan.inferred_cycle_px))
        self.assertLess(trial.joint_spans_px[0], prior.width)
        self.assertEqual(trial.mandatory_source_footprint, original.mandatory_source_footprint)
        self.assertEqual(trial.joint_spans_px[1], original.joint_spans_px[1])
        self.assertEqual(proof.balanced_span(original, target).center, prior.center)
        for bad in (dict(peer_ordinal=2), dict(peer_ids=('p', 'p')), dict(contact_ids=(('a',), ('a',))),
                    dict(member_ids=('wrong',)), dict(limits_px=prior)):
            self.assertFalse(replace(proof, **bad).covers(trial, self.plan.inferred_cycle_px))

    def test_common_and_ordinary_windows_balance_only_the_wider_side(self):
        base = compose_source((self.row,))
        original, = base.windows
        left = min(x for x, _ in original.required_source_footprint)
        right = max(x for x, _ in original.required_source_footprint)
        a = left+1.1
        common = frame_for(self.row, (anchor(a), anchor(a+100.)))
        primary = measured_transport_windows(common.placements[0], base, primary_rows=(self.row,))
        self.assertEqual(primary, measured_transport_windows(common, base))
        self.assertTrue(primary.supported)
        self.assertLess(primary.width_px, base.width_px)
        w, = primary.windows
        self.assertEqual(w.joint_spans_px, w.expected_dimensions(0., w.fixed_size.raster_target(400)))
        self.assertEqual(w.measured_transport.original_span_px, Span(left, right))
        self.assertEqual(min(x for x, _ in w.required_source_footprint), left)
        self.assertAlmostEqual(max(x for x, _ in w.required_source_footprint), a+101.1)
        shifted = tuple((x+.0625, y) for x, y in w.required_source_footprint)
        with self.assertRaisesRegex(ValueError, "registered endpoints"):
            replace(w, required_source_footprint=shifted, requested_source_footprint=shifted
                    ).expected_dimensions(0., w.fixed_size.raster_target(400))
        conflict = frame_for(self.row, (anchor(a), anchor(right-1.1)))
        self.assertIs(measured_transport_windows(conflict, base), base)

    def test_guarded_contacts_respect_all_canonical_positions_in_each_direction(self):
        def positioned(slot, start):
            polygon = rectangle(start, 50., 100., 50.)
            requested = fixed_output_rectangle(slot.fixed_size, slot.width_axis, polygon, slot.source_extent,
                                               preferred_center=(start+50., 75.))
            envelope = replace(slot.envelope, canonical_source_footprint=polygon, feasible_source_footprint=polygon)
            return replace(slot, envelope=envelope, mandatory_source_footprint=polygon,
                           requested_source_footprint=requested, required_source_footprint=requested)

        contacts = ((ObservationId("first"),), (ObservationId("last"),))
        for direction in (1, -1):
            slot = replace(photo(2, 20., 100., 50.), sequence_direction=direction)
            original, = compose_source((slot,)).windows
            left = min(x for x, _ in original.required_source_footprint)
            x = left+1.
            part = NS(original_trace_bounds=tuple((t, Span(x, x+100.)) for t in (0, 25, 50)))
            member = positioned(slot, x)
            original = replace(original, mandatory_source_footprint=member.mandatory_source_footprint)
            row = NS(geometry_id=slot.geometry_id, width_axis=slot.width_axis, sequence_direction=direction,
                members=(member,), fixed_size=slot.fixed_size, enclosing_veto_indices=(), boundary_use=slot.boundary_use,
                source_extent=slot.source_extent, mandatory_source_footprint=member.mandatory_source_footprint)
            new = _guarded_window(row, original, part, contacts, .25)
            self.assertTrue(new.supported)
            self.assertEqual(new.measured_transport.guarded_contacts, contacts[::direction])
            self.assertEqual(new.joint_spans_px, new.expected_dimensions(0., slot.fixed_size.raster_target(400)))
            self.assertLess(new.joint_spans_px[0], original.joint_spans_px[0])
            self.assertEqual(min(p[0] for p in new.required_source_footprint), left)
            self.assertIs(_guarded_window(row, original, part, ((), contacts[1]), .25), original)
            self.assertIs(_guarded_window(row, original, part, (contacts[0], contacts[0]), .25), original)
            other = positioned(slot, left+3.)
            row.members = (member, other)
            self.assertIs(_guarded_window(row, original, part, contacts, .25), original)

    def test_opposite_centre_predictions_must_agree_over_the_entire_fit(self):
        window, = self.plan.windows
        pair = MeasuredTransportPair(ObservationId("a"), ObservationId("b"), Span(20., 23.), Span(120., 124.),
            ("slot:1",), 0., Span(18., 126.), Span(20., 22.), Span(121., 123.))
        self.assertEqual(pair.balanced_span(window, 105.), pair.original_span_px)
        certain = replace(pair, start_fit_px=Span(20., 21.), end_fit_px=Span(120., 121.))
        self.assertEqual(certain.balanced_span(window, 105.), Span(18., 124.))
        other_side = replace(certain, start_fit_px=Span(23., 23.), end_fit_px=Span(123., 124.))
        self.assertEqual(other_side.balanced_span(window, 105.), Span(20., 126.))
        self.assertIsNone(replace(pair, start_px=Span(17., 22.)).balanced_span(window, 105.))

    def test_recovered_stock_margin_does_not_move_to_the_opposite_measured_side(self):
        window, = self.plan.windows
        a, b = ObservationId("a"), ObservationId("b")
        stock = TerminalStockProtection("source", window.lane_id, "query", BoundaryAxis.X, 1,
            BoundaryRole.END, ObservationId("stock"), b, ObservationId("outer"), Span(121., 128.),
            terminal_exterior_px=121.5, full_width_stock_limit_px=124.)
        pair = MeasuredTransportPair(a, b, Span(19., 21.), Span(119., 124.), ("slot:1",), 109.,
            Span(16., 125.), Span.exact(20.), Span.exact(120.))
        self.assertEqual(pair.balanced_span(window, 106.), Span(18., 124.))
        measured = replace(pair, exterior=stock)
        self.assertEqual(measured.balanced_span(window, 106.), Span(19., 124.))
        partial = replace(stock, required_source_normal_px=Span(121., 124.5))
        self.assertEqual(replace(pair, exterior=partial).balanced_span(window, 106.), Span(19., 124.))
        undecided = replace(pair, end_fit_px=Span(120., 124.))
        self.assertEqual(replace(undecided, exterior=partial).balanced_span(window, 106.),
                         undecided.balanced_span(window, 106.))
        reverse = replace(stock, role=BoundaryRole.START, inner_edge_id=a, required_source_normal_px=Span(12., 19.),
                          terminal_exterior_px=18.5, full_width_stock_limit_px=16.)
        low = replace(pair, start_px=Span(16., 21.), end_px=Span(119., 121.), original_span_px=Span(15., 124.))
        self.assertEqual(replace(low, exterior=reverse).balanced_span(window, 106.), Span(16., 121.))

    def test_measured_scanner_clearance_keeps_the_opposite_end_and_every_member(self):
        for high in (False, True):
            for direction in (-1, 1):
                for cycle in (0., 109.):
                    low = 19. if high else 15.
                    row = replace(photo(1, low, 106., 50.), sequence_direction=direction)
                    original, = compose_source((row,), cycle=cycle).windows
                    target = row.fixed_size.raster_target(400)
                    requested = fixed_output_rectangle(row.fixed_size, row.width_axis,
                        row.mandatory_source_footprint, row.source_extent, preferred_center=(70., 75.))
                    member = replace(row, requested_source_footprint=requested, required_source_footprint=requested,
                        envelope=replace(row.envelope,
                        feasible_source_footprint=rectangle(19., 50., 102., 50.),
                        canonical_source_footprint=rectangle(20., 50., 100., 50.)))
                    ids = ObservationId("left"), ObservationId("right")
                    stock = TerminalStockProtection("src", row.lane_id, "query", BoundaryAxis.X, direction,
                        BoundaryRole.END if high == (direction > 0) else BoundaryRole.START,
                        ObservationId("stock"), ids[int(high)], ObservationId("outer"),
                        Span(119., 130.) if high else Span(10., 21.),
                        terminal_exterior_px=122.5 if high else 17.5, full_width_stock_limit_px=124.5 if high else 15.5,
                        scanner_guard_px=1)
                    points = [p[0] for p in original.requested_source_footprint]
                    pair = MeasuredTransportPair(*ids[::direction], *(Span(19., 21.), Span(119., 121.))[::direction],
                        (row.geometry_id,), cycle, Span(min(points), max(points)),
                        *(Span.exact(20.), Span.exact(120.))[::direction], exterior=stock)
                    trial = _scanner_window(row, original, (member,), pair, target[0])
                    self.assertIsNotNone(trial)
                    self.assertTrue(trial.supported)
                    self.assertEqual(trial.field_source_footprint, original.mandatory_source_footprint)
                    self.assertEqual(trial.expected_dimensions(cycle, target), trial.joint_spans_px)
                    self.assertEqual(trial.joint_spans_px[1], original.joint_spans_px[1])
                    before = pair.balanced_span(original, target[0])
                    after = pair.balanced_span(trial, target[0])
                    self.assertEqual(after, Span(before.minimum, before.maximum-1.) if high else
                                     Span(before.minimum+1., before.maximum))
                    self.assertFalse(pair.covers(replace(trial, mandatory_source_footprint=trial.field_source_footprint),
                                                 cycle))
                    self.assertFalse(replace(pair, exterior=replace(stock, scanner_guard_px=None)).covers(trial, cycle))
                    self.assertIsNone(_scanner_window(row, original, (member, row), pair, target[0]))
                    unbalanced = replace(pair, start_fit_px=Span(10., 130.), end_fit_px=Span(10., 130.))
                    self.assertIsNone(_scanner_window(row, original, (member,), unbalanced, target[0]))

    def test_cycle_and_all_member_checks_remain_replayable_in_either_direction(self):
        for direction in (1, -1):
            row = replace(self.row, sequence_direction=direction)
            original = compose_source((row,), cycle=109.)
            result = measured_transport_windows(frame_for(row, self.pair[::direction]), original)
            self.assertTrue(result.supported)
            self.assertEqual(original.width_px, 109.)
            self.assertLess(result.width_px, original.width_px)
            self.assertEqual(result.height_px, original.height_px)
            w, = result.windows
            self.assertEqual(w.mandatory_source_footprint, row.mandatory_source_footprint)
            self.assertEqual(w.joint_spans_px, w.expected_dimensions(109., row.fixed_size.raster_target(400)))
            self.assertEqual(w.measured_transport.protected_span(w), Span(19., 121.))
            self.assertFalse(replace(result, inferred_cycle_px=108.).supported)
            self.assertFalse(replace(result, windows=(replace(w, measured_transport=None),)).supported)
            changed = replace(w, measured_transport=replace(w.measured_transport, member_ids=()))
            with self.assertRaisesRegex(ValueError, "registered endpoints"):
                changed.expected_dimensions(109., row.fixed_size.raster_target(400))

    def test_local_pair_keeps_its_role_and_requires_two_disjoint_width_witnesses(self):
        local = tuple(replace(b, use=SequenceBindingUse.LOCAL_REFINEMENT) for b in self.pair)
        common = frame_for(self.row, local)
        fit = common.sequence_fit
        fit.role_bindings = local + tuple(anchor(x) for x in (135., 235., 250., 350.))
        width = fit.frame_width_inference = NS(
            state=EvidenceState.SUPPORTED, authority_basis=SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
            supporting_frame_ordinals=(1, 2, 3), observation_ids=tuple(b.observation_id for b in fit.role_bindings))
        result = measured_transport_windows(common, self.plan)
        window, = result.windows
        self.assertEqual(window.measured_transport.corroborating_ordinals, (2, 3))
        self.assertLess(result.width_px, self.plan.width_px)
        self.assertTrue(result.supported)
        self.assertEqual(window.mandatory_source_footprint, self.row.mandatory_source_footprint)
        self.assertEqual(fit.role_bindings[:2], local)
        duplicate = replace(window.measured_transport, corroborating_ordinals=(2, 2))
        self.assertFalse(duplicate.covers(window, 109.))
        self.assertFalse(replace(duplicate, corroborating_ordinals=(1, 2)).covers(window, 109.))
        plain = compose_source((self.row,))
        self.assertEqual(measured_transport_windows(common, plain), plain)

        for peers in ((1, 2), (2, 3)):
            width.supporting_frame_ordinals = peers
            self.assertEqual(measured_transport_windows(common, self.plan), self.plan)
        width.supporting_frame_ordinals = (1, 2, 3)
        width.observation_ids = width.observation_ids[1:]
        self.assertEqual(measured_transport_windows(common, self.plan), self.plan)
        width.observation_ids = (local[0].observation_id,) + width.observation_ids
        originals = fit.role_bindings
        for group in (local[0].evidence_group_id, originals[3].evidence_group_id):
            fit.role_bindings = originals[:-1] + (replace(originals[-1], evidence_group_id=group),)
            self.assertEqual(measured_transport_windows(common, self.plan), self.plan)

    def test_weak_correlated_or_unregistered_evidence_keeps_the_reserve(self):
        a, b = self.pair
        for other in (replace(b, use=SequenceBindingUse.LOCAL_REFINEMENT),
                      replace(b, evidence_group_id=a.evidence_group_id),
                      replace(b, correlated_binding_group_ids=(b.observation_id, a.observation_id)),
                      replace(b, line_evidence=None),
                      replace(b, line_evidence=replace(b.line_evidence, physical_line_region=None)),
                      replace(b, line_evidence=replace(b.line_evidence, physical_position_offset_px=Span(0., 1.))),
                      replace(b, full_position_interval_px=Span(119., 130.)), anchor(110.)):
            common = frame_for(self.row, (a, other))
            self.assertIs(measured_transport_windows(common, self.plan), self.plan)

    def test_no_change_to_failed_or_mismatched_proposals_and_additional_guards(self):
        common = frame_for(self.row, self.pair)
        common.budget_supported = False
        self.assertIs(measured_transport_windows(common, self.plan), self.plan)
        common.budget_supported = True
        guarded = compose_source((self.row,), 109., guards=(WindowGuard(length=Span(20., 120.)),))
        self.assertIs(measured_transport_windows(common, guarded), guarded)
        common.placements[0].frames[0].lane_ordinal = 2
        self.assertIs(measured_transport_windows(common, self.plan), self.plan)
        common.placements[0].frames[0].lane_ordinal = 1
        common.placements[0].frames[0].end.position_observation_ids = ()
        self.assertIs(measured_transport_windows(common, self.plan), self.plan)

    def test_one_sided_contour_never_pads_the_other_side(self):
        for axis in (BoundaryAxis.X, BoundaryAxis.Y):
            polygon = self.row.mandatory_source_footprint
            if axis == BoundaryAxis.Y:
                polygon = tuple((y, x) for x, y in reversed(polygon))
            for direction in (1, -1):
                row = NS(enclosing_veto_indices=(), source_extent=self.row.source_extent, width_axis=axis,
                         mandatory_source_footprint=polygon)
                for dark in (False, True):
                    original = Span(20., 140.) if dark else Span(0., 120.)
                    prior = (original, None) if dark else (None, original)
                    centers = [70., 70.]
                    _contain_contour_centers(centers, (row, row), (106., 106.), prior[::direction])
                    expected = [73., 70.] if dark else [70., 67.]
                    self.assertEqual(centers, expected[::direction])


class InferredContactTest(unittest.TestCase):
    def sample(self, position, trace, polarity):
        side = MaterialBackgroundSide.RIGHT if polarity < 0 else MaterialBackgroundSide.LEFT
        photo, stock = ((200., 100.) if polarity < 0 else (100., 200.))
        x = position + trace/100.
        return BroadMaterialTraceObservation(ObservationId(f"b:{trace}:{position}"), "registered", trace//40,
            trace//20, trace, x, Span(x-.5, x+.5), Span(x-1., x+1.), (.25, .5), (100., 98.),
            10., 90., 1., photo, stock, photo/10., stock/10., polarity, side, 1., 70., 1., True)

    def setUp(self):
        self.cross = Span(0., 100.)
        self.samples = tuple(self.sample(x, trace, sign) for trace in range(0, 101, 20)
                             for x, sign in ((120, -1), (150, 1)))

    def test_tilted_raw_pair_needs_consistent_stock_and_every_region(self):
        for high, x in ((True, 120.), (False, 150.)):
            middle, full = _contacts(self.samples, high, self.cross, 5)
            self.assertTrue(middle.contains(x+.5))
            self.assertTrue(full.contains(x-1.) and full.contains(x+2.))
        self.assertIsNone(_contacts(self.samples[:-4], True, self.cross, 5))
        self.assertIsNone(_contacts(self.samples[:4]+self.samples[8:], True, self.cross, 5))
        self.assertIsNone(_contacts(self.samples[::2], True, self.cross, 5))
        self.assertIsNone(_contacts(self.samples+self.samples[:1], True, self.cross, 5))
        self.assertIsNone(_contacts(self.samples[:1]+(replace(self.samples[1], query_id="unrelated"),)
                                    + self.samples[2:], True, self.cross, 5))
        mismatch = tuple(replace(s, left_tone_mean=250.) if s.polarity > 0 else s for s in self.samples)
        self.assertIsNone(_contacts(mismatch, True, self.cross, 5))
        bent = self.samples[:6]+(self.sample(127, 60, -1),)+self.samples[7:]
        self.assertIsNone(_contacts(bent, True, self.cross, 5))

    def test_one_common_width_across_both_contacts_and_both_neighbor_gaps(self):
        other = tuple(self.sample(x, t, sign) for t in range(0, 101, 20)
                      for x, sign in ((250, -1), (280, 1)))
        samples = self.samples + other
        bounds = Span(148., 153.), Span(246., 256.)
        peers = Span(118., 123.), Span(278., 283.)
        def check(rows, width=Span(95., 105.)):
            return aperture_contacts(rows, bounds, peers, self.cross, width, 20.)
        limits, ids = check(samples)
        self.assertLess(limits[0].minimum, 148.)
        self.assertGreater(limits[1].maximum, 256.)
        self.assertEqual(set(ids[0]+ids[1]), {t.transition_id for t in samples})
        self.assertIsNone(check(samples, Span(103., 105.)))
        self.assertIsNone(check(samples + samples[:1]))
        self.assertIsNone(check(self.samples + other[::2]))
        self.assertIsNone(check(self.samples[4:] + other))
        # Each station fits separately, but they cannot share a physical W.
        self.assertIsNone(check(self.samples + (self.sample(255, 0, -1),) + other[1:]))
        # A second peak on one ray cannot be dropped to clear a separator.
        conflict = samples + (self.sample(149, 20, -1),)
        self.assertIsNone(aperture_contacts(conflict, bounds, (Span(118., 150.), peers[1]),
                                            self.cross, Span(95., 105.), 20.))

    def test_corroboration_preserves_measured_side_and_full_target(self):
        window, = compose_source((photo(1, 20., 100., 50.),), 109.).windows
        pair = MeasuredTransportPair(ObservationId("a"), None, Span(20., 21.), Span(118., 123.),
            ("slot:1",), 109., Span(18., 127.), Span.exact(20.), Span.exact(120.),
            InferredContact(True, self.samples))
        self.assertEqual(pair.balanced_span(window, 106.), Span(18., 124.))
        self.assertIsNone(replace(pair, contact=InferredContact(False, self.samples)).balanced_span(window, 106.))
        self.assertIsNone(replace(pair, end_px=Span(118., 128.)).balanced_span(window, 106.))

    def test_output_contacts_cannot_supply_their_own_replay_evidence(self):
        from tools.regression.report_validation import _replay_contacts

        lane = {"sequence_polarity_views": None}
        window = {"measured_transport": {"contact": {"samples": self.samples}}}
        geometry = {"lanes": [lane], "source_composition": {"windows": [window]}}
        self.assertIsNone(_replay_contacts(geometry, None))
        lane["sequence_polarity_views"] = {"source": None}
        self.assertIsNone(_replay_contacts(geometry, None))
        lane["sequence_polarity_views"] = {"source": {"measurements": [{"query_id": "registered"}]}}
        with self.assertRaisesRegex(ValueError, "measurement ledger"):
            _replay_contacts(geometry, {"lanes": [{"phase_input": {"sequence_measurement_sets": []}}]})

    def test_two_facing_edges_must_enclose_stock_even_at_the_worst_station(self):
        peer = Span(149., 152.)

        def read(samples, adjacent=peer):
            return stock_corridor(samples, True, self.cross, adjacent, 10., fit_center=False)

        span, center = read(self.samples)
        self.assertIsNone(center)
        self.assertLess(span.minimum, 119.)
        self.assertGreater(span.maximum, 122.)
        self.assertIsNone(read(self.samples, Span(156., 158.)))
        self.assertIsNone(read(self.samples[:4]+self.samples[8:]))
        self.assertIsNone(read(self.samples+(self.sample(146., 60, -1),)))
        changed = replace(self.samples[1], left_tone_mean=300.)
        self.assertIsNone(read((self.samples[0], changed, *self.samples[2:])))
        self.assertIsNone(read((self.samples[0], replace(self.samples[1], trace_ordinal=2), *self.samples[2:])))

    def bracket_scene(self, direction):
        slots = ((anchor(10.), anchor(110.)), (None, None), (anchor(270.), anchor(370.)))
        ordered = tuple(pair[::direction] for pair in slots[::direction])
        bindings = sum(ordered, ())
        width = NS(state=EvidenceState.SUPPORTED, supporting_frame_ordinals=(1, 3),
                   authority_basis=SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
                   observation_ids=tuple(b.observation_id for b in bindings if b), width_px=Span(99., 101.))
        fit = NS(frame_width_inference=width, role_bindings=bindings, adjacency_relations=(),
                 template=NS(direction=direction, frame_width_px=Span(97., 103.), pitch_px=Span(129., 131.)))
        frames, outputs = [], []
        for i, pair in enumerate(ordered, 1):
            edges = []
            for role, binding, x in zip((BoundaryRole.START, BoundaryRole.END), pair,
                                         (140., 240.)[::direction], strict=True):
                edges.append(NS(role=role, named_position_inference=None,
                    position_source=PositionSource.OBSERVED_TRANSITION if binding else PositionSource.INFERRED_SEQUENCE,
                    position_observation_ids=(binding.observation_id,) if binding else (),
                    line_evidence=binding.line_evidence if binding else None,
                    canonical_position_px=binding.canonical_position_px if binding else x,
                    full_position_interval_px=binding.full_position_interval_px if binding else Span(x-1., x+1.)))
            frames.append(NS(lane_ordinal=i, start=edges[0], end=edges[1]))
            envelope = NS(lane_ordinal=i, placement_id="original", global_lattice_constraint_ids=("shared",),
                          sequence_constraint_basis=SequenceProjectionConstraintBasis.GLOBAL_LATTICE_AUTHORITY)
            outputs.append(NS(members=(NS(envelope=envelope),), enclosing_veto_indices=()))
        lattice = NS(state=EvidenceState.SUPPORTED, constraints=(NS(constraint_id="shared"),))
        placement = NS(placement_id="original", frames=frames, sequence_fit=fit, global_lattice_authority=lattice)
        common = NS(placements=(placement,), output_footprints=outputs, sequence_fit=fit, frame_member_indices=())
        samples = tuple(self.sample(x, t, sign) for t in range(0, 101, 20) for x, sign in
                        ((110, -1), (140, 1), (240, -1), (270, 1)))
        return common, samples

    def test_only_one_separated_margin_can_move_and_all_inferred_positions_remain(self):
        relations = tuple(SeparatorRelation(i, SeparatorRelationKind.NOMINAL, Span.exact(0.), 0.) for i in (1, 2))
        base, = compose_source((photo(2, 137., 106., 50.),), 109.).windows
        self.assertEqual([min(p[0] for p in base.required_source_footprint),
                          max(p[0] for p in base.required_source_footprint)], [135.5, 244.5])
        target = base.fixed_size.raster_target(400)
        for direction in (1, -1):
            for high in (False, True):
                owner, _ = self.bracket_scene(direction)
                fit = owner.sequence_fit
                fit.frame_width_inference = None
                fit.adjacency_relations = relations
                owner.output_footprints[1].members[0].geometry_id = "slot:2"
                original = replace(base, sequence_direction=direction)
                positions = ((225., -1), (270., 1)) if high else ((110., -1), (155., 1))
                samples = tuple(self.sample(x, t, sign) for t in range(0, 101, 20) for x, sign in positions)

                def measure(reads=samples):
                    return _separated_margin(owner, owner.placements, 1, original, 109., target[0],
                                             self.cross, lambda *args: reads, 10.)

                proof = measure()
                self.assertIsNotNone(proof)
                self.assertIs(proof.high, high)
                self.assertEqual(len(proof.transition_ids), 12)
                span = proof.balanced_span(original, target[0])
                self.assertEqual(span, Span(135.5, 243.5) if high else Span(136.5, 244.5))
                vertical = replace(original, width_axis=BoundaryAxis.Y,
                                   mandatory_source_footprint=tuple((y, x) for x, y in original.mandatory_source_footprint))
                self.assertEqual(proof.balanced_span(vertical, target[0]), span)
                requested = tuple((span.minimum if x < 190. else span.maximum, y)
                                  for x, y in original.required_source_footprint)
                trial = replace(original, measured_transport=proof, joint_spans_px=(span.width, original.joint_spans_px[1]),
                                requested_source_footprint=requested, required_source_footprint=requested)
                self.assertTrue(proof.covers(trial, 109.))
                self.assertEqual(trial.expected_dimensions(109., target), trial.joint_spans_px)
                self.assertFalse(replace(proof, member_ids=()).covers(trial, 109.))
                self.assertFalse(replace(proof, transition_ids=proof.transition_ids*2).covers(trial, 109.))
                self.assertIsNone(replace(proof, width_px=Span(97., 109.)).balanced_span(original, target[0]))
                self.assertIsNone(replace(proof, flank_px=Span(139., 241.)).balanced_span(original, target[0]))
                protected = replace(original, mandatory_source_footprint=rectangle(135.5, 50., 109., 50.))
                self.assertIsNone(proof.balanced_span(protected, target[0]))
                self.assertIsNone(measure(samples[:-4]))
                self.assertIsNone(measure(samples[::2]))
                # Even one unresolved or weak peak on the strip invalidates clearance.
                t = self.sample(244. if high else 136., 40, -1 if high else 1)
                self.assertIsNone(measure((*samples, t)))
                self.assertIsNone(measure((*samples, replace(t, native_broad_luma=False))))
                self.assertIsNone(measure((*samples, self.sample(230. if high else 150., 40, -t.polarity))))
                other = tuple(self.sample(x, t, sign) for t in range(0, 101, 20)
                              for x, sign in (((110., -1), (155., 1)) if high else ((225., -1), (270., 1))))
                self.assertIsNone(measure(samples+other))
                owner.frame_member_indices = ((0,), (0,), (0,))
                self.assertIsNone(measure())
                owner.frame_member_indices = ()
                fit.adjacency_relations = ()
                self.assertIsNone(measure())
                fit.adjacency_relations = relations
                j = 2 if high == (direction > 0) else 0
                owner.output_footprints[j].enclosing_veto_indices = (0,)
                self.assertIsNone(measure())

    def test_brackets_in_both_directions_require_complete_independent_neighbors(self):
        def measure(common, samples):
            batch = NS(query=NS(search_intervals_px=(Span(0., 380.),)), broad_material_transitions=samples)
            return _bracketed_edges(common, common.placements, 1, (None, None), (), self.cross,
                                    contacts_from_measurements((batch,)), 10.)
        for direction in (1, -1):
            common, samples = self.bracket_scene(direction)
            proof, edges, _ = measure(common, samples)
            self.assertEqual(proof.peer_width_px, Span(98., 102.))
            self.assertEqual(len(proof.low_transition_ids), 12)
            self.assertEqual(len(proof.high_transition_ids), 12)
            self.assertTrue(edges[::direction][0].contains(139.))
            self.assertTrue(edges[::direction][1].contains(241.))
            pair = MeasuredTransportPair(None, None, *edges, ("slot:2",), 109., Span(135.5, 244.5),
                                         *edges, bracket=proof)
            window, = compose_source((photo(2, 140., 100., 50.),), 109.).windows
            window = replace(window, sequence_direction=direction)
            reduced = pair.balanced_span(window, 106.)
            self.assertEqual(reduced.center, pair.original_span_px.center)
            self.assertLess(reduced.width, 109.)
            self.assertGreaterEqual(reduced.width, 106.)
            self.assertIsNone(measure(common, tuple(t for t in samples if t.canonical_coordinate_px < 200.)))
            with self.assertRaises(ValueError):
                replace(proof, low_transition_ids=proof.high_transition_ids)
            common.output_footprints[0].enclosing_veto_indices = (0,)
            self.assertIsNone(measure(common, samples))
            common.output_footprints[0].enclosing_veto_indices = ()
            common.output_footprints[2].members[0].envelope.global_lattice_constraint_ids = ("other",)
            self.assertIsNone(measure(common, samples))
            common.output_footprints[2].members[0].envelope.global_lattice_constraint_ids = ("shared",)
            fit = common.sequence_fit
            fit.frame_width_inference.supporting_frame_ordinals = (1,)
            self.assertIsNone(measure(common, samples))
            fit.frame_width_inference.supporting_frame_ordinals = (1, 3)
            bindings = fit.role_bindings
            fit.role_bindings = bindings[:-1] + (replace(bindings[-1], evidence_group_id=bindings[0].evidence_group_id),)
            self.assertIsNone(measure(common, samples))

    def paired_scene(self, direction, missing, use):
        from x5crop.detection.photo_geometry.template_placement import _shift_sequence_line_evidence

        common, _ = self.bracket_scene(direction)
        fit = common.sequence_fit
        width = fit.frame_width_inference
        width.inferred_role_indices = (2+missing,)
        width.validation_only_role_indices = ()
        fit.pitch_fit = NS(frame_width_px=width.width_px)
        fit.template.frame_width_px = Span(98.5, 101.5)
        sign = direction if missing else -direction
        band = ObservationId("join")
        a = replace(anchor(140. if sign > 0 else 240.), use=use, evidence_group_id=band)
        bindings = list(fit.role_bindings)
        bindings[3-missing] = a
        ordinal = 2-missing
        near = 1 if missing else 4
        bindings[near] = replace(bindings[near], evidence_group_id=band)
        fit.role_bindings = tuple(bindings)
        fit.bound_observation_ids = tuple(b.observation_id for b in bindings if b)
        fit.adjacency_relations = (SeparatorRelation(ordinal, SeparatorRelationKind.NORMAL, Span.exact(0.), 0.,
            band, *(b.observation_id for b in bindings[2*ordinal-1:2*ordinal+1]), Span(28., 32.), 30.),)
        parent, = common.placements
        frame = parent.frames[1]
        direct, indirect = (frame.start, frame.end) if missing else (frame.end, frame.start)
        direct.position_source = PositionSource.OBSERVED_TRANSITION
        direct.position_observation_ids = (a.observation_id,)
        direct.line_evidence = a.line_evidence
        indirect.position_observation_ids = fit.bound_observation_ids
        indirect.line_evidence = _shift_sequence_line_evidence(a.line_evidence, width.width_px, sign)
        indirect.full_position_interval_px = Span(238., 242.) if sign > 0 else Span(138., 142.)
        common.frame_member_indices = ((0,), (1,), (2, 3))
        common.placements = tuple(NS(**{**vars(parent), "placement_id": str(i)}) for i in range(4))
        for row, group in zip(common.output_footprints, common.frame_member_indices, strict=True):
            original, = row.members
            row.mandatory_source_footprint = rectangle(0., 0., 100., 100.)
            row.members = tuple(NS(envelope=NS(**{**vars(original.envelope), "placement_id": str(i)}),
                                   geometry_id=f"slot:{i+1}") for i in group)
        photo_row = replace(photo(2, 137., 106., 50.), sequence_direction=direction)
        window, = compose_source((photo_row,), cycle=110.).windows
        positions = (110., 140.) if sign > 0 else (240., 270.)
        samples = tuple(self.sample(x-t/100., t, pol) for t in range(0, 101, 20)
                        for x, pol in zip(positions, (-1, 1), strict=True))

        def measure(readings=samples):
            return _paired_reserve(common, common.placements[1:2], 1, missing, a, window,
                                    110., 10., lambda *args: readings, window.fixed_size.raster_target(400)[0])
        return common, window, samples, measure

    def test_registered_join_checks_each_photos_own_members_and_both_removed_strips(self):
        for direction in (1, -1):
            for missing in (0, 1):
                common, w, samples, measure = self.paired_scene(direction, missing, SequenceBindingUse.PHASE_ANCHOR)
                proof = measure()
                self.assertEqual(proof.paired_transition_ids, tuple(t.transition_id for t in samples))
                self.assertEqual(proof.balanced_span(w, 106.), Span(136., 244.))
                requested = tuple((x+1 if x < 190. else x-1, y) for x, y in w.required_source_footprint)
                trial = replace(w, measured_transport=proof, joint_spans_px=(108., w.joint_spans_px[1]),
                                required_source_footprint=requested, requested_source_footprint=requested)
                self.assertTrue(proof.covers(trial, 110.))
                self.assertFalse(replace(proof, paired_transition_ids=()).covers(trial, 110.))
                self.assertFalse(replace(proof, separator_id=None).covers(trial, 110.))
                self.assertFalse(replace(proof, paired_transition_ids=proof.paired_transition_ids*2).covers(trial, 110.))
                self.assertIsNone(measure(samples[:-4]))
                self.assertIsNone(measure(samples+(self.sample(135., 60, 1),)))
                self.assertIsNone(measure(samples+(self.sample(244., 60, -1),)))
                common.output_footprints[2].members[1].envelope.global_lattice_constraint_ids = ("foreign",)
                self.assertIsNone(measure())
                common.output_footprints[2].members[1].envelope.global_lattice_constraint_ids = ("shared",)
                common.output_footprints[0].enclosing_veto_indices = (0,)
                self.assertIsNone(measure())
                common.output_footprints[0].enclosing_veto_indices = ()
                common.sequence_fit.frame_width_inference.validation_only_role_indices = (2+missing,)
                self.assertIsNone(measure())

    def test_local_join_cannot_supply_its_own_width_or_borrow_a_separator(self):
        common, _, _, measure = self.paired_scene(1, 1, SequenceBindingUse.LOCAL_REFINEMENT)
        fit = common.sequence_fit
        self.assertIsNotNone(measure())
        relation, = fit.adjacency_relations
        fit.adjacency_relations = (replace(relation, separator_band_observation_id=ObservationId('another')),)
        self.assertIsNone(measure())
        fit.adjacency_relations = (relation,)
        bindings = fit.role_bindings
        fit.role_bindings = (*bindings[:-1], replace(bindings[-1], evidence_group_id=relation.separator_band_observation_id))
        self.assertIsNone(measure())
        fit.role_bindings = bindings
        fit.frame_width_inference.supporting_frame_ordinals = (1,)
        self.assertIsNone(measure())
        fit.frame_width_inference.supporting_frame_ordinals = (1, 3)
        fit.frame_width_inference.observation_ids = fit.bound_observation_ids
        self.assertIsNone(measure())

    def test_single_anchor_keeps_whole_aperture_and_all_members_without_locating_the_missing_edge(self):
        from x5crop.detection.photo_geometry.template_placement import _shift_sequence_line_evidence

        for direction in (1, -1):
            for missing in (0, 1):
                common, _ = self.bracket_scene(direction)
                fit = common.sequence_fit
                width = fit.frame_width_inference
                fit.template.frame_width_px = Span(98.5, 101.5)
                fit.pitch_fit = NS(frame_width_px=width.width_px)
                sign = direction if missing else -direction
                a = anchor(140. if sign > 0 else 240.)
                fit.role_bindings = (*fit.role_bindings[:2], *((a, None) if missing else (None, a)),
                                     *fit.role_bindings[4:])
                fit.bound_observation_ids = tuple(b.observation_id for b in fit.role_bindings if b)
                width.observation_ids = fit.bound_observation_ids
                width.inferred_role_indices = (2+missing,)
                width.validation_only_role_indices = ()
                frame = common.placements[0].frames[1]
                direct, indirect = (frame.start, frame.end) if missing else (frame.end, frame.start)
                direct.position_source = PositionSource.OBSERVED_TRANSITION
                direct.position_observation_ids = (a.observation_id,)
                direct.line_evidence = a.line_evidence
                indirect.position_observation_ids = fit.bound_observation_ids
                indirect.line_evidence = _shift_sequence_line_evidence(a.line_evidence, width.width_px, sign)
                indirect.full_position_interval_px = Span(238., 242.) if sign > 0 else Span(138., 142.)
                # The fixture's nominal 106-pixel rectangle begins at x,
                # so x=137 centres the original 110-pixel cycle at 190.
                row = replace(photo(2, 137., 106., 50.), sequence_direction=direction)
                common.output_footprints[1].members[0].geometry_id = row.geometry_id
                original, = compose_source((row,), cycle=110.).windows
                self.assertEqual([min(p[0] for p in original.required_source_footprint),
                                  max(p[0] for p in original.required_source_footprint)], [135., 245.])
                target = row.fixed_size.raster_target(400)

                def measure(samples=()):
                    return _anchored_reserve(common, common.placements, 1, missing, a, a.full_position_interval_px,
                                             original, 110., 10., lambda *args: samples, target[0])

                proof = measure()
                self.assertIsNotNone(proof)
                self.assertEqual(proof.width_px, Span(98., 102.))
                biased = replace(proof, original_span_px=Span(138., 248.) if sign < 0 else Span(132., 242.))
                self.assertIsNone(biased.balanced_span(original, target[0]))
                span = proof.balanced_span(original, target[0])
                self.assertEqual(span, Span(136., 244.))
                vertical = replace(original, width_axis=BoundaryAxis.Y,
                                   mandatory_source_footprint=tuple((y, x) for x, y in original.mandatory_source_footprint))
                self.assertEqual(proof.balanced_span(vertical, target[0]), span)
                protected = replace(original, mandatory_source_footprint=rectangle(135.5, 50., 105., 50.))
                self.assertIsNone(proof.balanced_span(protected, target[0]))
                requested = tuple((x+1 if x < 190. else x-1, y) for x, y in original.required_source_footprint)
                trial = replace(original, measured_transport=proof, joint_spans_px=(108., original.joint_spans_px[1]),
                                requested_source_footprint=requested, required_source_footprint=requested)
                self.assertTrue(proof.covers(trial, 110.))
                self.assertEqual(trial.expected_dimensions(110., target), trial.joint_spans_px)
                self.assertFalse(replace(proof, peer_ordinals=(1, 2)).covers(trial, 110.))
                self.assertFalse(replace(proof, member_ids=()).covers(trial, 110.))
                self.assertFalse(replace(proof, peer_ids=proof.peer_ids[:2]*2).covers(trial, 110.))
                self.assertIsNone(replace(proof, width_px=Span(97., 103.)).balanced_span(original, target[0]))
                # The centre is inside the kept area. Its interval reaches the transition guard.
                signal = self.sample(241.4 if sign > 0 else 137.4, 60, -sign)
                self.assertIsNone(measure((signal,)))
                # A peak centred outside the old window can touch its outermost pixel.
                fringe = self.sample(245.9 if sign > 0 else 132.9, 60, -sign)
                self.assertIsNone(measure((fringe,)))
                self.assertEqual(measure((self.sample(250. if sign > 0 else 130., 60, -sign),)), proof)
                self.assertEqual(measure((self.sample(200., 60, -sign),)), proof)
                width.validation_only_role_indices = width.inferred_role_indices
                self.assertIsNone(measure())
                width.validation_only_role_indices = ()
                common.frame_member_indices = ((0,), (0,), (0,))
                self.assertIsNone(measure())
                common.frame_member_indices = ()
                common.output_footprints[2].members[0].envelope.global_lattice_constraint_ids = ("other",)
                self.assertIsNone(measure())
                common.output_footprints[2].members[0].envelope.global_lattice_constraint_ids = ("shared",)
                indirect.line_evidence = a.line_evidence
                self.assertIsNone(measure())
