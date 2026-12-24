"""Per-corner checks on actual exported cell boundaries, independent of crop proposals."""

import json
import unittest

from tools.regression.gold_composition import photo_composition, summarize_composition


def _line(name, a, b):
    return {"line_id": name, "points_raw": [a, b], "review_basis": "directly_visible"}


def _fixture(*left_edges):
    slots, frames, pool, boxes = [], [], [], []
    for i, left in enumerate(left_edges, 1):
        if left is None:
            slots.append(dict(ordinal=i, slot_kind="blank_exposure", reference_geometry={"kind": "not_applicable"}))
            boxes.append(dict(left=0, top=0, right=10, bottom=10))
            continue
        right = left + 100
        a, b = f"start{i}", f"end{i}"
        pool.extend((_line(a, [left, 0], [left, 199]), _line(b, [right, 0], [right, 199])))
        slots.append(dict(ordinal=i, slot_kind="image", reference_geometry={
            "kind": "boundary_pair", "start_boundary_id": a, "end_boundary_id": b}))
        frames.append(dict(frame_index=i, polygon_source_pixel_center_coordinates=[
            [left, 49.5], [right, 49.5], [right, 149.5], [left, 149.5]]))
        boxes.append(dict(left=int(left-2.5), top=47, right=int(right+3.5), bottom=153))
    record = {"confirmed_geometry": {"slots": slots, "frames": frames, "boundary_pool": pool,
        "shared_edges": [_line("low", [0, 49.5], [256, 49.5]), _line("high", [0, 149.5], [256, 149.5])]}}
    extent = dict(width=400, height=200)
    final = dict(frame_export_performed=True, official_tiff_count=len(slots), final_boxes=boxes,
                 output_footprints=[{"sampling_authority_box": dict(left=0, top=0, right=400, bottom=200)}
                                    for _ in slots],
                 deskew_assessment={"transform": dict(source_extent=extent, output_extent=extent,
                     matrix=[[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]])})
    return record, {"decision": {"status": "approved_auto"}, "output": {"finalization": final}}


