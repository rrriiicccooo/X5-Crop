"""Terminal scene evidence may order two existing Review proposals only."""

from dataclasses import dataclass, replace
from types import SimpleNamespace as Record
import unittest

from x5crop.domain import Box, FiniteInterval as Interval, ObservationId, WorkspaceExtent
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryEvidenceState, BoundaryRole
from x5crop.detection.photo_geometry.observation_types import SeparatorMaterialPolarity
from x5crop.detection.photo_geometry.template_model import TemplateSearchReceipt
from x5crop.detection.photo_geometry.template_phase import _prefer_terminal_frame_for_review
from x5crop.detection.photo_geometry.template_phase_model import PhaseFailureKind, PhaseFitResult, PhaseFitStatus
from x5crop.detection.photo_geometry.template_terminal_review import _shared_width, terminal_review_order


def _fixture(reverse=False, both_ends=False):
    offset = 60 if both_ends else 0
    traces = (1, 11, 21)
    query = Record(lane_id="lane", query_id="raw", boundary_axis=BoundaryAxis.X,
                   trace_positions_px=traces, boundary_axis_scale_px_per_mm=Interval(9, 10))
    domain = Record(lane_id=query.lane_id, source_extent=WorkspaceExtent(500+offset, 25),
                    sampling_authority_box=Box(0, 0, 500+offset, 25), width_axis=query.boundary_axis,
                    native_ordinal_roles=None, complete_aperture_roles=None, terminal_padding=None,
                    terminal_stock_protections=(), interior_start_boundaries=())
    template = Record(count=3, direction=-1 if reverse else 1,
                      frame_width_px=Interval(98, 102), pitch_px=Interval(115, 125))
    raw = []

    def transition(x, trace, sign):
        t = Record(transition_id=ObservationId(f"raw:{x}:{trace}"), trace_coordinate_px=trace,
                   query_id=query.query_id, polarity=sign, left_tone_mean=30, right_tone_mean=30+20*sign,
                   gradient_z=8, texture_z=8, physical_position_interval_px=Interval(x-1, x+1))
        raw.append(t)
        return t.transition_id

    def edge(x, sign):
        role = BoundaryRole.START if sign == template.direction else BoundaryRole.END
        return Record(observation_id=ObservationId(f"edge:{x}"), physical_line_region=True,
                      evidence_state=BoundaryEvidenceState.SUPPORT, polarity=sign, qualified_anchor_roles=(role,),
                      effective_full_position_interval_px=Interval(x-1, x+1), trace_coordinates_px=traces,
                      transition_ids=tuple(transition(x, t, sign) for t in traces))

    edges = tuple(edge(x+offset, (-1)**i) for i, x in enumerate((101, 201, 221, 321, 341, 441, 461)))
    for trace in traces:
        transition(391+offset, trace, 1)

    def band(index, regions, right=None):
        return Record(observation_id=ObservationId(f"band:{index}"),
                      evidence_state=BoundaryEvidenceState.SUPPORT, material_polarity=SeparatorMaterialPolarity.DARK,
                      gap_interval_px=Interval(18, 22), material_support_region_count=regions,
                      left_edge_observation_id=edges[index].observation_id,
                      right_edge_observation_id=edges[index+1 if right is None else right].observation_id)

    bands = (band(3, 2), band(5, 3))
    if both_ends:
        edges += (edge(21, -1), edge(41, 1), edge(141, -1))
        bands += (band(7, 3), band(9, 2, right=0))
        for trace in traces:
            transition(91, trace, 1)
    measurement = Record(query=query, transitions=tuple(raw), cross_height_transitions=())
    shared = tuple(Record(observation_id=e.observation_id) for e in edges[:4])

    def fit(bindings, offset):
        model = tuple(Interval(x-2, x+2) for x in (offset, offset+100, offset+120, offset+220, offset+240, offset+340))
        return Record(template=template, role_bindings=bindings[::template.direction],
                      model_full_role_intervals_px=model[::template.direction], adjacency_relations=(),
                      pitch_fit=120, residual_sum_px=3, phase_support_coverage=2)

    return (fit((None, None)+shared, offset-19), fit(shared+(None, None), offset+101),
            domain, edges, bands, (measurement,))


@dataclass(frozen=True)
class _ReviewPair:
    best: object
    runner_up: object
    best_phase_candidate_authority_projection: object
    runner_phase_candidate_authority_projection: object
    receipt: TemplateSearchReceipt
    terminal_frame_review: object = None
    status: PhaseFitStatus = PhaseFitStatus.AMBIGUOUS
    failure_kind: PhaseFailureKind = PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS
    winner_basis: object = None
    accepts_terminal_review = PhaseFitResult.accepts_terminal_review


