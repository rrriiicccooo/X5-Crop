"""Independent native W stays distinct from measured-gap-conditioned W."""

from copy import deepcopy
from dataclasses import replace
import unittest

from tools.regression.report_sequence_validation import _validate_source_frame_width_authority
from tools.regression.report_validation import (
    _read_common_proof, _validate_source_width_chain_work, _validate_connected_source_width_provenance,
)
from tools.tests.source_scale_fixture_support import shared_source_geometry
from tools.tests.template_test_support import phase_edge, phase_template
from tools.tests import test_template_frame_width_contract as width_fixtures
from x5crop.detection.photo_geometry.template_frame_width import (
    SourceFrameWidthAuthority, SourceFrameWidthAuthorityFailureKind, calibrate_source_frame_width,
)
from x5crop.detection.photo_geometry.template_model import SeparatorRelation, SeparatorRelationKind, SequenceBindingUse
from x5crop.detection.photo_geometry.template_phase_competition import fit_template_phase
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from x5crop.formats import FramePhysicalSpec
from x5crop.report.read_models import typed_read_model


def _fixture():
    edges = tuple(phase_edge(f"component-edge:{index}", coordinate)
                  for index, coordinate in enumerate((40., 140., 160., 260., 280., 380.)))
    phase = fit_template_phase(edges, phase_template(3))
    bindings = list(phase.best.role_bindings)
    bindings[1] = replace(bindings[1], use=SequenceBindingUse.LOCAL_REFINEMENT)
    relation = SeparatorRelation(1, SeparatorRelationKind.NORMAL, FiniteInterval(-1., 1.), 0.,
        ObservationId("component-separator:1"), edges[1].observation_id, edges[2].observation_id,
        FiniteInterval(19., 21.), 20.)
    phase = replace(phase, best=replace(phase.best, role_bindings=tuple(bindings), adjacency_relations=(relation,)))
    phase = width_fixtures.TemplateFrameWidthContractTest._with_selected_width_prerequisites(phase, edges)
    facts = tuple(replace(fact, trace_coordinates_px=edges[fact.role_index].trace_coordinates_px,
                  bases=(), state=EvidenceState.UNAVAILABLE) if fact.role_index == 1 else
                  replace(fact, trace_coordinates_px=edges[fact.role_index].trace_coordinates_px)
                  for fact in phase.direct_role_binding_authority.facts)
    phase = replace(phase, direct_role_binding_authority=replace(phase.direct_role_binding_authority,
        facts=facts, state=EvidenceState.UNAVAILABLE, unsupported_role_indices=(1,), reason="weak native end"))
    source = shared_source_geometry(FramePhysicalSpec(10., 24., None),
        PositiveInterval.exact(10.), PositiveInterval.exact(10.))
    return source, phase, edges


