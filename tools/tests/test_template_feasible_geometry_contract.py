from __future__ import annotations

from dataclasses import replace
import unittest
from unittest.mock import patch

import numpy as np
from scipy.optimize import linprog

from x5crop.domain import FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.template_feasible_geometry import (
    _FeasibleSystem, _LinearExpression, _aperture_cross_vertices,
    _interval_pair_vertices, _known_support, _project_pair_vertices, project_format_placement,
)
from x5crop.detection.photo_geometry.template_lattice_authority import (
    assess_global_lattice_authority,
)
from x5crop.detection.photo_geometry.template_model import (
    LatticeParameterFitBasis,
    PhaseLatticeFit,
    PitchFit,
)
from x5crop.detection.photo_geometry.output_model import (
    SequenceProjectionConstraintBasis,
)
from x5crop.detection.photo_geometry.template_nominal_grid_model import (
    CalibratedNominalGridFitState,
)
from x5crop.detection.photo_geometry.template_phase_model import (
    TemplatePhaseInput,
)
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossHeightProjectionBasis,
    CrossLineProjectionBasis,
)
from tools.tests.template_test_support import (
    placement_compose as _compose,
    placement_cross as _cross,
    placement_direction as _direction,
    placement_sequence as _sequence,
    placement_template as _template,
    unavailable_nominal_grid_prior,
)


