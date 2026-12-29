"""An additional cut through the same divider can protect a docked window."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

from tools.tests.test_direct_composition import rectangle
from x5crop.domain import Box, FiniteInterval as Span, WorkspaceExtent
from x5crop.detection.photo_geometry.direct_composition import DirectPhotoWindow, SourceComposition, WindowGuard
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse, fixed_output_coverage
from x5crop.detection.photo_geometry.source_geometry import SourceFixedOutputSize
from x5crop.detection.photo_geometry.template_partition_delivery import partition_delivery


def strip(vertical=False, direction=1):
    extent = WorkspaceExtent(800, 4000) if vertical else WorkspaceExtent(4000, 800)
    authority = Box(0, 0, extent.width, extent.height)
    axis = BoundaryAxis.Y if vertical else BoundaryAxis.X
    size = SourceFixedOutputSize("aperture", 1000., 600.)
    width, height = size.raster_target(4000)

    def polygon(left, w, h):
        return rectangle(80., left, h, w) if vertical else rectangle(left, 80., w, h)

    windows, rows = [], []
    placements = tuple(NS(placement_id=name, frames=[]) for name in ("a", "b"))
    for i, x in enumerate((450., 1700., 2999.5)[::direction], 1):
        protected = polygon(x, 1000., 600.)
        requested = polygon(min(x-10., 3999.5-width), width, height)
        members = []
        for p in placements:
            edges = [NS(full_position_interval_px=Span.exact(t), canonical_position_px=t) for t in (x, x+1000.)]
            first, last = edges[::direction]
            p.frames.append(NS(lane_ordinal=i, start=first, end=last))
            envelope = NS(placement_id=p.placement_id, lane_ordinal=i, canonical_source_footprint=protected,
                          feasible_source_footprint=protected)
            members.append(NS(geometry_id=f"slot:{i}:{p.placement_id}", source_extent=extent, width_axis=axis,
                boundary_use=OutputBoundaryUse.APERTURE_PAIR, sequence_direction=direction,
                mandatory_source_footprint=protected, requested_source_footprint=requested,
                envelope=envelope, compartment_window=None, raster_axis_long_start_px=None))
        row = NS(**{**vars(members[0]), "geometry_id": f"slot:{i}"}, members=tuple(members), enclosing_veto_indices=())
        rows.append(row)
        windows.append(DirectPhotoWindow(row.geometry_id, "lane:0", i, axis, direction, size,
            (width, height), extent, authority, protected, WindowGuard(), requested, requested, (),
            fixed_output_coverage(row), tuple(map(fixed_output_coverage, members))))
    plan = SourceComposition.from_windows(0., tuple(windows))
    parts = tuple(NS(ordinal=i, source_normal_extent_px=Span(a, b))
                  for i, a, b in ((1, -.5, 1470.), (2, 1550., 2920.), (3, 2974.5, 3999.5)))
    proof = NS(source_size_proof=NS(measured_compartment_width="two complete frames"),
               members=tuple(NS(work=NS(peak_temporary_bytes=65536)) for _ in placements))
    stock = NS(divider_ordinal=2, trace=2985, connected=True, cut_rgb_hex="01", link_rgb_hex="02")
    width_read = NS(evidence=proof.source_size_proof.measured_compartment_width,
                    faces=tuple(NS(position_px=Span.exact(x)) for x in (450., 1450., 1700., 2700.)))
    scenes = NS(width_read=width_read, stock_reads=(stock,))
    optical = NS(partition_scenes=scenes, connected_rails=NS(plan=NS(kernels=(8, 16, 2))))
    divider = NS(connected_optical=optical, roles=NS(direction=direction, connected_scene_sides=(1,)),
        partition=NS(unassigned=(), compartments=parts), source_shape=(4000, 800))
    return NS(composition=plan, output_footprints=tuple(rows), compartments=divider,
              placements=placements, proof=proof)


class PartitionEndMarginTest(unittest.TestCase):
    def test_docked_end_and_every_members_original_coverage_survive(self):
        for vertical in (False, True):
            for direction in (-1, 1):
                selection = strip(vertical, direction)
                i = 2 if direction > 0 else 0
                base = selection.composition
                result = partition_delivery(selection, 100000)
                self.assertTrue(result.supported)
                for j, x in zip((2-i, 1), (450., 1700.), strict=True):
                    observed = result.windows[j]
                    self.assertEqual(observed.guard.length, Span(x-2., x+1002.))
                    self.assertEqual(replace(observed, guard=WindowGuard()), base.windows[j])
                    self.assertEqual(observed.expected_dimensions(0., observed.fixed_size.raster_target(4000)),
                                     observed.joint_spans_px)
                w = result.windows[i]
                self.assertIsNotNone(w.measured_transport)
                self.assertEqual(w.joint_spans_px, w.expected_dimensions(0., w.fixed_size.raster_target(4000)))
                self.assertEqual(w.mandatory_source_footprint, base.windows[i].mandatory_source_footprint)
                self.assertEqual(len(w.member_budgets), 2)
                self.assertLessEqual(2972.5-min(p[int(vertical)] for p in w.required_source_footprint), 1.)
                self.assertLessEqual(min(p[int(vertical)] for p in w.required_source_footprint), 2972.5)
                self.assertEqual(max(p[int(vertical)] for p in w.required_source_footprint), 3999.5)
                self.assertEqual(w.joint_spans_px[1], base.windows[i].joint_spans_px[1])
                moved = tuple(tuple(x+1. if j == int(vertical) else x for j, x in enumerate(p))
                              for p in w.required_source_footprint)
                with self.assertRaises(ValueError):
                    replace(w, required_source_footprint=moved, requested_source_footprint=moved
                            ).expected_dimensions(0., w.fixed_size.raster_target(4000))
                self.assertFalse(replace(w.measured_transport, member_ids=("a",)).covers(w, 0.))
                selection.composition = result
                self.assertIs(partition_delivery(selection, 100000), result)

    def test_unpaid_disconnected_ambiguous_or_wrongly_registered_cut_keeps_the_original(self):
        for issue in ("budget", "disconnected", "missing", "different_gap", "overlap", "width",
                      "center", "reach", "unassigned", "veto", "wrong_slot", "scratch"):
            selection = strip()
            divider = selection.compartments
            scenes = divider.connected_optical.partition_scenes
            cut, = scenes.stock_reads
            last = selection.placements[-1].frames[-1]
            if issue == "disconnected":
                cut.connected = False
            elif issue == "missing":
                cut.link_rgb_hex = ""
            elif issue == "different_gap":
                cut.divider_ordinal = 1
            elif issue == "overlap":
                divider.partition.compartments[1].source_normal_extent_px = Span(1550., 2980.)
            elif issue == "width":
                scenes.width_read.evidence = "different"
            elif issue == "center":
                last.end.canonical_position_px -= 100
            elif issue == "reach":
                last.start.full_position_interval_px = Span(2880., 3005.)
            elif issue == "unassigned":
                divider.partition.unassigned = (1,)
            elif issue == "veto":
                selection.output_footprints[-1].enclosing_veto_indices = (1,)
            elif issue == "wrong_slot":
                last.lane_ordinal = 2
            elif issue == "scratch":
                for member in selection.proof.members:
                    member.work.peak_temporary_bytes = 16384
            self.assertIs(partition_delivery(selection, 0 if issue == "budget" else 100000),
                          selection.composition, issue)
