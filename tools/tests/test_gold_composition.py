"""Per-corner checks on actual exported cell boundaries, independent of crop proposals."""

import json
import unittest

from tools.regression.gold_composition import composition_by_format, photo_composition, summarize_composition


def _line(name, a, b):
    return {"line_id": name, "points_raw": [a, b], "review_basis": "directly_visible"}


def _rectangle(a, b, top=49.5, bottom=149.5):
    return [[a, top], [b, top], [b, bottom], [a, bottom]]


def _member(name, protected, possible=None):
    return dict(geometry_id=name, mandatory_source_footprint=protected,
                envelope=dict(feasible_source_footprint=possible or protected))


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
    originals = [_member(str(i), _rectangle(a, a+100) if a is not None else _rectangle(0, 10))
                 for i, a in enumerate(left_edges)]
    final = dict(frame_export_performed=True, official_tiff_count=len(slots), final_boxes=boxes,
                 output_footprints=[dict(sampling_authority_box=dict(left=0, top=0, right=400, bottom=200),
                    geometry_id=m["geometry_id"], member_budgets=[dict(geometry_id=m["geometry_id"])],
                    fixed_size=dict(frame_width_px=100., frame_height_px=100.), width_axis="x",
                    guard=dict(length=None, cross=None), source_extent=extent,
                    required_source_footprint=m["mandatory_source_footprint"],
                    mandatory_source_footprint=m["mandatory_source_footprint"]) for m in originals],
                 deskew_assessment={"transform": dict(source_extent=extent, output_extent=extent,
                     matrix=[[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]])})
    return record, {"decision": {"status": "approved_auto"}, "output": {"finalization": final},
                    "photo_geometry": {"lanes": [{"output_footprints": originals}]}}


