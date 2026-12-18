from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_contact_separator_model import NativeOpticalRailSide
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_optical_compartments import (
    OpticalStockCorePlan, _component_ridge, _ridge_run,
)
from x5crop.detection.photo_geometry.native_paired_partition_texture import PairedPartitionTexture
from x5crop.detection.photo_geometry.native_paired_roles import _same_trace_interiors
from x5crop.detection.photo_geometry.native_paired_strip import (
    PairedStripRead, _ribbon_plan, _strip_scene_chains, measure_terminal_ribbons,
)


def budget(visits=10**8):
    return NativeCompartmentBudget('source', 'lane', available_value_visits=visits,
        persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class PairedStripOrderTest(unittest.TestCase):
    def setUp(self):
        self.rays = tuple(GuardedSceneRay(
            i, t, ObservationId(f"original-{i}-{k}"), Box(t-5, y, t+5, y+10), k, '00'*60, True,
        ) for i, y in enumerate((100, 248, 396), 1)
            for k, t in enumerate((10, 50, 90)) if i != 3 or k != 2)

    def chains(self, rays, maximum=100):
        return _strip_scene_chains(rays, 3, PositiveInterval.exact(maximum), 100, 3)

    def test_each_chain_needs_different_original_cells_and_all_photos(self):
        rays = self.rays
        chains = self.chains(rays)
        self.assertEqual(tuple(map(len, chains)), (3, 3))
        self.assertTrue(set(chains[0]).isdisjoint(chains[1]))
        self.assertFalse(self.chains(rays[1:]))
        self.assertFalse(self.chains(rays[:4]+rays[5:]))
        self.assertFalse(self.chains(rays[:-1]))
        self.assertFalse(self.chains((*rays[:-1], replace(rays[-1], scene_parent_id=rays[-2].scene_parent_id))))
        self.assertFalse(self.chains((*rays[:-1], replace(rays[-1], scene_parent_id=rays[0].scene_parent_id))))
        self.assertFalse(self.chains((*rays[:-1], replace(rays[-1], separate_from_stock=False))))
        self.assertFalse(self.chains((*rays, replace(rays[0], region=1))))
        self.assertFalse(self.chains((*rays[:-1], replace(rays[-1], trace=11, cell=rays[-2].cell))))
        self.assertFalse(self.chains((*rays[:-1], replace(rays[-1], trace=10, cell=Box(5, 410, 15, 420)))))
        self.assertFalse(self.chains(rays, maximum=120))  # midline alone fits, full transverse guard fails
        self.assertFalse(self.chains(rays, maximum=140))

    def test_strip_cannot_supply_a_missing_region_or_relabel_a_chain(self):
        chains = self.chains(self.rays)
        texture = PairedPartitionTexture((), ('00',)*3, self.rays, strip_samples=('00',)*5, strip_chains=chains)
        paths = _strip_scene_chains(self.rays, 3, PositiveInterval.exact(100), 100, 3, retain_cells=True)
        sites = tuple(tuple(self.rays.index(r) for r in row) for row in paths)
        mapped = replace(texture, strip_chain_sites=sites)
        for bad in (sites[:1], (sites[0], sites[0]), (sites[0], (0, 1, 999))):
            with self.assertRaises(ValueError):
                replace(mapped, strip_chain_sites=bad)
        self.assertEqual(texture.bound_rays, self.rays)
        self.assertEqual({r.region for r in texture.bound_rays if r.ordinal == 3}, {0, 1})
        self.assertFalse(texture.ends)
        with self.assertRaises(ValueError):
            replace(texture, strip_chains=(chains[0], chains[0]))
        with self.assertRaises(ValueError):
            replace(texture, strip_chains=(chains[0][::-1], chains[1]))
        with self.assertRaises(ValueError):
            replace(texture, strip_chains=(chains[0],))
        with self.assertRaises(ValueError):
            replace(texture, strip_samples=())
        with self.assertRaises(ValueError):
            replace(texture, strip_chains=(tuple(map(str, chains[0])), chains[1]))

    def test_each_original_peak_needs_its_own_interior_on_the_same_trace(self):
        rays = self.rays[3:6]
        traces = tuple(r.trace for r in rays)
        edge = NS(transition_ids=tuple(ObservationId(f"peak-{i}") for i in traces), trace_coordinates_px=traces)
        part = NS(ordinal=2, original_trace_bounds=tuple((i, FiniteInterval(201, 307)) for i in traces))

        def supported(cells, *, high=False, guard=3):
            peak = FiniteInterval(280, 285) if high else FiniteInterval(215, 220)
            positions = {k: (t, peak) for k, t in zip(edge.transition_ids, traces, strict=True)}
            roles = NS(positions_by_transition=positions, original_scene_rays=cells)
            return _same_trace_interiors(roles, part, edge, high, guard)

        self.assertTrue(supported(rays))
        self.assertTrue(supported(rays, high=True))
        self.assertFalse(supported(rays[:-1]))
        self.assertFalse(supported(rays, guard=28))
        for change in (dict(scene_parent_id=rays[1].scene_parent_id), dict(ordinal=1),
                       dict(cell=rays[0].cell), dict(separate_from_stock=False),
                       dict(cell=Box(85, 219, 95, 230)), dict(cell=Box(85, 295, 95, 305))):
            self.assertFalse(supported((*rays[:2], replace(rays[-1], **change))))


class PairedStockRidgeTest(unittest.TestCase):
    def setUp(self):
        self.plan = OpticalStockCorePlan((800, 72), (300, 304), (20, 35, 50), 3, (12, 16, 3))
        self.rgb = np.full((4, 72, 3), 5000, dtype=np.uint16)
        self.rgb[:, :8] = self.rgb[:, -8:] = 60000
        self.rgb[:, 14:16, 2] = 6000
        self.stock = np.all(self.rgb == 5000, axis=2)
        self.connected = self.stock.copy()
        self.connected[:, :16] = False
        self.rail = NativeOpticalRailSide((7, 9), 6, (60000,)*3, (60000,)*3)

    def contacts(self, pixels, work=None, step=1):
        return _ridge_run(self.plan, pixels[:, ::step], self.connected[:, ::step], self.stock[:, ::step],
            (self.rail,)*2, (60000,)*3, range(4), work or budget())

    def test_rail_and_two_stock_flanks_need_a_continuous_spectral_ridge(self):
        work = budget()
        contact = self.contacts(self.rgb, work)
        self.assertEqual(contact, tuple((i, 16, 8) for i in range(4)))
        self.assertEqual(self.contacts(self.rgb, step=-1), tuple((i, 8, 16) for i in range(4)))
        broken = self.rgb.copy()
        broken[-1, 14:16] = 5000
        self.assertEqual(self.contacts(broken), contact[:3])
        self.assertEqual(self.contacts(broken, step=-1), tuple((i, 8, 16) for i in range(3)))
        self.assertFalse(self.contacts(self.rgb, budget(work.steps[0].value_visit_bound-1)))
        self.assertFalse(self.contacts(self.rgb, budget(sum(s.value_visit_bound for s in work.steps)-1)))
        self.assertFalse(self.connected[:, :16].any())
        for column, value in ((14, (5000,)*3), (15, (60000,)*3), (0, (1,)*3), (-1, (1,)*3)):
            changed = self.rgb.copy()
            changed[1, column] = value
            self.assertFalse(self.contacts(changed))
        changed = self.rgb.copy()
        changed[1::2, 14:16] = (6000, 5000, 5000)
        self.assertFalse(self.contacts(changed))
        self.stock[:, 11] = False
        self.assertFalse(self.contacts(self.rgb))

    def test_original_component_must_connect_around_each_hole_without_filling_it(self):
        def read(pixels, work=None, step=1):
            classified = np.all(pixels == 5000, axis=2)
            return _component_ridge(self.plan, pixels[:, ::step], self.connected[:, ::step], classified[:, ::step],
                (self.rail,)*2, (60000,)*3, range(4), work or budget())
        rgb = self.rgb.copy()
        rgb[1, 11] = 4900
        work = budget()
        mask, first, last, left, right = read(rgb, work)
        self.assertEqual((first, last, left, right), (0, 2, 16, 64))
        self.assertFalse(mask[1, 11])
        self.assertTrue(mask[:3, 14:16].all())
        self.assertFalse(mask[3, 14:16].any())
        self.assertTrue(np.array_equal(read(rgb, step=-1)[0][:, ::-1], mask))
        self.assertIsNone(read(rgb, budget(work.steps[0].value_visit_bound-1)))
        for col, color in ((11, 4900), (14, 5100), (15, 60000), (-1, 4900)):
            changed = rgb.copy()
            changed[:, col] = color
            self.assertIsNone(read(changed))
        rgb[1, 14:16] = (6000, 5000, 5000)
        self.assertIsNone(read(rgb))


class TerminalRibbonTest(unittest.TestCase):
    def setUp(self):
        self.traces = tuple(range(10, 251, 30))
        self.cores = ((300, 340), (630, 670))
        self.cells = tuple((ObservationId(str(i)), Box(x, y, x+20, y+20)) for i, (x, y) in enumerate(
            ((30, 160), (110, 160), (220, 160), (30, 760), (135, 720), (105, 760))))
        self.source = np.full((990, 270, 3), 24000, np.uint16)
        for _, b in self.cells[-2:]:
            self.source[b.top:b.top+10, b.left:b.left+10] = 46000
            self.source[b.top+10:b.bottom, b.left+10:b.right] = 46000
        self.query = NS(trace_positions_px=self.traces, boundary_axis=BoundaryAxis.Y,
                        boundary_axis_scale_px_per_mm=PositiveInterval.exact(80.))
        self.walls = (NS(sides=(NS(outward_rgb_minimum=(61000,)*3),)*2),)*2

    def read(self, pixels, saved=None, work=None):
        content = NS(occupied_cell_count=len(self.cells),
                     observations=[NS(observation_id=k, source_cells=(b,)) for k, b in self.cells])
        return measure_terminal_ribbons(pixels, self.source.shape[:2], self.query,
            NS(frame_width_px=NS(minimum=260)), content, self.cores, self.walls,
            np.array([[5000]*3]), np.array([[1., 0., 0., -5000.]]), work or budget(), saved)

    def test_two_disjoint_parents_required_and_no_replacement_for_an_empty_photo(self):
        def plan(cells):
            return _ribbon_plan(cells, self.traces, self.cores, 260, 270, 10)

        self.assertEqual(len(plan(self.cells)), 2)
        self.assertIsNone(plan(self.cells[:-1]))
        self.assertIsNone(plan(self.cells[:3]))
        key, box = self.cells[-2]
        self.assertIsNone(plan(self.cells[:-1]+((key, self.cells[-1][1]),)))
        self.assertIsNone(plan(self.cells[:-1]+((self.cells[-1][0], replace(box, left=105, right=125)),)))
        self.assertEqual(plan(self.cells+((ObservationId('other'), Box(210, 740, 230, 760)),)), ())

    def test_each_original_pixel_and_original_parent_survives_replay(self):
        work = budget()
        ribbons = self.read(self.source, work=work)
        self.assertIsNotNone(ribbons)
        self.assertEqual(tuple(r.parent for r in ribbons), tuple(p for p, _ in self.cells[-2:]))
        self.assertEqual(self.read(None, NS(ribbons=ribbons)), ribbons)
        self.assertIsNone(self.read(self.source, work=budget(sum(s.value_visit_bound for s in work.steps)-1)))
        with self.assertRaises(ValueError):
            self.read(None, NS(ribbons=ribbons[:-1]))
        for code in (5000, 61000):
            changed = self.source.copy()
            changed[730, 189] = code
            self.assertIsNone(self.read(changed))
        # A smooth connection alone never supplies the original 2-D texture.
        self.assertIsNone(self.read(np.full_like(self.source, 24000)))
        strip = PairedStripRead((ObservationId('out'), ObservationId('in')), Box(10, 20, 250, 80),
            (ObservationId('a'), ObservationId('b')), (ObservationId('c'), ObservationId('d')),
            ((90, 110), (310, 330), (640, 660)), ((304, 336), (634, 666)), self.cores,
            (((130, 310, 330),), ((130, 640, 660),)), '00'*120, ribbons)
        one = ribbons[0]
        inventory = NS(original_medians=((one.target, one.parent, (24000.,)*3),))
        self.assertTrue(strip.valid_scene_cells(inventory, ((one.target, 2, one.parent),)))
        self.assertFalse(strip.valid_scene_cells(inventory, ((one.origin, 1, one.parent),)))
        inventory.original_medians = ((one.target, one.parent, (24001.,)*3),)
        self.assertFalse(strip.valid_scene_cells(inventory, ((one.target, 2, one.parent),)))
        with self.assertRaises(ValueError):
            replace(strip, ribbons=(one, one))
        with self.assertRaises(ValueError):
            replace(strip, cores=((300, 315), (630, 670)))
        with self.assertRaises(ValueError):
            replace(strip, zero_rgb_region=Box(10, 20, 250, 91))
        with self.assertRaises(ValueError):
            replace(strip, aggregate_ids=strip.aggregate_ids[:-1])
        with self.assertRaises(ValueError):
            replace(strip, windows=(strip.windows[0], ()))
