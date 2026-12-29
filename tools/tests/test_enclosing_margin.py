"""An enclosing support can identify the outside of film, never an aperture."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

import numpy as np

from tools.tests.test_direct_composition import rectangle
from tools.tests.test_registered_margin import photos
from x5crop.domain import FiniteInterval as Span
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.native_enclosing_margin import EnclosingMarginPlan, enclosing_trims
from x5crop.detection.photo_geometry.native_raster_exterior import (
    RasterExteriorRead, compose_raster_material, raster_exterior_plan, read_raster_exterior,
)
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence


def film(vertical=False):
    plan, rows, _ = photos(vertical)
    use = OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
    for row in rows:
        row.enclosing_veto_indices = ()
        row.boundary_use = row.envelope.boundary_use = use
        row.compartment_window = None
        members = []
        for index in range(2):
            member = Row(**vars(row))
            member.geometry_id = f"{row.geometry_id}-{index}"
            member.envelope = Row(**vars(row.envelope))
            members.append(member)
        row.members = tuple(members)

    def placement(authorized):
        def edge(role, height):
            return Row(role=role, trace_coordinates_px=(50, 90, 130, 270, 310, 350),
                       trace_position_intervals_px=(Span(height-1, height+1),)*6,
                       evidence=CrossEvidence.DIRECT, independent_support_region_count=3,
                       effective_physical_line_region=object(), source_spanning_continuous=True,
                       conditional_family_ids=(), role_authorized=authorized,
                       native_continuity_constraint=None, coarse_native_constraint=None)

        fit = Row(boundary_use=use, direct_pair=True, inferred_bindings=(),
                  direct_bindings=(edge(BoundaryRole.TOP, 20.), edge(BoundaryRole.BOTTOM, 179.)))
        return Row(cross_fit=fit, native_support_connections=(), native_support_protections=())

    common = Row(composition=plan, budget_supported=True, output_footprints=tuple(rows), photo_frame_cross=None,
                 frame_member_indices=(), enclosing_member_indices=(), native_photo_output_size_proof=None,
                 exterior_cross_stage=None, placements=(placement(True), placement(False)))
    image = np.full((200, 400, 3), (65500, 65510, 65530), dtype=np.uint16)
    image[20:180, 10:-10] = 1000
    return common, image


def schedule(common):
    return raster_exterior_plan(common.composition, common.output_footprints, 20., common=common)


def measure(common, image, vertical=False):
    plan = schedule(common)
    reserve = RasterExteriorRead(plan, plan.visits, 0, plan.temporary_bytes)
    return read_raster_exterior(image.transpose(1, 0, 2) if vertical else image, reserve)


def deliver(common, read):
    return compose_raster_material(common.composition, common.output_footprints, read, 20., common=common)


class EnclosingMarginTest(unittest.TestCase):
    def test_a_scanner_read_cannot_displace_the_ordinary_width_proof_on_any_photo(self):
        common, image = film()
        original = common.composition
        first, other = original.windows
        guard = first.guard.include(length=Span(40., 146.))
        measured = Row(covers=lambda w, c: c == 0.)
        revised = replace(other, measured_transport=measured)
        baseline = original.from_windows(0., (replace(first, guard=guard), revised))
        for absent in (False, True):
            if absent:
                image[50, 0] = 0
            read = measure(common, image)
            with patch("x5crop.detection.photo_geometry.direct_composition.measured_aperture_windows",
                       return_value=baseline) as check:
                result = deliver(common, read)
            check.assert_called_once_with(common, common.output_footprints, original)
            self.assertEqual(result.windows[0].guard, guard)
            self.assertEqual(result.windows[0].joint_spans_px, (106., 174. if absent else 170.))
            self.assertIs(result.windows[1], revised)

    def test_orientation_member_budgets_and_exact_replay(self):
        for vertical in (False, True):
            common, image = film(vertical)
            read = measure(common, image, vertical)
            self.assertIsInstance(read.plan, EnclosingMarginPlan)
            self.assertEqual(len(read.profiles_hex), read.plan.profile_hex_length)
            final = deliver(common, read)
            self.assertTrue(final.supported)
            for before, w in zip(common.composition.windows, final.windows, strict=True):
                self.assertEqual(w.joint_spans_px, (106., 170.))
                self.assertEqual(w.prior_strip_normal_px, Span(12.5, 186.5))
                self.assertEqual(w.field_source_footprint, before.mandatory_source_footprint)
                self.assertEqual([b.geometry_id for b in w.member_budgets],
                                 [before.geometry_id+s for s in ("-0", "-1")])
            with self.assertRaises(ValueError):
                replace(read, available_visits=read.plan.visits-1)
            with self.assertRaises(ValueError):
                replace(read, maximum_bytes=read.plan.temporary_bytes-1)
            with self.assertRaises(ValueError):
                deliver(common, replace(read, profiles_hex="0"*len(read.profiles_hex)))
            with self.assertRaises(ValueError):
                deliver(common, replace(read, plan=replace(read.plan, traces=read.plan.traces+1)))

    def test_no_partial_support_or_reassignment_of_the_anchor(self):
        common, image = film()
        read = measure(common, image)
        first, second = (p.cross_fit for p in common.placements)
        first.direct_bindings[0].role_authorized = False
        second.direct_bindings[0].role_authorized = True
        self.assertIsNone(schedule(common))
        with self.assertRaises(ValueError):
            deliver(common, read)
        first.direct_bindings[0].role_authorized = second.direct_bindings[1].role_authorized = True
        second.direct_bindings[0].trace_position_intervals_px = (Span(19., 25.),)*6
        self.assertIsNone(schedule(common))
        second.direct_bindings[1].role_authorized = False
        second.direct_bindings[0].source_spanning_continuous = False
        self.assertIsNone(schedule(common))

    def test_full_perimeter_contacts_material_and_isolated_departures_are_independent_vetoes(self):
        common, image = film()
        broken = image.copy()
        broken[60, -1, 2] -= 1
        self.assertEqual(measure(common, broken).profiles_hex, "")
        for t, x in ((22, 75), (9, 28), (17, 90)):
            with self.subTest(t=t, x=x):
                changed = image.copy()
                changed[t, x] = image[0, 0] if t == 22 else 123
                result = deliver(common, measure(common, changed))
                self.assertIs(result.windows[0], common.composition.windows[0])
                self.assertEqual(result.windows[1].joint_spans_px, (106., 170.))

    def test_all_members_retain_raw_transitions_and_tilted_corners(self):
        common, image = film()
        edge = common.placements[-1].cross_fit.direct_bindings[0]
        edge.native_continuity_constraint = Row(trace_coordinates_px=(35,), trace_position_intervals_px=(Span(14., 19.),))
        self.assertEqual([p.ordinal for p in schedule(common).probes], [2])
        edge.native_continuity_constraint = None
        common.output_footprints[0].members[-1].envelope.feasible_source_footprint = rectangle(40., 13., 106., 168.)
        self.assertEqual([p.ordinal for p in schedule(common).probes], [2])
        common.budget_supported = False
        self.assertIsNone(schedule(common))

    def test_one_sided_bias_requires_both_contacts_in_every_third_and_unanimous_positions(self):
        common, image = film()
        for p in common.placements:
            p.cross_fit.direct_bindings[0].trace_position_intervals_px = (Span(23., 25.),)*6
        image[20:24] = image[0, 0]
        row = common.output_footprints[0]
        for m in row.members:
            m.envelope.canonical_source_footprint = rectangle(40., 23., 106., 160.)
        # An earlier bottom change at a non-anchor column vetoes that
        # side alone. A lost paired position instead vetoes the whole photo.
        image[186, 96] = 200
        read = measure(common, image)
        self.assertEqual(enclosing_trims(common.composition, read.plan, read.profiles_hex)[1], (2, 0))
        row.members[1].envelope.canonical_source_footprint = rectangle(40., 18., 106., 160.)
        self.assertIs(deliver(common, measure(common, image)).windows[0], common.composition.windows[0])