class GoldCompositionTest(unittest.TestCase):
    def test_insufficient_minimum_envelope_is_separate_from_delivery_and_guard(self):
        record, report = _fixture(49.5)
        photo, = report['output']['finalization']['output_footprints']
        photo['mandatory_source_footprint'] = _rectangle(58., 147., 50., 150.)
        photo['guard']['length'] = dict(minimum=49., maximum=148.)
        photo['required_source_footprint'] = _rectangle(46.5, 152.5, 46.5, 152.5)
        row, = photo_composition(record, report)
        axis = row['source_target']['length']['source_clearance_px']
        self.assertEqual(axis['mandatory'], {'low': -8.5, 'high': -2.5})
        self.assertEqual(axis['protected'], {'low': .5, 'high': -1.5})
        self.assertEqual(axis['delivered'], {'low': 3., 'high': 3.})
        result = summarize_composition([dict(photo_composition=[row], source_sha256='a')])['source_target']
        self.assertEqual(result['mandatory_maximum_shortfall_px'], 8.5)
        self.assertEqual(result['protected_shortfall_photo_count'], 1)
        self.assertEqual(result['delivered_shortfall_photo_count'], 0)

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
        photo = final["output_footprints"][0]
        photo.update(width_axis="y", source_extent=dict(width=200, height=400),
                     required_source_footprint=_rectangle(46.5, 152.5, 246.5, 352.5),
                     mandatory_source_footprint=_rectangle(49.5, 149.5, 249.5, 349.5))
        report["photo_geometry"]["lanes"][0]["output_footprints"][0] = _member("0", photo["mandatory_source_footprint"])
        final["final_boxes"] = [dict(left=51, right=157, top=252, bottom=358)]
        row, = photo_composition(record, report)
        self.assertTrue(row["four_sides_within_target"])
        self.assertEqual(row["sides"]["sequence_start"]["tiff_side"], "bottom")
        self.assertEqual(row["sides"]["cross_high"]["tiff_side"], "right")
        self.assertEqual(row["sides"]["sequence_end"]["minimum_px"], 3.)
        self.assertEqual(row["source_target"]["length"]["source_px"], 400)
        self.assertEqual(row["source_target"]["cross"]["source_px"], 200)
        self.assertTrue(row["source_target"]["length"]["model_contains_reference"])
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

    def test_short_scan_and_optional_narrower_target_are_distinct_from_final_pixel_quality(self):
        record, report = _fixture(49.5)
        photo = report["output"]["finalization"]["output_footprints"][0]
        photo["fixed_size"]["frame_height_px"] = 190.
        photo["mandatory_source_footprint"] = _rectangle(49.5, 149.5, -12., 215.)
        row, = photo_composition(record, report)
        cross = row["source_target"]["cross"]
        self.assertEqual(cross["protected_px"], 200.)
        self.assertTrue(cross["target_exceeds_source"])
        self.assertFalse(cross["reference_exact"])
        self.assertFalse(cross["protected_exact"])
        self.assertTrue(cross["protected_within_target"])
        self.assertIsNone(cross["limiting_protection"])
        self.assertTrue(row["four_sides_within_target"])

    def test_single_member_combined_members_guards_and_model_misses_are_separate(self):
        record, report = _fixture(49.5)
        photo = report["output"]["finalization"]["output_footprints"][0]
        original = report["photo_geometry"]["lanes"][0]["output_footprints"][0]
        left, right = _rectangle(43.5, 149.5), _rectangle(49.5, 155.5)
        full, model = _rectangle(43.5, 155.5), _rectangle(49.5, 149.5)
        members = [_member("a", left, model), _member("b", right, model)]
        original["members"] = members
        photo["member_budgets"] = [dict(geometry_id="a"), dict(geometry_id="b")]
        photo["mandatory_source_footprint"] = full

        def length():
            return photo_composition(record, report)[0]["source_target"]["length"]

        self.assertEqual(length()["limiting_protection"], "member_union")
        self.assertEqual(length()["limiting_stage"], "additional_extent")
        members[1] = _member("b", full, _rectangle(54., 154.))
        self.assertEqual(length()["limiting_protection"], "single_member")
        members[0] = _member("a", left, _rectangle(54., 154.))
        self.assertFalse(length()["model_contains_reference"])
        self.assertEqual(length()["limiting_stage"], "additional_extent")
        members[1] = _member("b", full, _rectangle(58., 158.))
        self.assertEqual(length()["limiting_stage"], "model_and_reference")
        members[0] = _member("a", left, model)
        self.assertEqual(length()["limiting_stage"], "model_union")
        members[1] = _member("b", full)
        self.assertEqual(length()["limiting_stage"], "single_model")
        members[1] = _member("b", full, _rectangle(-200., -100.))
        self.assertEqual(length()["limiting_stage"], "missing_visible_model")
        self.assertIsNone(length()["model_contains_reference"])
        # An outer scanner obligation has already been reduced. It cannot be
        # blamed for an excess introduced by the additional transport guard.
        photo["mandatory_source_footprint"] = model
        photo["guard"]["length"] = dict(minimum=42., maximum=145.)
        self.assertEqual(length()["widest_retained_member_px"], 100.)
        self.assertEqual(length()["limiting_protection"], "additional_protection")
        photo["member_budgets"].reverse()
        with self.assertRaisesRegex(ValueError, "member order"):
            length()

    def test_reference_and_original_slot_order_are_checked_independently(self):
        record, report = _fixture(49.5, 180.)
        footprints = report["output"]["finalization"]["output_footprints"]
        footprints[0]["mandatory_source_footprint"] = _rectangle(42.5, 142.5)
        target = photo_composition(record, report)[0]["source_target"]["length"]
        self.assertTrue(target["reference_exact"])
        self.assertEqual(target["limiting_protection"], "reference_and_protection")
        footprints.reverse()
        with self.assertRaisesRegex(ValueError, "slot order"):
            photo_composition(record, report)

    def test_format_groups_keep_slot_counts_and_separate_source_and_export_limits(self):
        record, report = _fixture(49.5)
        final = report["output"]["finalization"]
        final["final_boxes"][0].update(left=43, right=150)
        member = report["photo_geometry"]["lanes"][0]["output_footprints"][0]
        member["envelope"]["feasible_source_footprint"] = _rectangle(49.5, 149.5, 57., 157.)
        final["output_footprints"][0]["guard"]["cross"] = dict(minimum=33., maximum=140.)
        rows = photo_composition(record, report)
        items = [dict(format_id="half", source_sha256="A", photo_composition=rows),
                 dict(format_id="135", source_sha256="B", photo_composition=[])]
        split = composition_by_format(items)
        self.assertEqual(split["135"]["measurable_photo_count"], 0)
        self.assertEqual(split["half"]["opposite_mean_difference_over_two_points_count"], 1)
        self.assertEqual(split["half"]["widest_side_mean_over_five_percent_count"], 1)
        self.assertEqual(split["half"]["source_target"]["outside_target_axes"], {"cross": 1})
        self.assertEqual(split["half"]["source_target"]["protected_exact_count"], 0)
        self.assertEqual(split["half"]["source_target"]["reference_exact_count"], 1)
        self.assertEqual(split["half"]["source_target"]["length"]["model_fits_but_misses_reference_count"], 0)
        self.assertEqual(split["half"]["source_target"]["cross"]["model_fits_but_misses_reference_count"], 1)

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
