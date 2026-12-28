from dataclasses import dataclass, replace
from types import SimpleNamespace
import unittest

from tools.tests.template_test_support import phase_edge, phase_separator
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, WorkspaceExtent
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryEvidenceState
from x5crop.detection.photo_geometry.observation_types import (
    SeparatorMaterialPolarity, SeparatorMaterialRegionState,
)
from x5crop.detection.photo_geometry.template_material_pair import _domains, measure_material_pair
from x5crop.detection.photo_geometry.template_initial_projection import material_pair_candidate
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse
from x5crop.detection.photo_geometry.template_phase_model import PhaseCandidateProjectionOutcome


@dataclass(frozen=True)
class Strip:
    role_bindings: tuple
    model_full_role_intervals_px: tuple
    template: object
    adjacency_relations: tuple = ()
    calibrated_nominal_grid_fit_state: object = None


def _edge(name, x, polarity):
    return replace(phase_edge(name, x), polarity=polarity, canonical_direction_degrees=0.,
        fit_direction_interval_degrees=FiniteInterval.exact(0.), full_direction_interval_degrees=FiniteInterval.exact(0.),
        physical_line_region=PhysicalLineRegion(10., ((x, 0.),)),
        transition_ids=tuple(ObservationId(f"peak:{name}:{i}") for i in range(3)))


def _binding(edge):
    return SimpleNamespace(observation_id=edge.observation_id, use=SequenceBindingUse.PHASE_ANCHOR,
        full_position_interval_px=edge.full_position_interval_px, line_evidence=SimpleNamespace(
            physical_line_region=edge.physical_line_region, reference_trace_px=edge.reference_trace_px,
            sequence_connection_constraint=None, physical_position_offset_px=FiniteInterval.exact(0.)))


def _strip(direction=1):
    left, right, other = _edge("end", 188., -1), _edge("start", 204., 1), _edge("other", 212., -1)
    dark = phase_separator("stock", left, right, FiniteInterval(15., 17.))
    light = phase_separator("glint", right, other, FiniteInterval(7., 9.), material_polarity=SeparatorMaterialPolarity.LIGHT)
    light = replace(light, evidence_state=BoundaryEvidenceState.CONTRADICTION, material_support_region_count=1,
        material_regions=tuple(r if not i else replace(r, state=SeparatorMaterialRegionState.TONE_UNRESOLVED)
                               for i, r in enumerate(light.material_regions)))
    edges = left, right, other
    peaks = {key: (t, edge.full_position_interval_px) for edge in edges
             for key, t in zip(edge.transition_ids, edge.trace_coordinates_px, strict=True)}
    limits = tuple(FiniteInterval(100.*k, 100.*k+90.) for k in range(4))
    parts = tuple(SimpleNamespace(source_normal_extent_px=limit, original_trace_bounds=(0, 10, 20)) for limit in limits)
    raster = SimpleNamespace(scene_parents=("texture",), ends=SimpleNamespace(photo_limits=limits, shared_contacts=()),
        confirmed=tuple(SimpleNamespace(ordinal=i, cell=SimpleNamespace(top=t, bottom=t+10)) for i, t in ((2, 145), (3, 245))))
    divider = SimpleNamespace(connected_optical=SimpleNamespace(raster_texture=raster), width_axis=BoundaryAxis.X,
        roles=SimpleNamespace(direction=direction, compartments=parts, positions_by_transition=peaks),
        partition=SimpleNamespace(unassigned=(), compartments=parts))
    role = 4 if direction > 0 else 3
    conflict = SimpleNamespace(role_index=role, observation_id=other.observation_id, state=EvidenceState.CONTRADICTED,
                               blocking_material_conflict_ids=(light.observation_id,))
    authority = SimpleNamespace(facts=(conflict,), state=EvidenceState.CONTRADICTED)
    bindings = (_binding(_edge("outside", 3., 1)), None, None, _binding(left), _binding(other), None, None, None)
    fit = Strip(bindings[::direction], tuple(None if b is None else b.full_position_interval_px for b in bindings)[::direction],
                SimpleNamespace(count=4, direction=direction))
    return fit, authority, divider, edges, (light, dark), WorkspaceExtent(400, 21)


