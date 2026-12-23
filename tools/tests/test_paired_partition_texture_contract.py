from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_contact_separator_model import NativeOpticalRailSide
from x5crop.detection.photo_geometry.native_paired_exterior import (
    _outside_rails, _rail_limits, _rail_prefix, projected_texture, rail_read_visits,
)
from x5crop.detection.photo_geometry.native_paired_roles import paired_scene_parents
from x5crop.detection.photo_geometry.native_projected_ends import ProjectedEndRead, _extend, _needed_depth
from x5crop.detection.photo_geometry.native_interior_pair_conflict import _may_miss_projected_cell
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_paired_partition_texture import (
    PairedPartitionTexture, PairedScanEnd, _linked_texture, _regional_chains, _scan_end, _texture_plan,
    _texture_supported, _wall_side_cells,
)
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_material_compartments import (
    NativeMaterialCompartment, observe_material_side_bridge,
)
from x5crop.detection.photo_geometry.native_exterior_cross_support import _signed_flank_contrast, NATIVE_CODE
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis


def budget(visits=10**7):
    return NativeCompartmentBudget('source', 'lane', available_value_visits=visits,
                                  persistent_input_bytes=0, maximum_temporary_bytes=10**7)


class PairedPartitionTextureTest(unittest.TestCase):
    def test_bridge_only_reads_complete_flanks_and_preserves_signed_thresholds(self):
        rng = np.random.default_rng(175)
        size = 512
        for first in (24, 233, size-30):
            for short, long in ((1, 3), (6, 6), (6, 24)):
                for count in range(short+2):
                    stop = first+count
                    for contrast in (256, 257, 258, 65535):
                        rgb = rng.integers(0, 65536, (size, 3), dtype=np.uint16)
                        rgb[first-long:first] = contrast
                        rgb[first:min(size, stop+long)] = 0
                        before = np.arange(size) < first
                        after = np.arange(size) >= stop
                        interval = FiniteInterval(first-1.5, stop+.5)
                        expected = None
                        if (0 < count <= short and stop-1 <= size-long
                                and all(before[i-long:i].any() and after[i:i+long].any()
                                        for i in range(first, stop))
                                and all(np.all(_signed_flank_contrast(rgb[:, None, :], k)[first-k:stop-k]
                                               >= NATIVE_CODE) for k in (short, long))):
                            expected = interval
                        self.assertEqual(observe_material_side_bridge(rgb, before, after, interval,
                            short_kernel=short, long_kernel=long), expected)
        for outside, inside in ((np.ones(size, bool), after), (before, np.zeros(size, bool))):
            self.assertIsNone(observe_material_side_bridge(rgb, outside, inside, interval,
                              short_kernel=6, long_kernel=24))

    def test_rail_reads_keep_original_row_order_and_validate_skipped_pixels(self):
        pixels = np.arange(7*101*3, dtype='>u2').reshape(7, 101, 3)
        encoded = _rgb_bytes(pixels)
        for n in (7, 19, 101):
            for high, view in ((False, pixels), (True, pixels[:, ::-1])):
                np.testing.assert_array_equal(_rail_prefix(encoded, 7, 101, n, high), view[:, :n])
        sides = tuple(Record(prefix_depth=n) for n in (7, 19))
        wall = Record(material=pixels[:, :, 0], sides=sides)
        self.assertEqual(rail_read_visits((wall,), 101), 7*(24*101+128+512*26))
        bad = encoded[:600]+'?'+encoded[601:]
        for data in (bad, encoded[12:], encoded[:600]+'A'+encoded[601:], encoded[:-1]+'\n'):
            with self.assertRaisesRegex(ValueError, 'original RGB'):
                _rail_limits((wall,), (data,), 101, 3, 6)

    def test_original_colored_fringe_and_both_scales_still_exclude_scanner_pixels(self):
        pixels = np.full((3, 32, 3), 60000, dtype=np.uint16)
        pixels[1, 11] = (30000, 20000, 7000)
        pixels[2, -12] = (30000, 20000, 7000)
        side = NativeOpticalRailSide((13, 14), 12, (30000, 20000, 7000), (60000,)*3)
        wall = Record(material=pixels[:, :, 0], sides=(side, side))
        def limits():
            return _rail_limits((wall,), (_rgb_bytes(pixels),), 32, 3, 6)
        measured = limits()
        patch = np.full((5, 5, 3), (33000, 39500, 35000), dtype=np.uint16)
        median = np.median(patch, axis=(0, 1))
        self.assertTrue(_outside_rails(patch, median, measured))
        self.assertFalse(_outside_rails(patch, measured[2], measured))
        for color in ((30000, 20000, 7000), (33000, 33514, 33000), (33000, 59000, 35000)):
            patch[-1, 0] = color
            self.assertFalse(_outside_rails(patch, median, measured))
        pixels[2, -12] = 60000
        self.assertIsNone(limits())

    def test_projected_chain_is_all_or_nothing_and_never_registers_scan_ends(self):
        scale = FiniteInterval.exact(80.)
        query = Record(trace_axis_scale_px_per_mm=scale, boundary_axis_scale_px_per_mm=scale)
        rail = np.full((3, 160, 3), 60000, dtype=np.uint16)
        rail[:, (59, -60)] = (30000, 20000, 7000)
        side = NativeOpticalRailSide((62, 65), 60, (30000, 20000, 7000), (60000,)*3)
        wall = Record(material=rail[:, :, 0], sides=(side, side))
        plan = tuple((i, t, ObservationId(f"patch:{i}:{k}"), Box(t-10, y, t+10, y+20), k)
                     for i, y in enumerate((5, 210, 415), 1) for k, t in enumerate((20, 80, 140)))
        patch = np.full((20, 20, 3), 9000, dtype=np.uint16)
        patch[5:15, 5:15] = (33000, 39500, 35000)
        samples = (_rgb_bytes(patch),)*len(plan)
        hull = np.array(paired_stock_color_planes(np.full((3, 3), 100.)))
        def read(rows=plan, values=samples, visits=10**8, width=100.):
            return projected_texture(query, (500, 160), (wall, wall), (_rgb_bytes(rail),)*2,
                rows, values, (hull,)*3, np.full(3, 357), FiniteInterval.exact(width), budget(visits), 0)
        selected, chain, parents, _ = read()
        ends = (PairedScanEnd("ff", None, ()),)*2
        proof = PairedPartitionTexture(ends, samples, selected, projected_chain=chain)
        self.assertEqual(proof.chain_length, 3)
        self.assertEqual(paired_scene_parents(proof, (None,)*3), parents)
        self.assertFalse(proof.regional_chains or proof.terminal_reads)
        self.assertFalse(read(rows=plan[:-1], values=samples[:-1]))
        self.assertFalse(read(width=200.))
        self.assertFalse(read(visits=1))
        patch[0, 0] = (30000, 20000, 7000)
        self.assertFalse(read(values=(*samples[:-1], _rgb_bytes(patch))))
        with self.assertRaises(ValueError):
            replace(proof, projected_chain=chain[::-1])
        with self.assertRaises(ValueError):
            replace(proof, ends=(PairedScanEnd("ff", ObservationId("end:1"), ((2, 3),)),)*2)

    def test_regional_chains_keep_exact_cells_and_never_mix_regions_or_supply_scan_limits(self):
        rays = tuple(GuardedSceneRay(i, x, ObservationId(f"patch:{k}:{i}"),
            Box(x, top, x+5, top+10), k, "ff", True)
            for k, x in enumerate((5, 50, 90)) for i, top in ((1, 10), (1, 30), (2, 180), (3, 330), (3, 350)))
        def chains(rows=rays, width=100.):
            return _regional_chains(rows, 3, width, 100, 4)
        found = chains()
        self.assertEqual(found[:2], ((0, 2, 3), (1, 2, 4)))
        ends = (PairedScanEnd("ff", None, ()),) * 2
        proof = PairedPartitionTexture(ends, ("ff",)*len(rays), rays, regional_chains=found)
        self.assertEqual(proof.bound_rays, tuple(r for i, r in enumerate(rays) if i % 5 in (1, 2, 3)))
        # An outer cell with the same parent cannot replace the selected inner one.
        self.assertFalse(chains(rays[:-5]))
        self.assertFalse(chains(width=160.))
        self.assertFalse(chains((*rays[:7], replace(rays[7], scene_parent_id=rays[2].scene_parent_id), *rays[8:])))
        with self.assertRaises(ValueError):
            replace(proof, regional_chains=found[:-1])
        with self.assertRaises(ValueError):
            replace(proof, regional_chains=(found[2], *found[1:]))
        with self.assertRaises(ValueError):
            replace(proof, links=("ff",))

    def test_inward_read_needs_whole_cells_and_no_unassigned_or_shared_content(self):
        cells = tuple((ObservationId(f"patch:{y}"), Box(0, y, 20, y+10)) for y in (100, 120, 420, 480))
        parts = tuple(NativeMaterialCompartment(i, FiniteInterval(a, b), (), witnesses)
                      for i, a, b, witnesses in ((1, 0., 200., (0, 1)), (2, 201., 399., ()), (3, 400., 600., (2, 3))))
        geometry = Record(compartments=parts, unassigned=())
        inventory = Record(geometry=geometry, shared_wall_cells=())
        def plan():
            return _wall_side_cells(inventory, cells, (10,), 100., 100, 5)
        # The two fully assigned cells just outside the inward band cannot
        # be truncated to fit. No scene is inferred between either cell and a wall.
        self.assertEqual(tuple(row[3].top for row in plan()), (120, 420))
        inventory.shared_wall_cells = (0,)
        self.assertFalse(plan())
        inventory.shared_wall_cells = ()
        geometry.unassigned = (1,)
        self.assertFalse(plan())

    def test_scan_end_requires_unambiguous_signed_original_contacts_and_every_supplement(self):
        traces = (3, 6, 9, 12, 15)
        rgb = np.full((5, 30, 3), 700, dtype=np.uint16)
        rgb[:, :12] = 62000
        ids = tuple(ObservationId(f"peak:{t}") for t in traces[::2])
        raw = {key: Record(trace_coordinate_px=t, polarity=-1, transition_id=key,
                           physical_position_interval_px=FiniteInterval(11., 12.))
               for key, t in zip(ids, traces[::2], strict=True)}
        edge = Record(observation_id=ObservationId("edge"), polarity=-1, measurement_basis=Basis.DIRECT_TRACE,
                      transition_ids=ids, trace_coordinates_px=traces[::2], physical_line_region=object(),
                      sequence_connection_constraint=None)

        def read(edges=(edge,), *, high=False):
            return _scan_end(rgb, high, traces, edges, raw, 100, np.full(3, 61000), np.full(3, 63000), (3, 5, 1))

        self.assertEqual(read(), (edge.observation_id, ((12, 12),)*5))
        self.assertEqual(read((edge, edge)), (None, ()))
        self.assertEqual(read(high=True), (None, ()))
        rgb[1, :] = 62000
        self.assertEqual(read(), (None, ()))
        rgb[1] = rgb[0]
        raw[ids[0]].physical_position_interval_px = FiniteInterval(12., 13.)
        self.assertEqual(read(), (None, ()))
        edge.polarity = 1
        for point in raw.values():
            point.polarity = 1
            point.physical_position_interval_px = FiniteInterval(87., 88.)
        self.assertEqual(read(high=True), (edge.observation_id, ((12, 12),)*5))

    def test_only_the_missing_flank_is_read_and_every_original_departure_is_required(self):
        lattice = (3, 6, 9, 12, 15)
        profiles = np.full((5, 14, 3), 700, dtype=np.uint16)
        profiles[:, :12] = 62000
        outside = np.full(3, 61000), np.full(3, 63000)
        kernels = (3, 5, 1)
        self.assertEqual(_needed_depth(profiles, outside, kernels), 19)
        missing = profiles.copy()
        missing[1] = 62000
        self.assertIsNone(_needed_depth(missing, outside, kernels))
        self.assertIsNone(_needed_depth(np.pad(profiles, ((0, 0), (0, 5), (0, 0))), outside, kernels))
        ids = tuple(ObservationId(f"peak:{t}") for t in lattice[::2])
        source = np.full((100, 20, 3), 700, dtype=np.uint16)
        for high in (False, True):
            sign = 1 if high else -1
            span = FiniteInterval(87., 88.) if high else FiniteInterval(11., 12.)
            raw = {key: Record(trace_coordinate_px=t, polarity=sign, transition_id=key,
                               physical_position_interval_px=span)
                   for key, t in zip(ids, lattice[::2], strict=True)}
            edge = Record(observation_id=ObservationId("edge"), polarity=sign, measurement_basis=Basis.DIRECT_TRACE,
                          transition_ids=ids, trace_coordinates_px=lattice[::2], physical_line_region=object(),
                          sequence_connection_constraint=None)
            end = PairedScanEnd(_rgb_bytes(profiles), None, ())
            other = PairedScanEnd("ff", ObservationId("other"), ((4, 5),)*len(lattice))
            texture = Record(ends=(other, end) if high else (end, other))
            def read(image, work, saved=None, width=30., edges=(edge,)):
                return _extend(image, source.shape[:2], lattice, texture, outside, kernels,
                               FiniteInterval.exact(width), edges, raw, work, 0, saved)
            charged = budget()
            result = read(source, charged)
            self.assertEqual(result.high, high)
            self.assertEqual(result.exterior_id, edge.observation_id)
            self.assertEqual(result.signed_depths, ((12, 12),)*5)
            self.assertEqual(result.extra_profiles, _rgb_bytes(np.full((5, 5, 3), 700, dtype=np.uint16)))
            self.assertEqual(result, read(None, budget(), result))
            self.assertIsNone(read(source, budget(), width=19.))
            self.assertIsNone(read(source, budget(sum(s.value_visit_bound for s in charged.steps)-1)))
            self.assertIsNone(read(source, budget(), edges=(edge, edge)).exterior_id)
            self.assertIsNone(end.exterior_edge)
            with self.assertRaises(ValueError):
                read(None, budget(), replace(result, high=not high))

    def test_second_chain_cannot_reuse_a_parent_trace_or_patch(self):
        def chain(column):
            return tuple(GuardedSceneRay(i, column, ObservationId(f"cell:{i}:{column}"),
                         Box(column-2, 50*i, column+3, 50*i+5), 0, "ab", True) for i in range(1, 4))
        first, second = chain(10), chain(30)
        proof = ProjectedEndRead(True, "ab", ObservationId("edge"), ((12, 12),), ("ab", "cd"), (first, second))
        for row in (replace(second[0], scene_parent_id=first[-1].scene_parent_id),
                    replace(second[0], cell=Box(12, 50, 33, 55)), replace(second[0], trace=10),
                    replace(second[0], separate_from_stock=False)):
            with self.assertRaises(ValueError):
                replace(proof, chains=(first, (row, *second[1:])))

    def test_possible_overlap_with_any_raw_peak_or_model_keeps_a_projected_role(self):
        edge = Record(reference_trace_px=30., full_position_interval_px=FiniteInterval(160., 170.),
                      transition_ids=("parent",))
        ray = Record(cell=Box(25, 75, 36, 90))
        def check(trace=30., low=160., fit=160.):
            raw = {"parent": (trace, FiniteInterval(low, 170.))}
            fits = (Record(model_full_role_intervals_px=(edge.full_position_interval_px,)),
                    Record(model_full_role_intervals_px=(FiniteInterval(fit, 170.),)))
            return _may_miss_projected_cell(edge, fits, 0, ray, raw, 1, 100., 2)
        self.assertTrue(check())
        self.assertFalse(check(low=90.))
        self.assertFalse(check(fit=90.))
        self.assertFalse(check(trace=1200.))

    def test_full_patch_needs_two_dimensional_texture_and_all_pixels_off_stock_and_scanner(self):
        hull = np.array(paired_stock_color_planes(np.full((3, 3), 100.)))
        # A resolved corner on every central subcell survives the same
        # four-by-four area averaging as an original occupied cell.
        rgb = np.full((20, 20, 3), 9000, dtype=np.uint16)
        rgb[5:15, 5:15] = 38000

        def check():
            return _texture_supported(rgb, rgb[:, 10], np.median(rgb, axis=(0, 1)), (hull,)*3,
                                      np.full(3, 357), np.full(3, 50000), 5, 11)

        self.assertTrue(check())
        rgb[3, 4] = 100
        self.assertFalse(check())
        rgb[3, 4] = 52000
        self.assertFalse(check())
        rgb[:] = 19000
        self.assertFalse(check())

    def test_terminal_attachment_is_paid_continuous_and_replayable(self):
        image = np.full((80, 15, 3), 20000, dtype=np.uint16)
        inner = GuardedSceneRay(1, 7, ObservationId("inner"), Box(0, 40, 15, 60), 1, "", True)
        outer = replace(inner, scene_parent_id=ObservationId("outer"), cell=Box(0, 5, 15, 20))

        def connect(src, *, target=outer, work=None, replay=()):
            return _linked_texture(src, (inner,), (target,), np.full(3, 3000), np.full(3, 50000), 5,
                                   work or budget(), 4096, replay)

        links, attached = connect(image)
        self.assertEqual(attached, (outer,))
        self.assertEqual(connect(None, replay=links), (links, attached))
        with self.assertRaises(ValueError):
            connect(None)
        self.assertEqual(connect(image, work=budget(1)), ((), ()))
        self.assertEqual(connect(image, target=replace(outer, ordinal=2)), ((), ()))
        self.assertEqual(connect(image, target=replace(outer, trace=6)), ((), ()))
        self.assertEqual(connect(image, target=replace(outer, scene_parent_id=inner.scene_parent_id)), ((), ()))
        image[32, 2] = 0
        self.assertFalse(connect(image)[1])
        image[32, 2] = 51000
        self.assertFalse(connect(image)[1])

    def test_shared_and_limit_straddling_cells_cannot_supply_terminal_texture(self):
        traces = (3, 7, 11)
        bounds = ((-.5, 120.), (126., 216.), (220., 339.5))
        indices = ((0, 1, 2), (3,), (4, 5))
        parts = tuple(NativeMaterialCompartment(i, FiniteInterval(*limits), (), group)
                      for i, (limits, group) in enumerate(zip(bounds, indices, strict=True), 1))
        rows = (12, 18, 32, 166, 290, 324, 170)
        cells = tuple((ObservationId(f"cell:{i}"), Box(5, y, 10, y+5)) for i, y in enumerate(rows))
        inventory = Record(geometry=Record(compartments=parts))
        template = Record(frame_width_px=FiniteInterval(100., 108.), pitch_px=FiniteInterval(101., 116.))
        ends = tuple(PairedScanEnd("abcdef", ObservationId(name), ((7, 8),)*3) for name in ("start", "end"))

        def plan(contacts):
            inside, outside = _texture_plan(inventory, cells, traces, contacts, template, 340, 2)
            return tuple(tuple(row[3].top for row in group) for group in (inside, outside))

        self.assertEqual(plan(ends), ((32, 166, 290), (12, 324)))
        self.assertEqual(plan(()), ((166,), ()))
        self.assertEqual(plan((ends[0], ends[0])), ((166,), ()))
        self.assertEqual(plan((ends[0], PairedScanEnd("abcdef", None, ()))), ((166,), ()))