class GoldCompositionTest(unittest.TestCase):
    def test_exact_three_percent_and_one_wide_side_with_identical_area(self):
        record, report = _fixture(49.5)
        row, = photo_composition(record, report)
        self.assertTrue(row["four_sides_within_target"])
        self.assertTrue(row["area_equivalent_within_target"])
        self.assertAlmostEqual(row["photo_area_fraction"], 10000/106**2)
        self.assertEqual(row["sides"]["cross_low"]["mean_px"], 3.)
        self.assertIsNone(row["neighbors"])
        report["output"]["finalization"]["final_boxes"][0].update(left=46, right=152)
        shifted, = photo_composition(record, report)
        self.assertEqual(shifted["outside_target_reasons"], ["sequence_start"])
        self.assertFalse(shifted["four_sides_within_target"])
        self.assertTrue(shifted["area_equivalent_within_target"])
        self.assertEqual(shifted["imbalance"]["sequence"]["px"], 2.)

    def test_rotation_of_raw_coordinates_is_applied_exactly_once_before_deskew(self):
        record, report = _fixture(49.5)
        record["confirmed_geometry"]["coordinate_system"] = {"orientation_mapping": {
            "raw_to_canonical": [[0, 1, 0], [-1, 0, 399], [0, 0, 1]]}}
        final = report["output"]["finalization"]
        final["deskew_assessment"]["transform"].update(
            source_extent=dict(width=200, height=400), output_extent=dict(width=210, height=410),
            matrix=[[1., 0., 4.], [0., 1., 5.], [0., 0., 1.]])
        final["output_footprints"][0]["sampling_authority_box"].update(right=200, bottom=400)
        final["final_boxes"] = [dict(left=51, right=157, top=252, bottom=358)]
        row, = photo_composition(record, report)
        self.assertTrue(row["four_sides_within_target"])
        self.assertEqual(row["sides"]["sequence_start"]["tiff_side"], "bottom")
        self.assertEqual(row["sides"]["cross_high"]["tiff_side"], "right")
        self.assertEqual(row["sides"]["sequence_end"]["minimum_px"], 3.)
        # Tilt in the final raster makes a corner too wide although the mean remains on target.
        final["deskew_assessment"]["transform"]["matrix"][0] = [1., .01, 1.005]
        tilted, = photo_composition(record, report)
        self.assertAlmostEqual(tilted["sides"]["cross_low"]["mean_px"], 3.)
        self.assertAlmostEqual(tilted["sides"]["cross_low"]["maximum_px"], 3.5)
        self.assertFalse(tilted["four_sides_within_target"])

    def test_even_a_fractional_cut_is_not_a_tight_success(self):
        record, report = _fixture(49.25)
        report["output"]["finalization"]["final_boxes"][0].update(left=50, right=151)
        row, = photo_composition(record, report)
        self.assertEqual(row["sides"]["sequence_start"]["minimum_px"], -.25)
        self.assertFalse(row["four_sides_within_target"])
        self.assertFalse(row["area_equivalent_within_target"])
        self.assertIn("cropped", row["outside_target_reasons"])

    def test_neighbor_area_respects_actual_authority_and_subtracts_inherent_overlap(self):
        record, report = _fixture(49.5, 147.5)
        final = report["output"]["finalization"]
        final["final_boxes"][0]["right"] = 156
        first, _ = photo_composition(record, report)
        self.assertAlmostEqual(first["neighbors"]["area_px2"], 800.)
        self.assertAlmostEqual(first["neighbors"]["intrinsic_overlap_px2"], 200.)
        self.assertAlmostEqual(first["neighbors"]["extra_fraction"], 600./(109*106))
        final["output_footprints"][0]["sampling_authority_box"]["right"] = 153
        bounded, _ = photo_composition(record, report)
        self.assertAlmostEqual(bounded["neighbors"]["area_px2"], 450.)
        self.assertAlmostEqual(bounded["neighbors"]["extra_area_px2"], 250.)
        # An edge touching the next photo has no positive area in common.
        first, _ = photo_composition(*_fixture(49.5, 152.5))
        self.assertEqual(first["neighbors"]["area_px2"], 0.)

    def test_blanks_and_unobservable_faces_keep_their_slots_and_do_not_inflate_coverage(self):
        record, report = _fixture(None, 49.5, 151.5, 259.5)
        gold = record["confirmed_geometry"]
        gold["boundary_pool"][3]["review_basis"] = "human_width_estimate"
        gold["slots"][3]["slot_kind"] = "source_truncated"
        rows = photo_composition(record, report)
        self.assertEqual([row["frame_index"] for row in rows], [1, 2, 3, 4])
        self.assertEqual(rows[1]["boundary_ids"], ["start2", "end2"])
        self.assertIsNone(rows[1]["neighbors"])
        self.assertTrue(rows[1]["four_sides_within_target"])
        summary = summarize_composition([dict(sample_id="one", source_sha256="same", cohort_role="nominal",
                                              photo_composition=rows)])
        json.dumps(summary, allow_nan=False)
        self.assertEqual(summary["measurable_photo_count"], 1)
        self.assertAlmostEqual(summary["outside_photo_area_sum_px2"], 106**2 - 100**2)
        self.assertAlmostEqual(summary["widest_side_mean_ratio"]["maximum"], .03)
        self.assertAlmostEqual(summary["widest_side_endpoint_ratio"]["p90"], .03)
        self.assertEqual(summary["tiff_imbalance_ratio"]["horizontal"]["p50"], 0.)
        self.assertEqual(summary["tiff_imbalance_ratio"]["vertical"]["p50"], 0.)
        self.assertEqual(summary["neighbor_comparable_count"], 0)
        self.assertEqual(summary["unavailable_reasons"],
                         {"blank_exposure": 1, "non_direct_edges": 1, "source_truncated": 1})
        report["decision"]["status"] = "needs_review"
        self.assertEqual(photo_composition(record, report), [])
        self.assertEqual(summarize_composition([])["output_slot_count"], 0)
