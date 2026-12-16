"""Keep a measured scanner exit separate from a true photo ending and a blank exposure."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from tools.tests.test_terminal_sequence_review import _example
from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.native_material_compartments import NativeMaterialCompartment
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.native_paired_roles import InteriorSceneSideRead
from x5crop.detection.photo_geometry.native_scan_end import _signed_faces, scan_end_cores
from x5crop.detection.photo_geometry.native_scan_end_model import ScanEndFaces
from x5crop.detection.photo_geometry.template_scan_sequence import (
    ScanEndSelection, _crosses_leader, covers_scan_end, scan_end_cost, scan_end_members,
)


def _faces(starts):
    return ScanEndFaces((430, 50), ObservationId('entrance'), ObservationId('opaque'),
        starts, ObservationId('scanner'), ((114, 118), (234, 238), (354, 358)),
        tuple(FiniteInterval.exact(x) for x in (120, 240, 360)), (4, 109), 1)


def _original():
    scope, _ = _example()
    member = scope.members[2]
    line = Record(physical_position_offset_px=FiniteInterval.exact(0), sequence_connection_constraint=None,
                  fit_direction_interval_degrees=FiniteInterval(-1, 1))

    def with_lines(fit):
        bindings = tuple(None if b is None else Record(
            observation_id=b.observation_id, evidence_group_id=b.evidence_group_id, binding_support_id=b.binding_support_id,
            correlated_binding_group_ids=(), full_position_interval_px=b.full_position_interval_px, use=b.use,
            line_evidence=line) for b in fit.role_bindings)
        return Record(template=fit.template, role_bindings=bindings, adjacency_relations=fit.adjacency_relations,
                      model_role_positions_px=fit.model_role_positions_px)

    member.input_fit = with_lines(member.input_fit)
    member.projected_fit = with_lines(member.projected_fit)
    faces = _faces(tuple(b.observation_id for b in member.input_fit.role_bindings[::2]))
    parts, sides, cells = [], [], []
    for ordinal, y in enumerate((125, 245, 365), 1):
        span = FiniteInterval(y-8, min(429, y+100))
        start = len(cells)
        for high in (False, True):
            top = y+40*high
            indices = tuple(range(len(cells), len(cells)+3))
            cells.extend((Box(x, top, x+5, top+5), region) for region, x in enumerate((2, 18, 33)))
            sides.append(InteriorSceneSideRead(ordinal, high, indices))
        parts.append(NativeMaterialCompartment(ordinal, span, tuple((i, span) for i in range(5)),
                                               tuple(range(start, len(cells)))))
    roles = NativeOrdinalRoleEvidence(1, tuple(parts), tuple(cells),
        tuple(ObservationId(f'cell:{i}') for i in range(len(cells))), (), allow_scene_role_refutation=False,
        connected_scene_sides=tuple(sides), scan_end_faces=faces)
    return member, replace(scope.source_domain, native_ordinal_roles=roles)


class ScanEndSequenceTest(unittest.TestCase):
    def test_ordinary_crop_has_no_extra_phase_input_or_work_requirement(self):
        self.assertEqual(scan_end_cost((), Record(source_domain=None)), (0, 0))
        self.assertEqual(scan_end_cost((), Record(source_domain=Record(native_ordinal_roles=None))), (0, 0))

    def test_full_width_must_be_impossible_even_with_tilt(self):
        member, domain = _original()
        faces = domain.native_ordinal_roles.scan_end_faces
        template = member.projected_fit.template
        self.assertTrue(faces.clips_last_photo(template))
        self.assertFalse(replace(faces, source_shape=(460, 50)).clips_last_photo(template))
        self.assertFalse(replace(faces, source_shape=(430, 400)).clips_last_photo(template))
        with self.assertRaises(ValueError):
            replace(faces, photo_start_ids=faces.photo_start_ids[:-1])
        with self.assertRaises(ValueError):
            replace(faces, scanner_end_id=faces.photo_start_ids[0])

    def test_same_channel_must_support_both_windows_on_every_original_ray(self):
        low = np.full((6, 3), 1000, dtype=np.uint16)
        high = low + [0, 500, 0]
        pixels = np.vstack((low, high, low, high))
        rays = ((1, 2, 8, 12, 1), (1, 6, 8, 12, 1))
        self.assertTrue(_signed_faces(pixels, rays, 20, (3, 6, 1)))
        pixels[-6:] = high[:, [1, 0, 2]]
        self.assertFalse(_signed_faces(pixels, rays, 20, (3, 6, 1)))
        pixels[-6:] = high
        pixels[-6:-3] = low[:3]
        self.assertFalse(_signed_faces(pixels, rays, 20, (3, 6, 1)))

    def test_ambiguous_darkest_run_and_unpaid_curve_are_not_evidence(self):
        work = Record(reserve=lambda *args, **kw: True)
        template = Record(count=3, direction=1, frame_width_px=Record(minimum=90),
                          gap_prior_px=Record(maximum=35), pitch_px=Record(maximum=145))
        runs = ((100, 122), (220, 242), (340, 362))
        windows = ((2, 226, 230),)
        ordinary = ((104, 110), (226, 232), (344, 350))
        profile = np.full((3, 200, 3), 6000, dtype='<u4')

        def plan():
            return scan_end_cores((400, 60), template, runs, profile.tobytes().hex(), (2, 21, 39),
                                  windows, ordinary, (4, 6, 2), work)

        self.assertFalse(plan())
        profile[:, 53:56] = 500
        profile[:, 173:176] = 500
        self.assertEqual(plan(), ((106, 112), (226, 232), (346, 352)))
        work.reserve = lambda *args, **kw: False
        self.assertFalse(plan())

    def test_one_extra_survivor_blocks_the_whole_sequence(self):
        member, domain = _original()
        other = Record(**vars(member))
        other.record_ordinal = 4
        self.assertEqual(scan_end_members((member, other), domain, {}, projected=True), (2, 4))
        other.holder_admitted = True
        self.assertFalse(scan_end_members((member, other), domain, {}, projected=True))
        other.holder_admitted = False
        other.input_fit = Record(**vars(member.input_fit))
        other.input_fit.role_bindings = (*member.input_fit.role_bindings[:-2], None, None)
        self.assertFalse(scan_end_members((member, other), domain, {}, projected=True))

    def test_scanner_edge_alone_cannot_refute_a_photo_or_blank(self):
        member, domain = _original()
        faces = domain.native_ordinal_roles.scan_end_faces
        fit = member.input_fit
        scanner = Record(observation_id=faces.scanner_end_id, line_evidence=fit.role_bindings[0].line_evidence)
        old = Record(template=fit.template, role_bindings=(None,)*5 + (scanner,),
                     model_full_role_intervals_px=(FiniteInterval(20, 75),))
        self.assertTrue(_crosses_leader((old,), faces))
        uncertain = Record(**vars(old))
        uncertain.model_full_role_intervals_px = (FiniteInterval(20, 108),)
        self.assertFalse(_crosses_leader((old, uncertain), faces))
        scanner.observation_id = faces.opaque_end_id
        self.assertFalse(_crosses_leader((old,), faces))

    def test_every_original_cell_and_the_actual_source_end_must_be_protected(self):
        member, domain = _original()
        fit = member.projected_fit
        proof = ScanEndSelection('scope', (('scope', (2,)),))
        admission = Record(source_domain=domain, original_source_domain_admitted=True,
            current_source_domain_admitted=True, original_model_role_positions_px=fit.model_role_positions_px,
            current_model_role_positions_px=fit.model_role_positions_px, original_holder_admitted=False,
            current_holder_admitted=False, original_geometry_fingerprint='same', current_geometry_fingerprint='same',
            holder_span_px=FiniteInterval(0, 429))
        outputs = []
        for y in (120, 240, 360):
            rect = ((y, 0), (y+100, 0), (y+100, 40), (y, 40))
            outputs.append(Record(source_extent=domain.source_extent, sampling_authority_box=domain.sampling_authority_box,
                                  mandatory_source_footprint=rect, requested_source_footprint=rect))
        self.assertTrue(covers_scan_end(proof, admission, fit, outputs))
        outputs[-1].requested_source_footprint = ((360, 0), (429, 0), (429, 40), (360, 40))
        self.assertFalse(covers_scan_end(proof, admission, fit, outputs))
        outputs[-1].requested_source_footprint = outputs[-1].mandatory_source_footprint
        outputs[0].mandatory_source_footprint = outputs[1].mandatory_source_footprint
        self.assertFalse(covers_scan_end(proof, admission, fit, outputs))
        with self.assertRaises(ValueError):
            ScanEndSelection('scope', (('scope', (2, 2)),))
