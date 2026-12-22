"""A measured leader adds protection only after the ordinary choice failed."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

from tools.tests.output_fixture_support import _lane, _placement
from x5crop.domain import FiniteInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.native_guarded_leader import (
    GuardedLeaderFrame, _measured_hull, protect_guarded_leader, shared_width_domain,
)
from x5crop.detection.photo_geometry.template_current_output import CurrentOutputQualification
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryEvidenceState
from x5crop.detection.photo_geometry.native_leader_review import (
    RegisteredDarkBand, LeaderReviewInput, _corners, leading_sequence, leader_cost, review_leading_sequence,
)
from x5crop.detection.photo_geometry.observation_types import SeparatorBandMeasurementBasis, SeparatorMaterialPolarity
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.template_output import (
    output_footprint_from_template_placement, protect_review_aperture,
)
from x5crop.geometry.convex import convex_hull


def _band(left, right, query, *, split_origin=False):
    rows = []
    for i in range(3):
        for sign, x in ((-1, left), (1, right)):
            rows.append(Record(transition_id=f'{query}-{i}-{sign}', spatial_region_index=i,
                query_id='origin' if split_origin and sign == -1 else query, polarity=sign,
                trace_coordinate_px=10*i+1, contributing_trace_coordinates_px=(10*i, 10*i+1, 10*i+2),
                polarity_support_count=2, physical_position_interval_px=FiniteInterval(x-1, x+1),
                left_texture_mean=1, right_texture_mean=2,
                left_tone_mean=(245 if split_origin else 70) if sign < 0 else 12,
                right_tone_mean=10 if sign < 0 else 90))
    band = Record(measurement_basis=SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                  material_polarity=SeparatorMaterialPolarity.DARK, evidence_state=BoundaryEvidenceState.SUPPORT,
                  material_support_region_count=2, transition_ids=tuple(r.transition_id for r in reversed(rows)))
    return RegisteredDarkBand(band, tuple(reversed(rows)))


class NativeLeaderReviewTest(unittest.TestCase):
    def setUp(self):
        self.template = Record(direction=1, count=3, frame_width_px=FiniteInterval(95, 105),
                               pitch_px=FiniteInterval(115, 125))
        self.origin = _band(3, 21, 'head', split_origin=True)
        self.first = _band(121, 141, 'seam')
        self.second = _band(241, 260, 'next')

    def _path(self, *bands):
        proof = LeaderReviewInput('source', 'origin', 4, len(bands), bands)
        return leading_sequence(proof, self.template)

    def test_measurements_define_order_with_a_split_leader_and_different_pitches(self):
        path = self._path(self.second, self.origin, self.first)
        self.assertEqual(len(path), 3)
        self.assertEqual([r.spatial_region_index for r in path[0][1]], [0, 1, 2])
        for axis in BoundaryAxis:
            corners = tuple(_corners(path[1][0], axis))
            self.assertEqual(len(corners), 12)
            self.assertEqual({p[int(axis == BoundaryAxis.Y)] for p in corners}, {119.5, 122.5})
            self.assertEqual(max(p[int(axis == BoundaryAxis.X)] for p in corners), 22.5)

    def test_missing_or_competing_origin_and_one_reversed_region_block_repositioning(self):
        self.assertFalse(self._path(self.first, self.second))
        self.assertFalse(self._path(self.origin, self.first, _band(122, 142, 'other')))
        self.assertFalse(self._path(self.origin, self.first, _band(4, 19, 'other', split_origin=True)))
        self.first.readings[0].polarity = -1
        self.assertFalse(self._path(self.origin, self.first))

    def test_weak_tone_wrong_query_or_duplicated_spatial_support_is_not_a_second_vote(self):
        for key, value in (('right_tone_mean', 12.5), ('polarity_support_count', 1),
                           ('query_id', 'foreign'), ('contributing_trace_coordinates_px', (0, 1, 2))):
            first = _band(121, 141, 'seam')
            setattr(first.readings[0], key, value)
            self.assertFalse(self._path(self.origin, first))
        self.origin.readings[-1].left_tone_mean = 90
        self.assertFalse(self._path(self.origin, self.first))

    def test_incompatible_common_width_and_same_start_cannot_extend_the_sequence(self):
        self.assertEqual(len(self._path(self.origin, self.first, _band(246, 260, 'other'))), 2)
        self.template.pitch_px = FiniteInterval(120, 120)
        self.template.frame_width_px = FiniteInterval(100, 100)
        # Pitch requires a second start of at least 141. Its own width allows at most 140.
        self.assertEqual(len(self._path(self.origin, _band(122, 141, 'first'),
                                        _band(239, 260, 'second'))), 2)

    def test_original_aperture_fixed_size_and_cross_center_survive_width_balancing(self):
        parent = _placement()
        original = output_footprint_from_template_placement(parent, project_format_placement(parent),
            lane=_lane(), lane_ordinal=1, layout='horizontal')
        x = max(p[0] for p in original.mandatory_source_footprint) + 2
        y = sum(p[1] for p in original.requested_source_footprint) / 4
        updated = protect_review_aperture(parent, original, ((x, y),), balance_width=True)
        self.assertTrue(updated.balanced_review_width)
        self.assertEqual(updated.mandatory_source_footprint,
                         convex_hull((*original.mandatory_source_footprint, (x, y))))
        self.assertEqual(updated.envelope, original.envelope)
        self.assertEqual(updated.fixed_size, original.fixed_size)
        self.assertEqual({p[1] for p in updated.requested_source_footprint},
                         {p[1] for p in original.requested_source_footprint})
        self.assertEqual(updated.geometry_id, original.geometry_id)
        with self.assertRaises(ValueError):
            replace(updated, balanced_review_width='yes')

    def test_preflight_refuses_before_visiting_bands(self):
        class Unread:
            def __len__(self):
                return 2

        outputs = (Record(mandatory_source_footprint=()),) * 2
        proposal = Record(placement_id='primary', output_footprints=outputs)
        parent = Record(placement_id='primary', output_slot_count=2, cross_fit=_placement().cross_fit,
                        sequence_fit=Record(template=self.template))
        prepared = Record(raw_material_bands=Unread(), phase_input=Record(sequence_measurement_sets=Unread()))
        units, peak, _ = leader_cost(2, 2, outputs)
        for remaining, available in ((units-1, peak), (units, peak-1)):
            work = Record(work_units=0, maximum_work_units=remaining, maximum_temporary_bytes=available,
                          retained_byte_bound=0, inferred_rim_work_bound=0)
            qualification = Record(work=work, evidence=None, scanner_stock_attempt=None)
            self.assertEqual(review_leading_sequence(qualification, proposal, parent, prepared, None, None, 'source'),
                             (qualification, proposal))


class GuardedLeaderTest(unittest.TestCase):
    @staticmethod
    def _frame(start, end):
        return GuardedLeaderFrame(FiniteInterval.exact(start), FiniteInterval.exact(end),
            FiniteInterval(start + 2, end - 2), FiniteInterval(15, 70), FiniteInterval(start - 4, end + 4))

    def test_one_width_survives_distinct_advances_and_all_actual_scenes(self):
        frames = (self._frame(50, 150), self._frame(190, 290), self._frame(305, 405))
        width, pitch = FiniteInterval(95, 105), FiniteInterval(110, 141)
        self.assertEqual(shared_width_domain(frames, width, pitch), FiniteInterval.exact(100))
        self.assertIsNone(shared_width_domain(frames, width, FiniteInterval(116, 141)))
        self.assertIsNone(shared_width_domain((*frames[:2], self._frame(305, 406)), width, pitch))
        for bad in (replace(frames[1], scene=FiniteInterval(180, 275)),
                    replace(frames[1], protection=FiniteInterval(185, 289))):
            self.assertIsNone(shared_width_domain((frames[0], bad, frames[2]), width, pitch))

    def test_prior_coordinates_survive_and_only_inferred_grid_prefix_can_be_bounded(self):
        frame = self._frame(50, 150)
        for axis in BoundaryAxis:
            k = int(axis == BoundaryAxis.Y)
            def orient(x, y):
                return (y, x) if k else (x, y)

            prior = convex_hull(tuple(orient(x, y) for x, y in ((3, 1), (127, 5), (130, 75), (6, 89))))
            nominal = convex_hull(tuple(orient(x, y) for x, y in ((38, 8), (119, 8), (119, 72), (38, 72))))
            output = Record(mandatory_source_footprint=prior, envelope=Record(canonical_source_footprint=nominal),
                lane_id='lane', lane_ordinal=1, width_axis=axis, source_extent=WorkspaceExtent(200, 200))
            direct = _measured_hull(output, frame, k, grid_only=False, minimum_start=27.)
            inferred = _measured_hull(output, frame, k, grid_only=True, minimum_start=27.)
            for hull, minimum in ((direct, 3), (inferred, 27)):
                self.assertEqual(min(point[k] for point in hull), minimum)
                self.assertEqual(max(point[k] for point in hull), 154)
                self.assertEqual((min(p[1-k] for p in hull), max(p[1-k] for p in hull)), (1, 89))
                self.assertEqual(convex_hull((*hull, *nominal)), hull)
            self.assertEqual(convex_hull((*direct, *prior)), direct)
            self.assertEqual(output.mandatory_source_footprint, prior)

    def test_foreign_leader_or_any_first_role_cannot_override_the_fit(self):
        fit = Record(template=Record(direction=1), calibrated_nominal_grid_fit_state=object(),
                     adjacency_relations=(), role_bindings=(None, object()))
        parent = Record(sequence_fit=fit, width_axis=BoundaryAxis.Y, lane_id='lane')
        leader = Record(source_id='scan', lane_id='lane', width_axis=BoundaryAxis.Y, frames=(self._frame(50, 150),))
        self.assertIsNone(protect_guarded_leader(parent, (object(),), leader, 'scan'))
        fit.role_bindings = (None, None)
        self.assertIsNone(protect_guarded_leader(parent, (object(),), leader, 'other'))

    def test_complete_phase_replay_only_charges_already_retained_parents(self):
        receipt = Record(inferred_rim_review=None, leader_review=None, long_window_review=None,
                         work=Record(retained_byte_bound=4096))
        before = CurrentOutputQualification.pre_complete_phase_retained_byte_bound.fget
        self.assertEqual(before(receipt), 4096)
        receipt.inferred_rim_review = object()
        self.assertEqual(before(receipt), 0)
        receipt.inferred_rim_review = None
        receipt.leader_review = object()
        self.assertEqual(before(receipt), 0)
        receipt.leader_review = None
        receipt.long_window_review = object()
        self.assertEqual(before(receipt), 0)