class SourceWidthComponentContractTest(unittest.TestCase):
    def test_gap_parent_is_retained_even_without_a_direct_coordinate_row(self):
        source, phase, edges = _fixture()
        _, width = calibrate_source_frame_width(source, phase, edges)
        self.assertEqual(width.state, EvidenceState.SUPPORTED)
        self.assertNotIn(edges[1].observation_id, width.observation_ids)
        self.assertIn(edges[1].observation_id, width.measurement_parent_observation_ids)
        self.assertEqual(tuple(item.relation_ordinal for item in width.lattice_gap_dependencies), (1,))
        self.assertEqual(width.lattice_gap_dependencies[0].dependent_role_indices, (2, 3, 4, 5))
        component = width.native_complete_width_component
        self.assertEqual(tuple(pair.frame_ordinal for pair in component.pairs), (2, 3))
        self.assertTrue(component.is_width_independent)
        self.assertNotIn(edges[1].observation_id, component.observation_ids)
        self.assertTrue(width.matches_placement(phase.best))
        self.assertEqual(phase.direct_role_binding_authority.unsupported_role_indices, (1,))

    def test_source_width_cannot_be_reused_after_a_prefix_parent_changes_or_disappears(self):
        source, phase, edges = _fixture()
        _, width = calibrate_source_frame_width(source, phase, edges)
        widened = replace(phase.best.adjacency_relations[0], signed_gap_interval_px=FiniteInterval(18., 22.))
        self.assertFalse(width.matches_placement(replace(phase.best, adjacency_relations=(widened,))))
        omitted = replace(width, lattice_gap_dependencies=())
        self.assertFalse(omitted.matches_placement(phase.best))

    def test_native_component_retains_all_donor_widths_as_a_hull(self):
        source, phase, edges = _fixture()
        _, width = calibrate_source_frame_width(source, phase, edges)
        component = width.native_complete_width_component
        pairs = tuple(replace(pair, end_full_px=FiniteInterval(
            pair.end_full_px.minimum + offset, pair.end_full_px.maximum + offset))
            for pair, offset in zip(component.pairs, (-1., 1.), strict=True))
        varied = replace(component, pairs=pairs)
        self.assertAlmostEqual(varied.projection_px.minimum, 98.6)
        self.assertAlmostEqual(varied.projection_px.maximum, 101.4)
        with self.assertRaises(ValueError):
            replace(width, native_complete_width_component=replace(component, pairs=component.pairs[:1]))

    def test_width_filtered_role_admission_is_visible_and_not_independent(self):
        source, phase, edges = _fixture()
        _, width = calibrate_source_frame_width(source, phase, edges)
        component = width.native_complete_width_component
        pair = component.pairs[0]
        conditional = replace(pair.start_fact,
            width_excluded_material_conflict_ids=(ObservationId("material-alternative:1"),),
            conflict_exclusion_width_px=FiniteInterval(99., 101.))
        self.assertTrue(conditional.has_unconditional_coordinate_authority)
        self.assertFalse(conditional.has_width_independent_coordinate_authority)
        changed = replace(component, pairs=(replace(pair, start_fact=conditional), *component.pairs[1:]))
        self.assertFalse(changed.is_width_independent)
        self.assertEqual(changed.projection_px, component.projection_px)
        with self.assertRaises(ValueError):
            replace(conditional, conflict_exclusion_width_px=None)

    def test_previously_observed_axis_state_is_not_an_independent_prior(self):
        source, phase, edges = _fixture()
        _, width = calibrate_source_frame_width(source, phase, edges)
        component = width.native_complete_width_component
        observed = source.width_state.intersect_observed_extent(FiniteInterval(99., 101.),
            observation_ids=(ObservationId("previous-width:1"),))
        self.assertFalse(replace(component, input_width_state=observed).is_width_independent)

    def test_component_costs_are_reserved_without_raising_the_existing_limits(self):
        source, phase, edges = _fixture()
        _, width = calibrate_source_frame_width(source, phase, edges)
        self.assertGreater(width.evidence_retained_byte_bound, 0)
        self.assertGreater(width.evidence_value_visit_bound, 0)
        for kwargs in ({"maximum_temporary_bytes": width.evidence_retained_byte_bound - 1},
                       {"maximum_work_units": width.evidence_value_visit_bound - 1}):
            unchanged, failed = calibrate_source_frame_width(source, phase, edges, **kwargs)
            self.assertEqual(unchanged, source)
            self.assertEqual(failed.failure_kind, SourceFrameWidthAuthorityFailureKind.NATIVE_COMPONENT_WORK_BOUND_EXCEEDED)

    def test_report_replays_components_and_rejects_underreported_costs(self):
        source, phase, edges = _fixture()
        _, width = calibrate_source_frame_width(source, phase, edges)
        raw = typed_read_model(width)
        _validate_source_frame_width_authority(raw, read_proof=_read_common_proof)
        self.assertEqual(_read_common_proof(raw, SourceFrameWidthAuthority), width)
        work = {"source_width_chain_retained_bytes": width.evidence_retained_byte_bound,
                "source_width_chain_value_visit_bound": width.evidence_value_visit_bound}
        _validate_source_width_chain_work(raw, work)
        for key in work:
            with self.subTest(key=key), self.assertRaises(ValueError):
                _validate_source_width_chain_work(raw, {**work, key: work[key] - 1})
        changed = deepcopy(raw)
        changed["lattice_gap_dependencies"][0]["dependent_role_indices"].pop()
        with self.assertRaises(ValueError):
            _validate_source_frame_width_authority(changed, read_proof=_read_common_proof)

    def test_component_snapshot_cannot_borrow_or_enlarge_original_native_coordinates(self):
        source, phase, edges = _fixture()
        _, width = calibrate_source_frame_width(source, replace(phase, global_lattice_authority=None), edges)
        raw = typed_read_model(width)
        lane = {"source_frame_width_authority": raw, "measurement_work": {
            "source_width_chain_retained_bytes": width.evidence_retained_byte_bound,
            "source_width_chain_value_visit_bound": width.evidence_value_visit_bound},
            "observations": {"sequence_edges": typed_read_model(edges), "separator_bands": [],
                "outer_material_boundaries": []}}
        production = {"source_frame_width_authority": deepcopy(lane["source_frame_width_authority"])}
        _validate_connected_source_width_provenance(lane, production, [])
        changed = deepcopy(lane)
        changed["source_frame_width_authority"]["native_complete_width_component"]["pairs"][0]["start_full_px"]["minimum"] -= 2.
        with self.assertRaises(ValueError):
            _validate_connected_source_width_provenance(changed,
                {"source_frame_width_authority": deepcopy(changed["source_frame_width_authority"])}, [])
