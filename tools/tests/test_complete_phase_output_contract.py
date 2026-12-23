"""Counterexamples for complete membership and independent proof replay."""

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from tools.regression.phase_output_validation import assert_replayed_facts, validate_guarded_model_scene_sources
from tools.tests import test_template_phase_membership_contract as membership_fixture
from tools.tests.source_scale_fixture_support import shared_source_geometry
from tools.tests.template_test_support import phase_edge, placement_sequence, placement_template
from x5crop.domain import Box, EvidenceState, FiniteInterval, ObservationId
from x5crop.run_local_identity import run_local_id, source_identity_scope
from x5crop.detection.photo_geometry.template_phase_output import (
    CompletePhaseOutputProof, PhaseMemberOutputProof, PhaseMemberOutputGap, PhaseMemberOutputWork,
    MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS,
    _member_registration_ids,
    _member_work_units,
    _build_complete_phase_output,
    _contained_ordinal_witness_counts,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_guarded_lattice_scene import (
    GuardedModelSceneWitness, GuardedUnboundRoleRefutation, _angular_envelope, project_cell_box,
    refute_guarded_bound_roles,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.native_ordinal_role_evidence import NativeOrdinalRoleEvidence
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_raster_raw_guards import (
    RawDividerGuard, guarded_divider_hits_original_intervals,
)
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.domain import PositiveInterval
from x5crop.formats import FramePhysicalSpec


class CompletePhaseOutputContractTest(unittest.TestCase):
    def test_local_partition_uses_the_measured_source_and_its_own_member_work(self):
        from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as spec
        from x5crop.detection.photo_geometry.native_ordinal_role_evidence import local_binding_partition

        roles = NativeOrdinalRoleEvidence(1, (), (), (), ())
        inputs = SimpleNamespace(source_domain=SimpleNamespace(native_ordinal_roles=roles),
                                 scale_px_per_mm=PositiveInterval(24., 40.))
        evidence, guard = local_binding_partition(inputs)
        self.assertIs(evidence, roles)
        self.assertEqual(guard, spec.local_window_px(40.) // 2)
        inputs.scale_px_per_mm = None
        self.assertEqual(local_binding_partition(inputs), (None, None))
        self.assertEqual(local_binding_partition(None), (None, None))
        work = PhaseMemberOutputWork(native_compartment_check_work_units=23, local_partition_work_bound=521)
        self.assertEqual(_member_work_units(work, 6), 544)
        with self.assertRaises(ValueError):
            replace(work, local_partition_work_bound=-1)

    def test_registered_line_conflict_covers_every_peak_variant_and_original_scene(self):
        identity = ObservationId("boundary-edge:1")
        peaks = tuple(ObservationId(f"photo-transition:{n}") for n in range(3))
        raw = tuple(zip(peaks, (1, 9, 20), (FiniteInterval(19., 20.),) * 3, strict=True))
        rays = tuple(GuardedSceneRay(1, trace, ObservationId(f"cell:{region}"),
            Box(trace, 40, trace+3, 43), region, "", True) for region, trace in enumerate((3, 11, 18)))
        interval = FiniteInterval(18., 22.)
        angle = FiniteInterval(-1., 1.)
        region = PhysicalLineRegion(10., ((18., -.01), (22., .01)))
        edge = SimpleNamespace(observation_id=identity, reference_trace_px=10., full_position_interval_px=interval,
            full_direction_interval_degrees=angle, transition_ids=peaks, trace_coordinates_px=(1, 9, 20),
            measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE, sequence_connection_constraint=None,
            physical_line_region=region, position_protection_interval_px=None)
        line = SimpleNamespace(observation_id=identity, reference_trace_px=10., fit_direction_interval_degrees=angle,
            physical_position_offset_px=FiniteInterval.exact(0.), physical_line_region=region,
            sequence_connection_constraint=None)
        binding = SimpleNamespace(observation_id=identity, full_position_interval_px=interval, line_evidence=line)

        def run(*, positions=raw, readings=rays, alternate=binding, direction=1, limit=100000, model=interval,
                observed=edge, baseline=(), regional_width=None, relations=(), projected=False):
            count = 3 if regional_width is not None else 1
            parts = tuple(SimpleNamespace(source_normal_extent_px=FiniteInterval(0., 79.)) for _ in range(count))
            if regional_width is not None:
                readings = tuple(replace(r, ordinal=count) for r in readings)
            roles = NativeOrdinalRoleEvidence(direction, parts, (), (), positions, original_scene_rays=readings)
            guarded = SimpleNamespace(direction=direction, partition=SimpleNamespace(compartments=parts),
                original_scene_rays=readings, ordinal_roles=roles, source_shape=(80, 24), width_evidence=None)
            template = SimpleNamespace(count=count, direction=direction)
            if regional_width is not None:
                template.frame_width_px = FiniteInterval.exact(regional_width)
                guarded.connected_optical = SimpleNamespace(paired_texture=SimpleNamespace(
                    regional_chains=not projected, projected_chain=projected))
            earlier = 2 * (count - 1)
            fits = tuple(SimpleNamespace(template=template, adjacency_relations=relations,
                role_bindings=((None,) * earlier + (None, b))[::direction],
                model_full_role_intervals_px=((interval,) * earlier + (interval, bounds))[::direction])
                for b, bounds in ((binding, interval), (alternate, model)))
            conflict, spent = refute_guarded_bound_roles(guarded, fits, {identity: observed},
                transition_guard_px=4, work_limit=limit, baseline=baseline)
            self.assertLessEqual(spent, limit)
            return conflict, spent, guarded, fits[0]

        fact, cost, guarded, original = run()
        self.assertEqual((fact.role_index, fact.transition_ids, fact.variant_count), (1, peaks, 2))
        self.assertEqual(run(direction=-1)[0].role_index, 0)
        self.assertEqual(run(regional_width=35.)[0].role_index, 5)
        self.assertEqual(run(regional_width=35., direction=-1)[0].role_index, 0)
        self.assertIsNone(run(regional_width=25.)[0])
        self.assertIsNone(run(regional_width=35., relations=(1,))[0])
        self.assertIsNone(run(regional_width=35., model=FiniteInterval(18., 32.))[0])
        self.assertEqual(run(regional_width=35., projected=True)[0].role_index, 5)
        self.assertIsNone(run(regional_width=25., projected=True)[0])
        self.assertIsNone(run(regional_width=35., projected=True, relations=(1,))[0])
        self.assertIsNone(run(limit=cost - 1)[0])
        self.assertIsNone(run(readings=(*rays[:2], replace(rays[2], separate_from_stock=False)))[0])
        self.assertIsNone(run(positions=raw[:-1])[0])
        self.assertIsNone(run(positions=(*raw[:-1], (peaks[2], 20, FiniteInterval(19., 39.))))[0])
        self.assertIsNone(run(model=FiniteInterval(18., 39.))[0])
        self.assertIsNone(run(alternate=None)[0])
        raw_edge = replace(phase_edge(str(identity), 20.), physical_line_region=region,
            full_position_interval_px=interval, transition_ids=peaks, trace_coordinates_px=(1, 9, 20),
            canonical_direction_degrees=0., fit_direction_interval_degrees=angle, full_direction_interval_degrees=angle,
            qualified_anchor_roles=(BoundaryRole.END,))
        tagged = replace(raw_edge, measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE,
                         aggregate_support_id=ObservationId("boundary-edge:2"))
        tagged_fact, paid, *_ = run(observed=tagged, baseline=(raw_edge,))
        self.assertEqual(tagged_fact, fact)
        self.assertGreater(paid, cost)
        self.assertIsNone(run(observed=tagged, baseline=(raw_edge,), limit=paid - 1)[0])
        self.assertIsNone(run(observed=tagged, baseline=(raw_edge,), positions=raw[1:])[0])
        self.assertIsNone(run(observed=tagged, baseline=(raw_edge,), alternate=None)[0])
        for originals in ((), (raw_edge, raw_edge), (tagged,), (replace(raw_edge, polarity=-1),),
                          (replace(raw_edge, full_position_interval_px=FiniteInterval(18., 23.)),),
                          (replace(raw_edge, transition_ids=peaks[::-1]),)):
            self.assertIsNone(run(observed=tagged, baseline=originals)[0])
        added = replace(tagged, qualified_anchor_roles=(BoundaryRole.START, BoundaryRole.END),
                        added_regional_tone_role=BoundaryRole.START)
        self.assertIsNone(run(observed=added, baseline=(raw_edge,))[0])
        with patch.object(binding, "line_evidence", SimpleNamespace(**{**vars(line),
                "physical_position_offset_px": FiniteInterval(0., 15.)})):
            self.assertIsNone(run()[0])
        with patch.object(edge, "sequence_connection_constraint", object()):
            self.assertIsNone(run()[0])
        with patch.object(edge, "full_direction_interval_degrees", FiniteInterval(-60., 60.)):
            self.assertIsNone(run()[0])
        with self.assertRaises(ValueError):
            replace(fact, witnesses=fact.witnesses[:2])
        with self.assertRaises(ValueError):
            replace(fact, transition_ids=peaks + peaks)

        scope = SimpleNamespace(scope_id="scope", members=(SimpleNamespace(record_ordinal=2, input_fit=original),))
        member = SimpleNamespace(scope_id="scope", record_ordinal=2, compartment_role_conflicts=(fact,), cross_context=None)
        proof = SimpleNamespace(scopes=(scope,), members=(member,))
        guarded.confirmed_divider_faces = {}
        from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as spec
        scale = 50.
        guard = spec.local_window_px(scale) // 2
        fact = replace(fact, guard_px=guard)
        member.compartment_role_conflicts = (fact,)
        arguments = dict(width_scale=scale, original_edges=({"observation_id": str(identity)},),
                         read_proof=lambda row, cls: edge)
        validate_guarded_model_scene_sources(proof, guarded, **arguments)
        member.compartment_role_conflicts = (replace(fact, transition_ids=peaks[::-1]),)
        with self.assertRaises(ValueError):
            validate_guarded_model_scene_sources(proof, guarded, **arguments)
        clipped = replace(fact.witnesses[1], projected_role_px=interval)
        member.compartment_role_conflicts = (replace(fact, witnesses=(fact.witnesses[0], clipped, fact.witnesses[2])),)
        with self.assertRaises(ValueError):
            validate_guarded_model_scene_sources(proof, guarded, **arguments)

    def test_divider_alternatives_preserve_the_space_between_original_windows(self):
        guard = RawDividerGuard((), (), (10, 25), ((0, 10, 25), (1, 12, 20)),
            ((0, 10, 13), (0, 20, 25), (1, 12, 20)))
        material = np.zeros((15, 2), dtype=bool)
        material[7, 0] = True
        material[7, 1] = True
        self.assertFalse(guarded_divider_hits_original_intervals(material, guard))
        material[10, 0] = True
        self.assertTrue(guarded_divider_hits_original_intervals(material, guard))
        material[7, 1] = False
        self.assertFalse(guarded_divider_hits_original_intervals(material, guard))

    def test_unbound_lattice_refutation_preserves_full_projection_and_three_original_regions(self):
        positions = ((2., FiniteInterval(28., 29.)), (17., FiniteInterval(32., 33.)))
        slope = .0625
        scenes = tuple(GuardedSceneRay(2, trace, ObservationId(f"content:{region}"),
            Box(trace, 40, trace+3, 43), region, "", True) for region, trace in enumerate((4, 11, 21)))
        envelope = _angular_envelope(positions, slope)
        witnesses = []
        for scene in scenes:
            limits = project_cell_box(envelope, slope, scene.cell)
            explicit = tuple(position + angle * (trace - reference)
                for reference, bounds in positions for position in (bounds.minimum, bounds.maximum)
                for angle in (-slope, slope) for trace in (scene.cell.left-.5, scene.cell.right-.5))
            self.assertEqual(limits, FiniteInterval(min(explicit), max(explicit)))
            witnesses.append(GuardedModelSceneWitness(scene, limits))
        anchors = (ObservationId("boundary-edge:1"),)
        proof = GuardedUnboundRoleRefutation(3, 1, 1, anchors, 2, tuple(witnesses))
        self.assertEqual(proof.witnesses, tuple(witnesses))
        with self.assertRaises(ValueError):
            GuardedUnboundRoleRefutation(3, 1, 1, anchors, 2, tuple(witnesses[:2]))
        witnesses[-1] = replace(witnesses[-1], projected_role_px=FiniteInterval(20., 55.))
        with self.assertRaises(ValueError):
            GuardedUnboundRoleRefutation(3, 1, 1, anchors, 2, tuple(witnesses))

    def test_shared_windows_must_protect_original_witnesses_in_their_own_photo(self):
        before = SimpleNamespace(witness_indices=(0,))
        after = SimpleNamespace(witness_indices=(1,))
        left = SimpleNamespace(member_budgets=(), required_source_footprint=((-.5, -.5), (9.5, -.5), (9.5, 9.5), (-.5, 9.5)))
        right = SimpleNamespace(member_budgets=(), required_source_footprint=((9.5, -.5), (19.5, -.5), (19.5, 9.5), (9.5, 9.5)))
        compartments = SimpleNamespace(compartments=(before, after), direction=1, width_axis=BoundaryAxis.X,
            original_witnesses=((Box(2, 2, 4, 4), 0), (Box(2, 12, 4, 14), 0)))
        proof = SimpleNamespace(work_units=0, common_outputs=(left, right), guarded_enclosing=None, members=())
        self.assertEqual(_contained_ordinal_witness_counts(proof, compartments, proof.common_outputs), (1, 1))
        proof.common_outputs = (right, left)
        self.assertIsNone(_contained_ordinal_witness_counts(proof, compartments, proof.common_outputs))
        compartments.direction = -1
        self.assertEqual(_contained_ordinal_witness_counts(proof, compartments, proof.common_outputs), (1, 1))
        proof.work_units = MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS
        self.assertIsNone(_contained_ordinal_witness_counts(proof, compartments, proof.common_outputs))

    def test_member_cannot_spend_work_reserved_for_the_complete_ledger(self):
        fit = placement_sequence(placement_template(3))
        fixture = membership_fixture.TemplatePhaseMembershipContractTest()
        scope = fixture._scope(fit.template, tuple(fixture._member(fit, index) for index in range(3)),
                               fixture._receipt(hypotheses=3))
        scale = PositiveInterval.exact(10.0)
        source = shared_source_geometry(FramePhysicalSpec(36.0, 24.0, 2.0),
            width_scale_px_per_mm=scale, height_scale_px_per_mm=scale)
        lane = SimpleNamespace(phase_competition=SimpleNamespace(status=PhaseFitStatus.UNRESOLVED,
            competition_scopes=(scope,)), phase_input=SimpleNamespace(source_domain=None, observations=(),
                separator_bands=(), sequence_measurement_sets=()),
            source_scan_geometry=source, coarse_support=SimpleNamespace(enclosing_side_facts=()),
            lane=SimpleNamespace(scan_canvas=SimpleNamespace(axis_scales=source.scale_authority)))
        raw = SimpleNamespace(reserve_bytes=lambda facts: 0, reserved_bytes=0, retained_bytes=0,
                              lookup_count=0, preparation_count=0, group_resolution_work_bound=0)
        allowances = []

        def exhaust_remaining_pool(_lane, own_scope, member, *, available_work_units, **_kwargs):
            allowances.append(available_work_units)
            gap = (PhaseMemberOutputGap.PROJECTION_NOT_EVALUATED if available_work_units
                   else PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
            return PhaseMemberOutputProof(own_scope.scope_id, member.record_ordinal,
                None, None, None, None, None, None, None, (), (), (gap,), None,
                PhaseMemberOutputWork(role_lookup_count=available_work_units))

        with patch("x5crop.detection.photo_geometry.template_phase_output.assess_phase_member_output",
                   side_effect=exhaust_remaining_pool), patch(
                "x5crop.detection.photo_geometry.template_phase_output.prove_common_source_size",
                side_effect=AssertionError("common reconstruction ran after exhaustion")):
            proof = _build_complete_phase_output(lane, retained_review_bytes=0,
                preparation=raw, direct_preparation=raw,
                native_preparation=SimpleNamespace(reserved_bytes=0, parent=None))

        self.assertEqual(allowances, [MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS - 11, 0])
        self.assertEqual(proof.work_units, MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS)
        self.assertEqual(proof.common_work_units, 11)
        self.assertTrue(proof.bound_exceeded)
        self.assertEqual(tuple(item.record_ordinal for item in proof.members), (0, 1, 2))
        self.assertFalse(proof.common_outputs)

    def test_exhausted_complete_proof_keeps_all_keys_without_reconstructing_common_size(self):
        fit = placement_sequence(placement_template(3))
        fixture = membership_fixture.TemplatePhaseMembershipContractTest()
        scope = fixture._scope(fit.template, tuple(fixture._member(fit, index) for index in range(3)),
                               fixture._receipt(hypotheses=3))
        scale = PositiveInterval.exact(10.0)
        source = shared_source_geometry(FramePhysicalSpec(36.0, 24.0, 2.0),
            width_scale_px_per_mm=scale, height_scale_px_per_mm=scale)
        lane = SimpleNamespace(phase_competition=SimpleNamespace(status=PhaseFitStatus.BOUND_EXCEEDED,
            competition_scopes=(scope,)), phase_input=SimpleNamespace(source_domain=None, observations=()),
            source_scan_geometry=source, coarse_support=SimpleNamespace(enclosing_side_facts=()),
            lane=SimpleNamespace(scan_canvas=SimpleNamespace(
                axis_scales=source.scale_authority)))
        raw = SimpleNamespace(reserve_bytes=lambda facts: 0, reserved_bytes=0, retained_bytes=0,
                              lookup_count=0, preparation_count=0, group_resolution_work_bound=0)
        with patch("x5crop.detection.photo_geometry.template_phase_output.prove_common_source_size",
                   side_effect=AssertionError("raw reconstruction ran after exhaustion")):
            proof = _build_complete_phase_output(lane, retained_review_bytes=0,
                preparation=raw, direct_preparation=raw,
                native_preparation=SimpleNamespace(reserved_bytes=0,parent=None))
        self.assertTrue(proof.bound_exceeded)
        self.assertEqual(len(proof.source_size_proof.member_keys), 3)
        self.assertEqual(proof.source_size_proof.work_units, 0)
        self.assertFalse(proof.common_outputs)

    def test_third_unqualified_member_cannot_disappear_from_complete_proof(self):
        fit = placement_sequence(placement_template(3))
        fixture = membership_fixture.TemplatePhaseMembershipContractTest()
        scope = fixture._scope(fit.template, tuple(fixture._member(fit, index) for index in range(3)),
                               fixture._receipt(hypotheses=3))
        members = tuple(PhaseMemberOutputProof(scope.scope_id, index,
            None, None, None, None, None, None, None, (), (),
            (PhaseMemberOutputGap.PROJECTION_NOT_EVALUATED,), None, PhaseMemberOutputWork())
            for index in range(3))
        complete = CompletePhaseOutputProof((scope,), members, (), "missing qualification", 0, 0, False)
        paid = replace(members[0], work=replace(members[0].work, role_lookup_count=7))
        with self.assertRaisesRegex(ValueError, "shared work charge"):
            replace(complete, members=(paid, *members[1:]))
        with self.assertRaisesRegex(ValueError, "shared work charge"):
            replace(complete, work_units=7, common_work_units=6)
        self.assertEqual(replace(complete, members=(paid, *members[1:]), work_units=9,
                                 common_work_units=2).work_units, 9)
        self.assertEqual(complete.state, EvidenceState.UNAVAILABLE)
        with self.assertRaisesRegex(ValueError, "omitted or changed"):
            replace(complete, members=members[:2])
        with self.assertRaisesRegex(ValueError, "complete member set"):
            replace(complete, common_outputs=(object(),))
        with self.assertRaisesRegex(ValueError, "retain its own prerequisites"):
            replace(members[0], gaps=(PhaseMemberOutputGap.OUTPUT_PREREQUISITE_UNAVAILABLE,))

    def test_replay_preserves_registered_native_ids_geometry_and_identity_graph(self):
        expected = {"id": "source-scan-geometry:1", "reference": "source-scan-geometry:1",
                    "native_id": "native-photo-line:7", "interval": [10.0, 12.0]}
        assert_replayed_facts(expected, dict(expected, id="source-scan-geometry:4",
                                            reference="source-scan-geometry:4"))
        for actual in (dict(expected, reference="source-scan-geometry:4"),
                       dict(expected, native_id="native-photo-line:8"),
                       dict(expected, interval=[10.0, 11.0])):
            with self.subTest(actual=actual), self.assertRaisesRegex(ValueError, "physical facts changed"):
                assert_replayed_facts(expected, actual)

    def test_replay_only_renames_new_conditional_outputs_bijectively(self):
        kwargs = dict(additional_allocated_prefixes=("common-h-footprint",),
                      preserved_ids={"common-h-footprint:1"})
        def outputs(*ids):
            return [f"common-h-footprint:{i}" for i in ids]
        expected = outputs(1, 2, 2, 3)
        assert_replayed_facts(expected, outputs(1, 4, 4, 5), **kwargs)
        for changed in ((6, 4, 4, 5), (1, 1, 1, 5), (1, 4, 5, 6), (1, 4, 4, 4)):
            with self.subTest(ids=changed), self.assertRaisesRegex(ValueError, "physical facts changed"):
                assert_replayed_facts(expected, outputs(*changed), **kwargs)

    def test_work_receipt_does_not_allow_a_second_member_search(self):
        with self.assertRaisesRegex(ValueError, "single reconstruction"):
            PhaseMemberOutputWork(late_projection_count=2)
        with self.assertRaisesRegex(ValueError, "nonnegative integers"):
            PhaseMemberOutputWork(cross_context_count=True)

    def test_cross_direction_reuses_the_same_native_bijection_and_preserves_its_physical_graph(self):
        from copy import deepcopy
        from x5crop.detection.photo_geometry.template_cross_geometry import cross_direction_id
        def facts(local):
            ids = [local, "format-role-bound-line:45"]
            return {"bindings": [{"id": local, "role": "top", "raw": "photo-transition:7", "position": 100.0},
                                 {"id": ids[1], "role": "bottom", "raw": "photo-transition:8", "position": 340.0}],
                    "direction": {"direction_id": cross_direction_id(ids), "selected_observation_ids": ids,
                        "canonical_angle_degrees": 0.0, "full_angle_interval_degrees": [-0.2, 0.2],
                        "observed_angle_interval_degrees": [-0.1, 0.1]}}
        expected, actual = facts("format-role-bound-line:50"), facts("format-role-bound-line:61")
        protected = {"format-role-bound-line:45"}
        assert_replayed_facts(expected, actual, protected_native_ids=protected)
        for field in ("canonical_angle_degrees", "full_angle_interval_degrees", "observed_angle_interval_degrees"):
            changed = deepcopy(actual)
            changed["direction"][field] = 0.1 if field == "canonical_angle_degrees" else [-0.1, 0.2]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "physical facts changed"):
                assert_replayed_facts(expected, changed, protected_native_ids=protected)
        for field, value in (("raw", "photo-transition:9"), ("position", 101.0), ("role", "bottom")):
            changed = deepcopy(actual); changed["bindings"][0][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "physical facts changed"):
                assert_replayed_facts(expected, changed, protected_native_ids=protected)
        for ids in (["format-role-bound-line:61", "format-role-bound-line:46"],
                    ["format-role-bound-line:45", "format-role-bound-line:61"],
                    ["format-role-bound-line:61", "format-role-bound-line:61"]):
            changed = deepcopy(actual)
            changed["direction"]["selected_observation_ids"] = ids
            changed["direction"]["direction_id"] = cross_direction_id(ids)
            with self.subTest(ids=ids), self.assertRaisesRegex(ValueError, "physical facts changed"):
                assert_replayed_facts(expected, changed, protected_native_ids=protected)
        changed = deepcopy(actual); changed["direction"]["direction_id"] = expected["direction"]["direction_id"]
        with self.assertRaisesRegex(ValueError, "own members"):
            assert_replayed_facts(expected, changed, protected_native_ids=protected)

    def test_replay_restores_registered_line_names_and_reserves_existing_ordinals(self):
        with source_identity_scope(reserved_ids=("format-role-bound-line:7",),
                registered_keys=(("format-role-bound-line", ("top", "native:1"), "format-role-bound-line:3"),)):
            self.assertEqual(run_local_id("format-role-bound-line", "top", "native:1"), "format-role-bound-line:3")
            self.assertEqual(run_local_id("format-role-bound-line", "bottom", "native:2"), "format-role-bound-line:8")
        with source_identity_scope():
            self.assertEqual(run_local_id("format-role-bound-line", "top", "native:1"), "format-role-bound-line:1")

    def test_distinct_physical_keys_cannot_alias_one_registered_identity(self):
        with self.assertRaisesRegex(ValueError, "aliases different physical keys"):
            with source_identity_scope(registered_keys=(("p", ("a",), "p:3"), ("p", ("b",), "p:3"))):
                pass

    def test_membership_proposal_observation_ids_are_native_facts(self):
        with self.assertRaisesRegex(ValueError, "physical facts changed"):
            assert_replayed_facts({"observation_id": "membership-proposal-line:1"},
                                  {"observation_id": "membership-proposal-line:2"})

    def test_member_registration_order_survives_new_line_ordinal_changes(self):
        def line(identity, transition):
            return SimpleNamespace(observation_id=identity, role=BoundaryRole.TOP,
                                   transition_ids=(transition,))
        native = line("format-role-bound-line:11", "transition:a")
        left = _member_registration_ids((line("format-role-bound-line:12", "transition:b"), native))
        right = _member_registration_ids((native, line("format-role-bound-line:105", "transition:b")))
        assert_replayed_facts({"registration_observation_ids": list(left)},
                              {"registration_observation_ids": list(right)},
                              protected_native_ids={native.observation_id})
        with self.assertRaisesRegex(ValueError, "physical facts changed"):
            assert_replayed_facts({"registration_observation_ids": list(left)},
                                  {"registration_observation_ids": list(reversed(right))},
                                  protected_native_ids={native.observation_id})
