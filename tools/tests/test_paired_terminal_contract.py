from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from tools.regression.phase_output_validation import _validate_paired_roles
from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_paired_partition_texture import PairedScanEnd
from x5crop.detection.photo_geometry.native_paired_roles import paired_scanner_boundaries, registered_exterior_conflict
from x5crop.detection.photo_geometry.native_paired_terminal import (
    PairedTerminalRead, _at_departure, _crossing, _verify,
)


class PairedTerminalContract(unittest.TestCase):
    def setUp(self):
        self.lattice = (2, 5, 8, 11, 14)
        self.keys = tuple(map(ObservationId, ("band", "inner", "outer", "scanner")))
        self.pixels = np.full((50, 17, 3), 26000, dtype=np.uint16)
        self.pixels[15:29] = 1000
        # A bright seam and another piece of stock lie between the
        # separating strip and the scanner. Neither is the photo face.
        self.pixels[29:32] = 45000
        self.pixels[32:38, :12] = 1000
        self.pixels[38:] = 62000

    def read(self, high=True, *, override=None, spread=1.):
        window = self.pixels if high else self.pixels[::-1]
        box = Box(0, 0, 17, 50)
        contacts = ((10, 13),)*5
        profiles = _rgb_bytes(self.pixels[::-1][:20, self.lattice].transpose(1, 0, 2))
        end = PairedScanEnd(override or profiles, self.keys[-1], contacts)
        hull = np.asarray(paired_stock_color_planes(np.full((3, 3), 1000.)))
        at = 14.5 if high else 34.5
        inner = Record(effective_full_position_interval_px=FiniteInterval(at-spread, at+spread),
                       full_direction_interval_degrees=FiniteInterval.exact(0.), reference_trace_px=8.,
                       physical_line_region=PhysicalLineRegion(8., ((at, 0.),)))
        top = 4 if high else 42
        witnesses = tuple(GuardedSceneRay(3 if high else 1, t, ObservationId(f"cell:{i}"),
            Box(t-1, top, t+2, top+4), i, _rgb_bytes(window[top:top+4, t]), True)
            for i, t in enumerate(self.lattice[::2]))
        points = tuple(Record(trace_coordinate_px=t, physical_position_interval_px=FiniteInterval(at-1, at+1))
                       for t in self.lattice[::2])
        outside = tuple(Record(trace_coordinate_px=t, canonical_coordinate_px=37.5 if high else 11.5)
                        for t in self.lattice)
        return _verify(window, box, high, 50, self.lattice, end, hull, witnesses, inner, points, outside, 2, 5, 1)

    def test_only_one_crossing_and_original_inner_contacts_in_both_directions(self):
        self.assertEqual([cut for _, _, cut in self.read()], [15]*3)
        self.assertEqual([cut for _, _, cut in self.read(False)], [35]*3)
        self.assertFalse(self.read(spread=15.))
        with self.assertRaises(ValueError):
            self.read(override="0"*(12*5*20))
        self.pixels[15:29, 6] = 26000
        self.assertFalse(self.read())
        self.assertIsNone(_crossing(np.eye(6, dtype=bool)))
        self.assertIsNone(_crossing(np.array([[True]*4, [False]*4, [True]*4])))

    def test_wrong_sign_in_one_channel_and_interior_witness_on_wrong_side(self):
        self.pixels[:15, 7:10, 0] = 500
        self.assertFalse(self.read())
        self.pixels[:15, 7:10, 0] = 26000
        self.pixels[:15, 7:10] = 1000
        self.assertFalse(self.read())

    def test_departure_must_include_actual_peak_and_remain_inside_raw_interval(self):
        point = Record(trace_coordinate_px=2, canonical_coordinate_px=30., physical_position_interval_px=FiniteInterval(21., 37.))
        self.assertTrue(_at_departure((point,), {2: (30., 37.)}))
        self.assertFalse(_at_departure((point,), {2: (31., 37.)}))
        self.assertFalse(_at_departure((point,), {2: (30., 38.)}))

    def test_conflict_requires_all_unshifted_variants_and_registered_report(self):
        read = PairedTerminalRead(True, *self.keys, Box(0, 0, 17, 50), _rgb_bytes(self.pixels), self.read())
        scanner = self.keys[-1]
        line = Record(observation_id=scanner, physical_line_region=PhysicalLineRegion(8., ((37.5, 0.),)),
                      reference_trace_px=8., sequence_connection_constraint=None,
                      physical_position_offset_px=FiniteInterval.exact(0.))
        binding = Record(observation_id=scanner, line_evidence=line)
        def fit(direction=1, bound=binding):
            return Record(template=Record(count=3, direction=direction),
                          role_bindings=((None,)*5 + (bound,))[::direction])

        def check(*members, limit=2000, strip=read):
            return registered_exterior_conflict(paired_scanner_boundaries((strip,)), members,
                                                {scanner: line}, work_limit=limit)
        conflict, cost = check(fit(), fit())
        self.assertEqual(conflict.role_index, 5)
        self.assertEqual(check(fit(-1))[0].role_index, 0)
        self.assertIsNone(check(fit(), fit(), limit=cost-1)[0])
        self.assertIsNone(check(fit(), fit(bound=None))[0])
        self.assertIsNone(check(fit(), strip=replace(read, inner_contacts=()))[0])
        parent = Record(record_ordinal=1, input_fit=fit(), projected_fit=None)
        member = Record(scope_id="scope", record_ordinal=1, compartment_role_conflicts=(conflict,),
                        adjacency_propagation=None, stock_band_completion=None, local_fit=fit(),
                        phase_assessment=None, projection_snapshot=None,
                        work=Record(native_compartment_check_work_units=cost))
        proof = Record(scopes=(Record(scope_id="scope", members=(parent,)),), members=(member,))
        divider = Record(connected_optical=Record(paired_texture=Record(terminal_reads=(read,))),
                         roles=Record(direction=1), partition=Record(compartments=(1, 2, 3)))
        def replay():
            _validate_paired_roles(proof, divider, ({"observation_id": scanner},), lambda row, cls: line)
        replay()
        member.compartment_role_conflicts = (replace(conflict, role_index=0),)
        with self.assertRaises(ValueError):
            replay()
        member.compartment_role_conflicts = (conflict,)
        divider.connected_optical = None
        divider.separated_scenes = Record(chain=self.keys)
        divider.roles.paired_scene_parents = self.keys
        # A complete interior scene order grants no scanner contact.
        with self.assertRaisesRegex(ValueError, "original texture and stock reads"):
            replay()
        line.physical_position_offset_px = FiniteInterval.exact(1.)
        self.assertIsNone(check(fit())[0])