class MaterialPairContractTest(unittest.TestCase):
    def test_terminal_keeps_the_full_sensor_line_and_every_raw_peak_separately_from_the_product(self):
        _, _, divider, edges, _, extent = _strip()
        roles = divider.roles
        edge = replace(edges[0], full_direction_interval_degrees=FiniteInterval(-3., 3.),
                       physical_line_region=PhysicalLineRegion(10., ((188., .02), (188., -.02))))
        # An isolated measured peak outside the joint line still has priority.
        key = edge.transition_ids[-1]
        roles.positions_by_transition[key] = (20, FiniteInterval(188., 188.6))
        for axis, shape in ((BoundaryAxis.X, extent), (BoundaryAxis.Y, WorkspaceExtent(21, 400))):
            full, joint = _domains(edge, roles, shape, axis, terminal=True)
            self.assertEqual(joint, FiniteInterval(187.3, 189.1))
            self.assertGreater(full.maximum, joint.maximum)
            self.assertLess(full.minimum, joint.minimum)
            self.assertEqual(_domains(edge, roles, shape, axis), (full, None))
        del roles.positions_by_transition[key]
        self.assertEqual(_domains(edge, roles, extent, BoundaryAxis.X, terminal=True), (None, None))

    def test_hold_out_both_photos_but_retain_both_light_faces_and_the_dark_wall(self):
        for direction in (-1, 1):
            args = _strip(direction)
            fit, _, divider, edges, _, _ = args
            pair = measure_material_pair(*args)
            self.assertEqual(pair.first_ordinal, 2)
            self.assertEqual(pair.limits, divider.connected_optical.raster_texture.ends.photo_limits[1:3][::direction])
            self.assertEqual({e[1] for e in pair.edges}, {e.observation_id for e in edges})
            self.assertEqual(pair.seed(fit).role_bindings[2:6], (None,)*4)
            self.assertEqual(sum(b is not None for b in fit.role_bindings), 3)
            self.assertEqual(sum(b is not None for b in pair.seed(fit).role_bindings), 1)
            with self.assertRaises(ValueError):
                replace(pair, edges=tuple(e for e in pair.edges if e[1] != edges[1].observation_id))
            for anchors, rank, valid in [((0, 1, 6), 3, True), ((0, 3, 6), 3, False), ((0, 1), 3, False),
                                         ((0, 1, 6), 2, False)]:
                grid = SimpleNamespace(phase_anchor_role_indices=anchors, retained_direct_constraint_rank=rank)
                self.assertEqual(pair.independently_positioned(replace(fit, calibrated_nominal_grid_fit_state=grid)), valid)

    def test_only_an_internal_wall_without_contact_and_with_visible_content_can_support_both(self):
        fit, authority, divider, edges, bands, extent = _strip()
        for missing in (bands[:1], bands[1:], bands + bands[1:]):
            self.assertIsNone(measure_material_pair(fit, authority, divider, edges, missing, extent))
        raster = divider.connected_optical.raster_texture
        raster.ends.shared_contacts = ((2, FiniteInterval(190., 200.)),)
        self.assertIsNone(measure_material_pair(fit, authority, divider, edges, bands, extent))
        raster.ends.shared_contacts = ()
        raster.confirmed[-1].cell.top = 211
        self.assertIsNone(measure_material_pair(fit, authority, divider, edges, bands, extent))

    def test_missing_peak_crossing_peak_and_outside_initial_bound_each_block(self):
        for peak in (None, FiniteInterval(199., 200.)):
            args = _strip()
            _, _, divider, edges, _, _ = args
            peaks = divider.roles.positions_by_transition
            key = edges[1].transition_ids[1]
            if peak is None:
                del peaks[key]
            else:
                peaks[key] = (10, peak)
            self.assertIsNone(measure_material_pair(*args))
        fit, *rest = _strip()
        changed = list(fit.model_full_role_intervals_px)
        changed[3] = FiniteInterval(187., 191.)
        self.assertIsNone(measure_material_pair(replace(fit, model_full_role_intervals_px=tuple(changed)), *rest))

    def test_no_retry_for_other_failures_or_failed_admission(self):
        fit, _, divider, *_ = _strip()
        scope = SimpleNamespace(scope_id="original", projection_evaluated=True, bound_exceeded=False,
            source_domain=SimpleNamespace(native_ordinal_roles=divider.roles), phase_authority_px=None,
            phase_anchor_authority_ceiling=None, adjacency_relations=(), input_context=SimpleNamespace(
            sequence_measurement_query_ids=("registered",), separator_phase_support_ids=(), separator_center_source_ids=()))
        member = SimpleNamespace(input_fit=fit, input_residual_compatible=False, holder_admitted=True,
            source_domain_admitted=True, phase_anchor_ceiling_satisfied=True, projected_fit=None,
            projection=SimpleNamespace(outcome=PhaseCandidateProjectionOutcome.DIRECT_ROLE_CONTRADICTION))
        self.assertTrue(material_pair_candidate(scope, member, scope))
        member.holder_admitted = False
        self.assertFalse(material_pair_candidate(scope, member, scope))
        member.holder_admitted = True
        member.projection.outcome = PhaseCandidateProjectionOutcome.ADJACENCY_MATERIAL_CONFLICT
        self.assertFalse(material_pair_candidate(scope, member, scope))