class TerminalFrameReviewContractTests(unittest.TestCase):
    def test_either_order_and_direction_preserve_both_candidates_and_authorities(self):
        for reverse in (False, True):
            first, second, domain, edges, bands, sets = _fixture(reverse)
            phase_input = Record(source_domain=domain, observations=edges, separator_bands=bands,
                                 sequence_measurement_sets=sets)
            p, q = (Record(eligible=True, outcome="same", retained_direct_constraint_rank=3) for _ in range(2))
            receipt = TemplateSearchReceipt(7, 6, 0, 0, 0, 0, 0, 0, 0, 4, 2)
            for a, b, x, y in ((first, second, p, q), (second, first, q, p)):
                pair = _ReviewPair(a, b, x, y, receipt)
                result = _prefer_terminal_frame_for_review(pair, phase_input)
                self.assertIs(result.best, second)
                self.assertIs(result.runner_up, first)
                self.assertIs(result.best_phase_candidate_authority_projection, q)
                self.assertIs(result.runner_phase_candidate_authority_projection, p)
                self.assertEqual(result.status, PhaseFitStatus.AMBIGUOUS)
                self.assertIsNone(result.winner_basis)
                self.assertGreater(result.receipt.terminal_review_work_bound, 0)
                self.assertGreater(result.receipt.peak_temporary_bytes, 0)
                proof = result.terminal_frame_review
                self.assertEqual(proof.frame_ordinal, 1 if reverse else 3)
                self.assertEqual(proof.shared_width_px, Interval(98, 102))
                self.assertEqual(len(proof.interior_transition_ids), 3)
                with self.assertRaises(ValueError):
                    replace(proof, far_edge_id=proof.near_edge_id)
                self.assertFalse(replace(pair, status=PhaseFitStatus.RESOLVED).accepts_terminal_review)
            q.retained_direct_constraint_rank = 2
            self.assertFalse(pair.accepts_terminal_review)
            with self.assertRaises(ValueError):
                replace(receipt, terminal_review_work_bound=1_000_001)

    def test_fail_closed_for_missing_contradictory_or_borrowed_evidence(self):
        for change in (
            lambda a, b, d, e, bands, m: setattr(m, "transitions", m.transitions[:-1]),
            lambda a, b, d, e, bands, m: setattr(m.transitions[-1], "query_id", "other"),
            lambda a, b, d, e, bands, m: setattr(m.transitions[-1], "texture_z", 0),
            lambda a, b, d, e, bands, m: setattr(m.transitions[-1], "physical_position_interval_px", Interval(341, 343)),
            lambda a, b, d, e, bands, m: setattr(m.transitions[-4], "right_tone_mean", 0),
            lambda a, b, d, e, bands, m: setattr(m.query, "lane_id", "other"),
            lambda a, b, d, e, bands, m: setattr(e[3], "polarity", 1),
            lambda a, b, d, e, bands, m: setattr(e[4], "physical_line_region", None),
            lambda a, b, d, e, bands, m: setattr(bands[1], "material_support_region_count", 2),
            lambda a, b, d, e, bands, m: setattr(e[0], "effective_full_position_interval_px", Interval(71, 74)),
            lambda a, b, d, e, bands, m: setattr(b.template, "pitch_px", Interval(135, 140)),
            lambda a, b, d, e, bands, m: setattr(b, "model_full_role_intervals_px", a.model_full_role_intervals_px),
        ):
            args = _fixture()
            change(*args[:-1], args[-1][0])
            proof, work, _ = terminal_review_order(*args)
            self.assertIsNone(proof)
            self.assertGreater(work, 0)
        a, b, d, edges, bands, sets = _fixture()
        self.assertIsNone(terminal_review_order(a, b, d, edges, bands + bands[:1], sets)[0])
        self.assertIsNone(terminal_review_order(a, b, d, edges, bands + bands[1:], sets)[0])

    def test_two_real_terminal_scenes_cannot_resolve_the_tie(self):
        a, b, domain, edges, bands, sets = _fixture(both_ends=True)
        proof, work, _ = terminal_review_order(a, b, domain, edges, bands, sets)
        self.assertIsNone(proof)
        self.assertGreater(work, 0)
        self.assertEqual(terminal_review_order(a, b, domain, edges, bands[:2], sets)[0].frame_ordinal, 3)
        self.assertEqual(terminal_review_order(a, b, domain, edges, bands[2:], sets)[0].frame_ordinal, 1)

    def test_no_ordering_outside_an_exact_shift_on_the_full_strip(self):
        for change in (
            lambda a, b, d: setattr(a, "residual_sum_px", 4),
            lambda a, b, d: setattr(a, "phase_support_coverage", 1),
            lambda a, b, d: setattr(b, "adjacency_relations", ("contact",)),
            lambda a, b, d: setattr(b, "role_bindings", a.role_bindings),
            lambda a, b, d: setattr(d, "native_ordinal_roles", ("known",)),
            lambda a, b, d: setattr(d, "sampling_authority_box", Box(1, 0, 500, 25)),
        ):
            args = _fixture()
            change(*args[:3])
            self.assertEqual(terminal_review_order(*args), (None, 0, 0))

    def test_common_width_and_variable_advances_must_hold_simultaneously(self):
        def at(x):
            return Record(effective_full_position_interval_px=Interval(x, x))

        def width(frames, direction=1):
            return _shared_width(frames, Interval(98, 102), Interval(115, 125), direction)

        self.assertIsNone(width(((at(10), at(108)), (at(130), at(232)))))
        self.assertIsNone(width(((at(10), None), (None, at(248)), (at(240), at(340)))))
        self.assertEqual(width(((at(10), at(110)), (at(125), None), (at(250), at(350)))), Interval(100, 100))
        self.assertEqual(width(((at(350), at(250)), (None, at(125)), (at(110), at(10))), -1), Interval(100, 100))