class TemplateFeasibleGeometryContractTest(unittest.TestCase):
    def test_point_projections_pay_four_extrema_per_slot_and_placement(self) -> None:
        template = _template(5)
        placement = _compose(template, _sequence(template, missing=(2, 3, 4, 5, 6, 7)),
                             _cross(template, direction=_direction()))
        # Three unobserved frames share W. The outer two use direct domains.
        for _ in range(2):
            with patch("x5crop.detection.photo_geometry.template_feasible_geometry.linprog",
                       wraps=linprog) as solve:
                projection = project_format_placement(placement)
            self.assertEqual(solve.call_count, 3 * 4)
            self.assertEqual(projection.extreme_evaluation_count, solve.call_count + 3 * 12)
            for index, states in enumerate(projection.frame_states):
                self.assertEqual({(s.sequence_start_px, s.sequence_end_px) for s in states},
                                 {(100.0 + 120.0 * index, 200.0 + 120.0 * index)})

    def test_repeated_support_directions_are_local_to_one_projection(self) -> None:
        first = _LinearExpression(np.asarray((1.0, 0.0)), 0.0)
        second = _LinearExpression(np.asarray((0.0, 1.0)), 0.0)
        for offset in (0.0, 100.0):
            system = _FeasibleSystem(
                ((offset, offset + 2.0), (3.0, 4.0)),
                (np.empty((0, 2)), np.empty(0)),
            )
            with patch("x5crop.detection.photo_geometry.template_feasible_geometry.linprog",
                       wraps=linprog) as solve, patch(
                           "x5crop.detection.photo_geometry.template_feasible_geometry._MAX_SUPPORT_EVALUATIONS", 8):
                vertices, evaluations = _project_pair_vertices(system, first, second)
            self.assertEqual(set(vertices), {
                (offset, 3.0), (offset + 2.0, 3.0), (offset + 2.0, 4.0), (offset, 4.0),
            })
            self.assertEqual(evaluations, solve.call_count)
            self.assertLess(evaluations, 8)
            self.assertGreaterEqual(evaluations, 4)

    def test_full_vertex_required_for_combined_directions(self) -> None:
        same = (4., 7.)
        supports = {(1., 0.): same, (0., 1.): same}
        self.assertIs(_known_support(supports, (1., 1.)), same)
        supports[(0., 1.)] = (np.nextafter(4., 3.), 7.)
        self.assertIsNone(_known_support(supports, (1., 1.)))
        supports[(0., 1.)] = (0., 8.)
        supports[(1., 1.)] = same
        self.assertIs(_known_support(supports, (.5, .5)), same)
        self.assertIs(_known_support(supports, (.75, .25)), same)
        self.assertIsNone(_known_support(supports, (.25, .75)))
        self.assertIsNone(_known_support(supports, (1., -1.)))

    def test_oblique_edges_and_reused_width_still_match_full_direction_solves(self) -> None:
        # A sloped face prevents simultaneous coordinate extrema. Each frame
        # has its own origin but the same width objective and constraints.
        system = _FeasibleSystem(((0., 10.), (1., 5.)),
            (np.array(((2., 1.), (-1., -1.))), np.array((15., -4.))))
        memo = {}
        for origin in (0., 20.):
            a = _LinearExpression(np.array((1., 0.)), origin)
            b = _LinearExpression(np.array((1., 1.)), origin)
            with patch("x5crop.detection.photo_geometry.template_feasible_geometry._known_support", return_value=None):
                expected, original_count = _project_pair_vertices(system, a, b)
            with patch("x5crop.detection.photo_geometry.template_feasible_geometry.linprog",
                       wraps=linprog) as solve:
                actual, calls = _project_pair_vertices(system, a, b, width_solutions=memo)
            self.assertEqual(actual, expected)
            self.assertEqual(calls, solve.call_count)
            self.assertLess(calls, original_count)
        self.assertTrue(memo)

    def test_native_interval_pair_matches_joint_linear_constraints(self) -> None:
        for first, second, span in (
            ((0.0, 20.0), (245.0, 250.0), (240.0, 240.0)),
            ((0.0, 20.0), (230.0, 260.0), (235.0, 245.0)),
            ((10.0, 10.0), (250.0, 250.0), (240.0, 240.0)),
            ((1e6, 1e6 + 2.0), (1e6 + 240.0, 1e6 + 243.0), (240.0, 241.0)),
            ((0.0, 1.0), (250.0, 251.0), (240.0, 240.0)),
        ):
            for direction in (-1, 1):
                signed_second = second if direction == 1 else (-second[1], -second[0])
                signed_first = first if direction == 1 else (-first[1], -first[0])
                vertices, evaluations = _interval_pair_vertices(
                    FiniteInterval(*signed_first), FiniteInterval(*signed_second),
                    FiniteInterval(*span), direction,
                )
                self.assertEqual(evaluations, 12)
                for objective in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, 1)):
                    oracle = linprog(
                        objective, A_ub=((-direction, direction), (direction, -direction)),
                        b_ub=(span[1], -span[0]), bounds=(signed_first, signed_second), method="highs",
                    )
                    self.assertEqual(bool(vertices), oracle.success)
                    if vertices:
                        self.assertAlmostEqual(
                            min(objective[0] * a + objective[1] * b for a, b in vertices),
                            oracle.fun, places=7,
                        )

    def test_near_degenerate_direct_vertices_keep_native_representatives(self) -> None:
        vertices, _ = _interval_pair_vertices(
            FiniteInterval(0.0, 3e-8), FiniteInterval(239.99999988, 249.99999988),
            FiniteInterval(239.99999994, 239.99999995), 1,
        )
        self.assertIn((3e-8, 239.99999988), vertices)

    def test_aperture_projection_uses_the_native_interval_geometry(self) -> None:
        template = _template(1)
        placement = _compose(template, _sequence(template), _cross(template, direction=_direction()))
        with patch("x5crop.detection.photo_geometry.template_feasible_geometry.linprog",
                   side_effect=AssertionError("simple aperture must not run LP")):
            vertices, evaluations = _aperture_cross_vertices(placement)
        self.assertTrue(vertices)
        self.assertEqual(evaluations, 12)

    @staticmethod
    def _sequence_interval(projection, frame_index: int, edge: int) -> FiniteInterval:
        field = ("sequence_start_px", "sequence_end_px")[edge]
        values = tuple(getattr(state, field) for state in projection.frame_states[frame_index])
        return FiniteInterval(min(values), max(values))

    @staticmethod
    def _cross_interval(projection, edge: int) -> FiniteInterval:
        field = ("top_at_lane_reference_px", "bottom_at_lane_reference_px")[edge]
        values = tuple(getattr(state, field) for state in projection.frame_states[0])
        return FiniteInterval(min(values), max(values))

    def test_phase_and_pitch_extremes_remain_correlated(self) -> None:
        template = _template(2)
        sequence = _sequence(template)
        sequence = replace(
            sequence,
            phase_lattice_fit=PhaseLatticeFit(
                authority=template.phase_lattice_authority,
                cycle_phase_interval_px=FiniteInterval(95.0, 105.0),
                canonical_cycle_phase_px=100.0,
                integer_slot_offset=0,
                canonical_period_px=120.0,
                absolute_phase_interval_px=FiniteInterval(95.0, 105.0),
                canonical_absolute_phase_px=100.0,
                direction=1,
            ),
            pitch_fit=PitchFit(
                frame_width_px=FiniteInterval.exact(100.0),
                gap_interval_px=FiniteInterval(15.0, 25.0),
                pitch_interval_px=FiniteInterval(115.0, 125.0),
                canonical_frame_width_px=100.0,
                canonical_pitch_px=120.0,
                observation_ids=sequence.pitch_fit.observation_ids,
            ),
            model_role_intervals_px=(
                FiniteInterval(95.0, 105.0),
                FiniteInterval(195.0, 205.0),
                FiniteInterval.exact(220.0),
                FiniteInterval.exact(320.0),
            ),
            model_full_role_intervals_px=(
                FiniteInterval(95.0, 105.0),
                FiniteInterval(195.0, 205.0),
                FiniteInterval.exact(220.0),
                FiniteInterval.exact(320.0),
            ),
        )
        placement = _compose(
            template,
            sequence,
            _cross(template, direction=_direction()),
        )
        projection = project_format_placement(placement)
        self.assertEqual(
            self._sequence_interval(projection, 1, 0),
            FiniteInterval.exact(220.0),
        )
        self.assertEqual(
            self._sequence_interval(projection, 1, 1),
            FiniteInterval.exact(320.0),
        )
        self.assertLessEqual(projection.extreme_evaluation_count, 64 * 3)
        self.assertNotIn(
            (215.0, 315.0),
            {
                (state.sequence_start_px, state.sequence_end_px)
                for state in projection.frame_states[1]
            },
        )

    def test_global_lattice_constraints_narrow_one_unobserved_frame(self) -> None:
        template = replace(
            _template(3),
            frame_width_px=PositiveInterval(90.0, 110.0),
            pitch_px=PositiveInterval(110.0, 130.0),
        )
        sequence = _sequence(template, missing=(2, 3, 5))
        model_intervals = tuple(
            FiniteInterval(position - 50.0, position + 50.0)
            for position in sequence.model_role_positions_px
        )
        sequence = replace(
            sequence,
            phase_lattice_fit=replace(
                sequence.phase_lattice_fit,
                cycle_phase_interval_px=FiniteInterval(90.0, 110.0),
                absolute_phase_interval_px=FiniteInterval(90.0, 110.0),
            ),
            pitch_fit=replace(
                sequence.pitch_fit,
                frame_width_px=PositiveInterval(90.0, 110.0),
                gap_interval_px=FiniteInterval(0.0, 40.0),
                pitch_interval_px=FiniteInterval(110.0, 130.0),
            ),
            model_role_intervals_px=model_intervals,
            model_full_role_intervals_px=model_intervals,
        )
        authority = assess_global_lattice_authority(
            sequence,
            TemplatePhaseInput(
                observations=(),
                separator_bands=(),
                template=template,
                calibrated_nominal_grid_prior=(
                    unavailable_nominal_grid_prior(template)
                ),
                scale_px_per_mm=None,
                holder_span_px=None,
                phase_authority_px=None,
            ),
        )

        broad = project_format_placement(
            _compose(
                template,
                sequence,
                _cross(template, direction=_direction()),
            )
        )
        constrained = project_format_placement(
            _compose(
                template,
                sequence,
                _cross(template, direction=_direction()),
                global_lattice_authority=authority,
            )
        )

        self.assertEqual(
            broad.sequence_constraint_basis,
            SequenceProjectionConstraintBasis.MODEL_INTERVALS,
        )
        self.assertEqual(broad.global_lattice_constraint_ids, ())
        self.assertEqual(
            constrained.sequence_constraint_basis,
            SequenceProjectionConstraintBasis.GLOBAL_LATTICE_AUTHORITY,
        )
        self.assertEqual(
            constrained.global_lattice_constraint_ids,
            tuple(item.constraint_id for item in authority.constraints),
        )
        self.assertGreater(
            self._sequence_interval(broad, 1, 0).width,
            0.0,
        )
        self.assertEqual(
            self._sequence_interval(constrained, 1, 0),
            FiniteInterval.exact(220.0),
        )
        self.assertEqual(
            self._sequence_interval(constrained, 1, 1),
            FiniteInterval.exact(320.0),
        )

    def test_stale_global_lattice_authority_is_rejected(self) -> None:
        template = _template(2)
        sequence = _sequence(template)
        authority = assess_global_lattice_authority(
            sequence,
            TemplatePhaseInput(
                observations=(),
                separator_bands=(),
                template=template,
                calibrated_nominal_grid_prior=(
                    unavailable_nominal_grid_prior(template)
                ),
                scale_px_per_mm=None,
                holder_span_px=None,
                phase_authority_px=None,
            ),
        )
        bindings = list(sequence.role_bindings)
        assert bindings[0] is not None
        bindings[0] = replace(
            bindings[0],
            observation_id=ObservationId("sequence:changed"),
            evidence_group_id=ObservationId("sequence:changed"),
        )
        stale = replace(sequence, role_bindings=tuple(bindings))

        with self.assertRaisesRegex(
            ValueError,
            "identity or authority is inconsistent",
        ):
            _compose(
                template,
                stale,
                _cross(template, direction=_direction()),
                global_lattice_authority=authority,
            )

    def test_one_direct_side_projects_only_calibrated_width_states(self) -> None:
        template = replace(
            _template(1),
            frame_width_px=FiniteInterval(96.0, 104.0),
        )
        sequence = _sequence(template, missing=(1,))
        sequence = replace(
            sequence,
            pitch_fit=replace(
                sequence.pitch_fit,
                frame_width_px=FiniteInterval(99.0, 101.0),
                canonical_frame_width_px=100.5,
            ),
        )
        placement = _compose(
            template,
            sequence,
            _cross(template, direction=_direction()),
        )

        projection = project_format_placement(placement)

        self.assertEqual(
            self._sequence_interval(projection, 0, 0),
            FiniteInterval.exact(100.0),
        )
        self.assertEqual(
            self._sequence_interval(projection, 0, 1),
            FiniteInterval(199.0, 201.0),
        )

    def test_nominal_width_and_pitch_retain_one_shared_source_scale(self) -> None:
        original = _template(2)
        template = replace(
            original,
            frame_width_px=FiniteInterval(50.0, 150.0),
            pitch_px=FiniteInterval(60.0, 180.0),
            nominal_gap_px=FiniteInterval(10.0, 30.0),
            phase_lattice_authority=(
                original.phase_lattice_authority.with_period(
                    FiniteInterval(60.0, 180.0)
                )
            ),
        )
        sequence = _sequence(template, missing=(1, 2, 3))
        sequence = replace(
            sequence,
            lattice_parameter_fit_basis=(
                LatticeParameterFitBasis.CALIBRATED_NOMINAL_GRID
            ),
            calibrated_nominal_grid_fit_state=(
                CalibratedNominalGridFitState(
                    prior_id="nominal-grid:correlated",
                    scale_px_per_mm=PositiveInterval(1.0, 3.0),
                    frame_width_mm=FiniteInterval.exact(50.0),
                    pitch_mm=FiniteInterval.exact(60.0),
                    canonical_scale_px_per_mm=2.0,
                    phase_anchor_role_indices=(0,),
                    phase_anchor_observation_ids=(ObservationId("sequence:0"),),
                    retained_direct_constraint_rank=1,
                )
            ),
            model_role_intervals_px=(
                FiniteInterval.exact(100.0),
                FiniteInterval(150.0, 250.0),
                FiniteInterval(160.0, 280.0),
                FiniteInterval(210.0, 430.0),
            ),
            model_full_role_intervals_px=(
                FiniteInterval.exact(100.0),
                FiniteInterval(150.0, 250.0),
                FiniteInterval(160.0, 280.0),
                FiniteInterval(210.0, 430.0),
            ),
        )
        placement = _compose(
            template,
            sequence,
            _cross(template, direction=_direction()),
        )

        projection = project_format_placement(placement)

        for state in projection.frame_states[1]:
            scale = (state.sequence_start_px - 100.0) / 60.0
            self.assertAlmostEqual(
                state.sequence_end_px - state.sequence_start_px,
                50.0 * scale,
            )
        self.assertNotIn(
            (160.0, 310.0),
            {
                (state.sequence_start_px, state.sequence_end_px)
                for state in projection.frame_states[1]
            },
        )

    def test_nominal_native_anchors_bound_an_unobserved_frame(self) -> None:
        template = replace(
            _template(3),
            frame_width_px=PositiveInterval(90.0, 110.0),
            pitch_px=PositiveInterval(110.0, 130.0),
        )
        sequence = _sequence(template, missing=(1, 2, 3, 5))
        bindings = tuple(
            None if binding is None else replace(
                binding,
                full_position_interval_px=FiniteInterval(
                    binding.canonical_position_px - 1.0,
                    binding.canonical_position_px + 1.0,
                ),
            )
            for binding in sequence.role_bindings
        )
        intervals = tuple(
            FiniteInterval(position - 50.0, position + 50.0)
            for position in sequence.model_role_positions_px
        )
        sequence = replace(
            sequence,
            phase_lattice_fit=replace(
                sequence.phase_lattice_fit,
                cycle_phase_interval_px=FiniteInterval(95.0, 105.0),
                absolute_phase_interval_px=FiniteInterval(95.0, 105.0),
            ),
            role_bindings=bindings,
            lattice_parameter_fit_basis=LatticeParameterFitBasis.CALIBRATED_NOMINAL_GRID,
            calibrated_nominal_grid_fit_state=CalibratedNominalGridFitState(
                prior_id="nominal-grid:two-native-anchors",
                scale_px_per_mm=PositiveInterval(1.8, 2.2),
                frame_width_mm=FiniteInterval.exact(50.0),
                pitch_mm=FiniteInterval.exact(60.0),
                canonical_scale_px_per_mm=2.0,
                phase_anchor_role_indices=(0, 4),
                phase_anchor_observation_ids=(
                    ObservationId("sequence:0"), ObservationId("sequence:4"),
                ),
                retained_direct_constraint_rank=2,
            ),
            model_role_intervals_px=intervals,
            model_full_role_intervals_px=intervals,
        )
        placement = _compose(template, sequence, _cross(template, direction=_direction()))

        projection = project_format_placement(placement)

        # The middle START is the average of the two native START anchors.
        # Their complete intervals must constrain the same phase/pitch state;
        # model/native marginal hulls alone admit impossible combinations.
        self.assertEqual(
            self._sequence_interval(projection, 1, 0),
            FiniteInterval(219.0, 221.0),
        )
        self.assertEqual(placement.sequence_fit.role_bindings, bindings)
        self.assertIsNone(placement.global_lattice_authority)
        self.assertEqual(projection.global_lattice_constraint_ids, ())

    def test_fixed_height_keeps_top_and_bottom_correlated(self) -> None:
        template = _template(1)
        cross = replace(
            _cross(template, direction=_direction()),
            top_canonical_px=7.5,
            bottom_canonical_px=247.5,
            top_fit_interval_px=FiniteInterval.exact(7.5),
            bottom_fit_interval_px=FiniteInterval.exact(247.5),
            top_full_interval_px=FiniteInterval(0.0, 20.0),
            bottom_full_interval_px=FiniteInterval(245.0, 250.0),
        )
        placement = _compose(template, _sequence(template), cross)
        projection = project_format_placement(placement)
        self.assertEqual(
            self._cross_interval(projection, 0),
            FiniteInterval(5.0, 10.0),
        )
        self.assertEqual(
            self._cross_interval(projection, 1),
            FiniteInterval(245.0, 250.0),
        )
        self.assertTrue(
            all(
                state.bottom_at_lane_reference_px
                - state.top_at_lane_reference_px
                == 240.0
                for state in projection.frame_states[0]
            )
        )

    def test_retained_review_height_projects_only_canonical_proposal(
        self,
    ) -> None:
        template = _template(1)
        cross = _cross(
            template,
            one_sided=True,
            direction=_direction(),
        )
        inferred = replace(
            cross.inferred_bindings[0],
            coordinate_interval_px=FiniteInterval(240.0, 260.0),
            fit_interval_px=FiniteInterval.exact(250.0),
            full_interval_px=FiniteInterval(240.0, 260.0),
        )
        physical_cross = replace(
            cross,
            fixed_height_px=FiniteInterval(230.0, 250.0),
            bottom_full_interval_px=FiniteInterval(240.0, 260.0),
            inferred_bindings=(inferred,),
        )
        retained_cross = replace(
            physical_cross,
            height_projection_basis=(
                CrossHeightProjectionBasis
                .RETAINED_REVIEW_CANONICAL_HEIGHT
            ),
            line_projection_basis=(
                CrossLineProjectionBasis
                .RETAINED_REVIEW_STATISTICAL_FIT
            ),
        )

        physical = project_format_placement(
            _compose(template, _sequence(template), physical_cross)
        )
        retained = project_format_placement(
            _compose(template, _sequence(template), retained_cross)
        )

        self.assertEqual(
            self._cross_interval(physical, 1),
            FiniteInterval(240.0, 260.0),
        )
        self.assertEqual(
            self._cross_interval(retained, 1),
            FiniteInterval.exact(250.0),
        )

    def test_narrower_joint_constraints_never_widen_projection(self) -> None:
        template = _template(1)
        broad = _compose(
            template,
            _sequence(template),
            replace(
                _cross(template, direction=_direction()),
                top_full_interval_px=FiniteInterval(5.0, 15.0),
                bottom_full_interval_px=FiniteInterval(245.0, 255.0),
            ),
        )
        narrow = replace(
            broad,
            cross_fit=replace(
                broad.cross_fit,
                top_full_interval_px=FiniteInterval(8.0, 12.0),
                bottom_full_interval_px=FiniteInterval(248.0, 252.0),
            ),
        )
        broad_projection = project_format_placement(broad)
        narrow_projection = project_format_placement(narrow)
        self.assertGreaterEqual(
            self._cross_interval(narrow_projection, 0).minimum,
            self._cross_interval(broad_projection, 0).minimum,
        )
        self.assertLessEqual(
            self._cross_interval(narrow_projection, 0).maximum,
            self._cross_interval(broad_projection, 0).maximum,
        )
        self.assertGreaterEqual(
            self._cross_interval(narrow_projection, 1).minimum,
            self._cross_interval(broad_projection, 1).minimum,
        )
        self.assertLessEqual(
            self._cross_interval(narrow_projection, 1).maximum,
            self._cross_interval(broad_projection, 1).maximum,
        )


if __name__ == "__main__":
    unittest.main()
