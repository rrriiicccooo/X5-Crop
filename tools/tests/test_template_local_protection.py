from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

from x5crop.domain import EvidenceState, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.model import PositionSource
from x5crop.detection.photo_geometry.native_tapered_scan import ThroughStockColumns
from x5crop.detection.photo_geometry.template_local_protection import (
    LocalCoordinateProof, local_coordinate_proofs, observed_extent, stock_prediction_guards,
)
from x5crop.detection.photo_geometry.template_model import (
    SeparatorRelation, SeparatorRelationKind, SequenceBindingUse, ordered_template_roles,
)
from x5crop.detection.photo_geometry.template_native_grid_association import NativeGridConstraintKind as Kind
from x5crop.detection.photo_geometry.template_phase_model import PhaseCandidateProjectionBasis as Basis


class LocalProtectionTest(unittest.TestCase):
    def setUp(self):
        ok = EvidenceState.SUPPORTED
        self.key = Id("left-image-end")
        peer = Id("right-image-start")
        self.binding = Row(use=SequenceBindingUse.LOCAL_REFINEMENT, observation_id=self.key,
                           canonical_position_px=102., full_position_interval_px=Span(99., 105.),
                           fit_position_interval_px=Span(101., 103.))
        template = Row(count=2, roles=ordered_template_roles(2), direction=1)
        phase = Row(absolute_phase_interval_px=Span(10., 12.))
        self.state = Row(terminal_limit=None, optical_compartment_limits=(), phase_anchor_role_indices=(0,),
                         phase_anchor_observation_ids=(Id("anchor"),))
        self.inference = Row(state=ok, authority_id="width", inferred_role_indices=())

        def fit(full, narrow, *, bound=True, registered=False, position=102.):
            pitch = Row(frame_width_px=Span(85., 105.) if registered else Span(80., 100.),
                        canonical_frame_width_px=92., pitch_interval_px=Span(110., 120.), canonical_pitch_px=115.)
            return Row(template=template, phase_lattice_fit=phase, pitch_fit=pitch,
                       role_bindings=(None, self.binding if bound else None, None, None),
                       model_role_positions_px=(10., position, 125., 217.),
                       model_full_role_intervals_px=(None, full, None, None),
                       model_role_intervals_px=(None, narrow, None, None),
                       bound_observation_ids=(self.key,) if bound else (), adjacency_relations=(),
                       calibrated_nominal_grid_fit_state=self.state if registered else None,
                       frame_width_inference=self.inference if registered else None)

        self.old = fit(Span(90., 112.), Span(90., 112.), bound=False)
        self.local = fit(Span(90., 112.), Span(90., 112.))
        self.grid = fit(Span(95., 117.), Span(95., 117.), registered=True, position=107.)
        self.final = fit(Span(99., 105.), Span(101., 103.), registered=True)
        self.history = (self.old, None, self.local, self.grid, self.final)
        facts = (Row(role_index=1, observation_id=self.key, has_unconditional_coordinate_authority=True),)
        projection = Row(basis=Basis.CALIBRATED_NOMINAL_GRID, input_direct_role_authority=Row(facts=facts))
        self.propagation = Row(input_fit=self.local, output_fit=self.grid, projection=projection)
        self.phase = Row(global_lattice_authority=Row(state=ok, constraints=()), best=self.final,
                         direct_role_binding_authority=Row(facts=facts))
        self.width = Row(state=ok, authority_id="width", matches_placement=lambda fit: fit is self.final)
        self.constraint = Row(kind=Kind.MEASURED_RELATION, first_role_index=1, second_role_index=2,
                              observation_ids=(self.key, peer))
        self.association = Row(state=ok, native_variable_observation_ids=(self.key, peer),
                               independent_constraints=(self.constraint,),
                               matches_inputs=lambda p, w: p is self.phase and w is self.width)

    def proofs(self):
        return local_coordinate_proofs(self.history, self.propagation, self.phase, self.width, self.association)

    def test_rebuild_both_predictions_keep_native_range_and_each_representative(self):
        proof, = self.proofs()
        self.assertEqual((proof.role_index, proof.observation_id), (1, self.key))
        self.assertEqual((proof.original_prediction, proof.propagated_prediction), (Span(90., 112.), Span(95., 117.)))
        self.assertEqual(observed_extent(self.local, 1), Span(99., 105.))
        self.assertEqual(observed_extent(self.grid, 1), Span(99., 107.))
        side = Row(position_source=PositionSource.OBSERVED_TRANSITION, position_observation_ids=(self.key,),
                   canonical_position_px=102., full_position_interval_px=Span(99., 105.))
        placement = Row(sequence_fit=self.final, frames=(Row(end=side),))
        self.assertTrue(proof.matches_placement(placement))
        side.full_position_interval_px = Span(100., 105.)
        self.assertFalse(proof.matches_placement(placement))
        side.full_position_interval_px = Span(99., 105.)
        side.position_observation_ids = (Id("other"),)
        self.assertFalse(proof.matches_placement(placement))
        with self.assertRaises(ValueError):
            replace(proof, role_index=-1)

    def test_any_unexplained_width_or_narrow_range_keeps_history(self):
        for fit in (self.old, self.local, self.grid, self.final):
            for field in ("model_role_intervals_px", "model_full_role_intervals_px"):
                spans = getattr(fit, field)
                extra = Span(spans[1].minimum, spans[1].maximum+1.e-9)
                setattr(fit, field, (None, extra, None, None))
                self.assertFalse(self.proofs())
                setattr(fit, field, spans)
        self.assertEqual(len(self.proofs()), 1)

    def test_stock_guard_needs_both_independent_proofs_and_the_same_registered_measured_pair(self):
        a, b = self.key, Id("right-image-start")
        row = SeparatorRelation(1, SeparatorRelationKind.NORMAL, Span(-1., 1.), 0.,
                                Id("material"), a, b, Span(19., 24.), 21.)
        grid = Row(adjacency_relations=(row,))
        line = Row(sequence_connection_constraint=None, reference_trace_px=50.)
        left = Row(observation_id=a, full_position_interval_px=Span(80., 85.), line_evidence=line)
        right = Row(observation_id=b, full_position_interval_px=Span(107., 110.), line_evidence=line)
        scan = Row(source_shape=(200, 101), intervals=((Span(4., 86.),), (Span(106., 198.),)),
                   through_stock=(ThroughStockColumns(87, "1"*19),), guard=4)
        local = Row(model_role_positions_px=(4., 95., 108., 198.), role_bindings=(None, left, right, None),
                    calibrated_nominal_grid_fit_state=None)
        proofs = tuple(LocalCoordinateProof(i, key, Span(78., 115.), Span(60., 140.))
                       for i, key in ((1, a), (2, b)))
        def check(items=proofs):
            return stock_prediction_guards(scan, items, local, grid)[0].stock_guard
        self.assertEqual(check(), Span(91., 95.5))
        self.assertIsNone(check(proofs[:1]))
        for item, field, value in (
                (grid, "adjacency_relations", (replace(row, next_start_edge_observation_id=Id("alias")),)),
                (scan, "through_stock", (None,)),
                (scan, "intervals", ((Span(4., 91.),), (Span(106., 198.),))),
                (right, "full_position_interval_px", Span(99., 109.)),
                (local, "calibrated_nominal_grid_fit_state", Row()),
                (line, "reference_trace_px", 51.),
                (line, "sequence_connection_constraint", Row())):
            old = getattr(item, field)
            setattr(item, field, value)
            self.assertIsNone(check(), field)
            setattr(item, field, old)
        self.assertEqual(check(), Span(91., 95.5))

    def test_anchor_alias_prior_binding_or_inferred_role_never_gets_local_receipt(self):
        for item, field, value in (
                (self.state, "phase_anchor_role_indices", (0, 1)),
                (self.state, "phase_anchor_observation_ids", (self.key,)),
                (self.phase.global_lattice_authority, "constraints", (Row(role_index=3, observation_ids=(self.key,)),)),
                (self.inference, "inferred_role_indices", (1,)),
                (self.old, "role_bindings", self.local.role_bindings),
                (self.local, "role_bindings", (None, self.binding, self.binding, None)),
                (self.binding, "use", SequenceBindingUse.PHASE_ANCHOR),
                (self.state, "terminal_limit", Row()),
                (self.state, "optical_compartment_limits", (Row(),))):
            previous = getattr(item, field)
            setattr(item, field, value)
            self.assertFalse(self.proofs(), field)
            setattr(item, field, previous)
        self.assertEqual(len(self.proofs()), 1)
        earlier = Row(template=self.old.template, role_bindings=(None, None, self.binding, None),
                      bound_observation_ids=(self.key,))
        self.history = (self.old, earlier, *self.history[2:])
        self.assertFalse(self.proofs())

    def test_requires_registered_relation_independent_variable_both_direct_facts_and_same_w(self):
        for item, field, value in (
                (self.constraint, "kind", Kind.NATIVE_FRAME_WIDTH),
                (self.constraint, "first_role_index", 0),
                (self.association, "native_variable_observation_ids", ()),
                (self.association, "matches_inputs", lambda p, w: False),
                (self.phase.direct_role_binding_authority, "facts", ()),
                (self.propagation.projection.input_direct_role_authority, "facts", ()),
                (self.inference, "authority_id", "other"),
                (self.width, "matches_placement", lambda fit: False)):
            previous = getattr(item, field)
            setattr(item, field, value)
            self.assertFalse(self.proofs(), field)
            setattr(item, field, previous)
        self.assertEqual(len(self.proofs()), 1)
