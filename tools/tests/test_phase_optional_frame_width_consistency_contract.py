"""A seed cannot acquire optional native rows with an impossible Frame width."""

from dataclasses import replace
import unittest

from tools.tests.template_test_support import phase_edge, phase_template
from x5crop.domain import FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_phase_fitting import _match_roles
from x5crop.detection.photo_geometry.template_phase_observations import _facts


def _edge(name, coordinate, role, *, full=None, reference=10.0):
    edge = replace(phase_edge(name, coordinate),
        qualified_anchor_roles=(role,), reference_trace_px=reference,
        canonical_direction_degrees=0.0,
        fit_direction_interval_degrees=FiniteInterval.exact(0.0),
        full_direction_interval_degrees=FiniteInterval.exact(0.0))
    return edge if full is None else replace(edge, full_position_interval_px=full)


def _match(*, required=(), direction=1, end_coordinate=2900.0,
           end_full=None, end_reference=10.0, unknown_line=False):
    observations = (
        _edge('start', 0.0, BoundaryRole.START),
        _edge('end', direction * end_coordinate, BoundaryRole.END,
              full=end_full, reference=end_reference),
    )
    facts = _facts(observations)
    if unknown_line:
        facts = tuple(replace(item, line_evidence=None) if item.observation_id == ObservationId('end')
                      else item for item in facts)
    return _match_roles(facts, phase_template(1).roles, (), phase=0.0,
        width=3000.0, pitch=3200.0, direction=direction, prefixes=(0.0,),
        frame_width=FiniteInterval(2960.0, 3040.0), fit_residual_limit_px=None,
        required_bindings=tuple((index, ObservationId(name)) for index, name in required))


def _identities(matches):
    return tuple((role.role_index, str(anchor.observation_id)) for role, anchor in matches)


class PhaseOptionalFrameWidthConsistencyContractTest(unittest.TestCase):
    def test_required_start_survives_optional_end_outside_full_physical_width(self):
        self.assertEqual(_identities(_match(required=((0, 'start'),))), ((0, 'start'),))

    def test_required_end_survives_optional_start_outside_full_physical_width(self):
        self.assertEqual(_identities(_match(required=((1, 'end'),))), ((1, 'end'),))

    def test_two_optional_rows_do_not_guess_which_side_of_impossible_pair_is_true(self):
        for coordinate in (2900.0, 3100.0):
            with self.subTest(coordinate=coordinate):
                self.assertEqual(_match(end_coordinate=coordinate), ())

    def test_two_required_rows_reject_only_the_incompatible_seed(self):
        self.assertEqual(_match(required=((0, 'start'), (1, 'end'))), ())

    def test_statistical_width_conflict_is_not_a_physical_exclusion(self):
        matches = _match(required=((0, 'start'),), end_full=FiniteInterval(2899.0, 3101.0))
        self.assertEqual(_identities(matches), ((0, 'start'), (1, 'end')))

    def test_reverse_source_direction_preserves_the_same_required_identity(self):
        self.assertEqual(_identities(_match(required=((0, 'start'),), direction=-1)),
                         ((0, 'start'),))

    def test_unknown_or_different_reference_cannot_establish_a_width_conflict(self):
        for kwargs in ({'unknown_line': True}, {'end_reference': 0.0}):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(_identities(_match(required=((0, 'start'),), **kwargs)),
                                 ((0, 'start'), (1, 'end')))

    def test_closed_and_near_touching_full_ranges_keep_the_original_numeric_boundary(self):
        for offset in (0.0, -0.5e-7):
            with self.subTest(offset=offset):
                matches = _match(required=((0, 'start'),), end_coordinate=2959.6 + offset)
                self.assertEqual(_identities(matches), ((0, 'start'), (1, 'end')))

    def test_unrelated_complete_frame_is_preserved(self):
        observations = (
            _edge('start', 0.0, BoundaryRole.START),
            _edge('end', 2900.0, BoundaryRole.END),
            _edge('next-start', 3200.0, BoundaryRole.START),
            _edge('next-end', 6200.0, BoundaryRole.END),
        )
        matches = _match_roles(_facts(observations), phase_template(2).roles, (),
            phase=0.0, width=3000.0, pitch=3200.0, direction=1, prefixes=(0.0, 0.0),
            frame_width=FiniteInterval(2960.0, 3040.0), fit_residual_limit_px=None)
        self.assertEqual(_identities(matches), ((2, 'next-start'), (3, 'next-end')))


if __name__ == '__main__':
    unittest.main()
