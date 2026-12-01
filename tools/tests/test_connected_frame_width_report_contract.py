"""Strict connected-width readers replay native parents and original scope."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import unittest

from tools.regression.report_sequence_validation import (
    _validate_frame_width_inference, _validate_source_frame_width_authority,
)
from tools.regression.report_validation import (
    _read_common_proof, _validate_aperture_aspect_ratio_authority,
    _validate_connected_source_width_provenance, _validate_source_width_chain_work,
)
from tools.tests.cross_fixture_support import _supported_aspect_ratio
from tools.tests.photo_geometry_support import make_side_measurement_set
from tools.tests.template_test_support import unavailable_nominal_grid_prior
from tools.tests import test_connected_native_frame_width_contract as native_fixture
from x5crop.domain import EvidenceState, PositiveInterval
from x5crop.detection.photo_geometry.model import BoundaryAxis, QueryPurpose
from x5crop.detection.photo_geometry.template_frame_width import (
    SourceFrameWidthAuthority, SourceFrameWidthAuthorityFailureKind, calibrate_source_frame_width,
)
from x5crop.detection.photo_geometry.template_model import FrameWidthInferenceAssessment, SourceFrameWidthAuthorityBasis
from x5crop.detection.photo_geometry.template_phase_model import TemplatePhaseInput
from x5crop.detection.photo_geometry.template_phase_observations import prepare_projection_facts
from x5crop.report.identity import REPORT_SCHEMA_REVISION
from x5crop.report.read_models import typed_read_model


def _fixture():
    fixture = native_fixture.ConnectedNativeFrameWidthContractTest._chain_fixture()
    phase = fixture["phase"]
    measurement = make_side_measurement_set(((100.0,),) * 3)
    measurement = replace(measurement, query=replace(measurement.query,
        lane_id="lane:connected-report", purpose=QueryPurpose.SEQUENCE_ANCHOR_WINDOW,
        boundary_axis=BoundaryAxis.X, trace_positions_px=(0, 10, 20)),
        transitions=tuple(replace(point, trace_coordinate_px=(0, 10, 20)[point.trace_ordinal])
                          for point in measurement.transitions))
    _, _, native = prepare_projection_facts(fixture["edges"], fixture["bands"],
        maximum_material_gap_px=phase.template.gap_prior_px.maximum, registered_trace_positions_px=(0, 10, 20))
    groups = native.resolution.edge_component_ids
    bindings = tuple(replace(binding, evidence_group_id=groups.get(binding.observation_id, binding.observation_id))
                     for binding in phase.best.role_bindings)
    by_id = {edge.observation_id: edge for edge in fixture["edges"]}
    facts = tuple(replace(fact, evidence_group_id=bindings[fact.role_index].evidence_group_id,
        trace_coordinates_px=by_id[fact.observation_id].trace_coordinates_px)
        for fact in phase.direct_role_binding_authority.facts)
    phase = replace(phase, best=replace(phase.best, role_bindings=bindings),
        direct_role_binding_authority=replace(phase.direct_role_binding_authority, facts=facts))
    _, authority = calibrate_source_frame_width(fixture["source"], phase, fixture["edges"], fixture["bands"])
    if authority.basis != SourceFrameWidthAuthorityBasis.CONNECTED_COMPLETE_FRAMES:
        raise AssertionError("synthetic source did not retain its measured connected chain")
    phase_input = TemplatePhaseInput(fixture["edges"], fixture["bands"], phase.template, None, None, None,
        unavailable_nominal_grid_prior(phase.template), sequence_measurement_sets=(measurement,))
    raw = typed_read_model(authority)
    lane = {"lane_id": measurement.query.lane_id, "source_frame_width_authority": raw,
        "measurement_work": {
            "source_width_chain_retained_bytes": authority.connected_native_evidence.retained_byte_bound,
            "source_width_chain_value_visit_bound": authority.connected_native_evidence.value_visit_bound},
        "phase_input": typed_read_model(phase_input), "phase_competition": typed_read_model(phase),
        "observations": {"sequence_edges": typed_read_model(fixture["edges"]),
            "separator_bands": typed_read_model(fixture["bands"]), "outer_material_boundaries": []}}
    return authority, lane, {"source_frame_width_authority": deepcopy(raw)}, [typed_read_model(measurement)]


def _ordinary(raw):
    _validate_source_frame_width_authority(raw, read_proof=_read_common_proof)


class ConnectedFrameWidthReportContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.authority, cls.lane, cls.production, cls.queries = _fixture()

    def test_schema_and_ordinary_reader_call_complete_typed_replay(self):
        self.assertEqual(REPORT_SCHEMA_REVISION, "x5crop_v5_template_report_158")
        calls = []
        def read(raw, kind):
            calls.append(kind)
            return _read_common_proof(raw, kind)
        raw = typed_read_model(self.authority)
        _validate_source_frame_width_authority(raw, read_proof=read)
        self.assertEqual(calls, [SourceFrameWidthAuthority])
        self.assertEqual(_read_common_proof(raw, SourceFrameWidthAuthority), self.authority)
        _validate_source_width_chain_work(raw, self.lane["measurement_work"])
        for key in self.lane["measurement_work"]:
            work = dict(self.lane["measurement_work"])
            work[key] -= 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                _validate_source_width_chain_work(raw, work)

    def test_missing_parent_or_proof_cannot_be_hidden_by_supported_summary(self):
        for field in ("native_edges", "separator_bands"):
            raw = typed_read_model(self.authority)
            raw["connected_native_evidence"][field].pop()
            with self.subTest(field=field), self.assertRaises(ValueError):
                _ordinary(raw)
        raw = typed_read_model(self.authority)
        raw["connected_native_evidence"] = None
        with self.assertRaises(ValueError):
            _ordinary(raw)

    def test_false_band_endpoint_or_common_raw_alias_is_rejected(self):
        raw = typed_read_model(self.authority)
        body = raw["connected_native_evidence"]
        body["separator_bands"][0]["left_edge_observation_id"] = body["native_edges"][0]["observation_id"]
        with self.assertRaises(ValueError):
            _ordinary(raw)
        raw = typed_read_model(self.authority)
        edges = raw["connected_native_evidence"]["native_edges"]
        edges[1]["transition_ids"] = list(edges[0]["transition_ids"])
        with self.assertRaises(ValueError):
            _ordinary(raw)

    def test_fake_chain_ordinal_width_hull_or_canonical_is_rejected(self):
        for field in ("ordinal", "hull", "canonical"):
            raw = typed_read_model(self.authority)
            if field == "ordinal":
                raw["native_chain_adjacency_ordinals"] = [2]
            elif field == "hull":
                raw["width_px"]["minimum"] += 0.01
            else:
                raw["canonical_width_px"] += 0.01
            with self.subTest(field=field), self.assertRaises(ValueError):
                _ordinary(raw)

    def test_old_basis_cannot_keep_connected_body_or_chain_names(self):
        for basis in ("independent_complete_frames", "reconciled_direct_constraints", "complete_single_frame"):
            raw = typed_read_model(self.authority)
            raw["basis"] = basis
            with self.subTest(basis=basis), self.assertRaises(ValueError):
                _ordinary(raw)

    def test_failed_chain_retains_and_replays_inputs_without_width_authority(self):
        original = self.authority
        body = original.connected_native_evidence
        edges = list(body.native_edges)
        edges[1] = replace(edges[1], transition_ids=edges[0].transition_ids)
        body = replace(body, native_edges=tuple(edges))
        self.assertEqual(body.measurement.adjacency_ordinals, ())
        self.assertIsNone(body.measurement.width_state)
        failed = replace(original, state=EvidenceState.UNAVAILABLE, basis=None, placement_scope=None,
            placement_integer_slot_offset=None, placement_phase_anchor_observation_ids=(),
            supporting_role_observation_ids=(), supporting_frame_ordinals=(), supporting_constraint_ids=(),
            width_px=None, canonical_width_px=None, observation_ids=(), native_chain_adjacency_ordinals=(),
            failure_kind=SourceFrameWidthAuthorityFailureKind.CONNECTED_NATIVE_CHAIN_UNAVAILABLE,
            reason="complete connected-chain attempt has aliased native raw parents", connected_native_evidence=body)
        calls = []
        def read(raw, kind):
            calls.append(kind)
            return _read_common_proof(raw, kind)
        raw = typed_read_model(failed)
        _validate_source_frame_width_authority(raw, read_proof=read)
        self.assertEqual(calls, [SourceFrameWidthAuthority])
        lane, production = deepcopy(self.lane), {"source_frame_width_authority": deepcopy(raw)}
        lane["source_frame_width_authority"] = raw
        lane["observations"]["sequence_edges"] = typed_read_model(tuple(edges))
        lane["measurement_work"] = {"source_width_chain_retained_bytes": body.retained_byte_bound,
            "source_width_chain_value_visit_bound": body.value_visit_bound}
        _validate_connected_source_width_provenance(lane, production, self.queries)
        bounded = replace(failed, failure_kind=SourceFrameWidthAuthorityFailureKind.CONNECTED_NATIVE_CHAIN_WORK_BOUND_EXCEEDED,
            reason="original whole-batch work allowance cannot admit the attempt", connected_native_evidence=None)
        _validate_source_frame_width_authority(typed_read_model(bounded))
        empty_work = {"source_width_chain_retained_bytes": 0, "source_width_chain_value_visit_bound": 0}
        _validate_source_width_chain_work(typed_read_model(bounded), empty_work)
        with self.assertRaises(ValueError):
            _validate_source_width_chain_work(raw, empty_work)
        removed = deepcopy(raw)
        removed["connected_native_evidence"] = None
        with self.assertRaises(ValueError):
            replace(failed, connected_native_evidence=None)
        with self.assertRaises(ValueError):
            _ordinary(removed)
        with self.assertRaises(ValueError):
            _validate_source_width_chain_work(removed, empty_work)
        lane["source_frame_width_authority"] = removed
        lane["measurement_work"] = empty_work
        with self.assertRaises(ValueError):
            _validate_connected_source_width_provenance(lane,
                {"source_frame_width_authority": deepcopy(removed)}, self.queries)
        forged = typed_read_model(bounded)
        forged["connected_native_evidence"] = raw["connected_native_evidence"]
        with self.assertRaises(ValueError):
            _ordinary(forged)

    def test_inference_and_aspect_ratio_keep_connected_support_count(self):
        authority = self.authority
        inference = FrameWidthInferenceAssessment(EvidenceState.SUPPORTED, (4,), authority.supporting_frame_ordinals,
            PositiveInterval(authority.width_px.minimum, authority.width_px.maximum), authority.canonical_width_px,
            authority.observation_ids, authority.authority_id, authority.basis, None)
        _validate_frame_width_inference(typed_read_model(inference))
        aspect = replace(_supported_aspect_ratio(100.0), width_authority_basis=authority.basis,
            width_observation_ids=authority.observation_ids)
        _validate_aperture_aspect_ratio_authority(typed_read_model(aspect))
        for kind, raw in (("inference", typed_read_model(inference)), ("aspect", typed_read_model(aspect))):
            key = "observation_ids" if kind == "inference" else "width_observation_ids"
            raw[key] = raw[key][:3]
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                (_validate_frame_width_inference if kind == "inference"
                 else _validate_aperture_aspect_ratio_authority)(raw)

    def test_development_binds_exact_parent_objects_and_original_mapping(self):
        _validate_connected_source_width_provenance(self.lane, self.production, self.queries)
        for field in ("sequence_edges", "separator_bands"):
            lane = deepcopy(self.lane)
            if field == "sequence_edges":
                lane["observations"][field][0]["full_position_interval_px"]["minimum"] -= 0.01
            else:
                lane["observations"][field][0]["core_texture"] += 0.01
            with self.subTest(field=field), self.assertRaises(ValueError):
                _validate_connected_source_width_provenance(lane, self.production, self.queries)
        with self.assertRaises(ValueError):
            _validate_connected_source_width_provenance(self.lane, self.production, [])

    def test_raw_intrinsic_basis_cannot_be_borrowed_from_another_candidate(self):
        lane, production = deepcopy(self.lane), deepcopy(self.production)
        facts = lane["source_frame_width_authority"]["connected_native_evidence"]["role_facts"]
        facts[1]["bases"] = facts[2]["bases"] = ["separator_pair"]
        production["source_frame_width_authority"] = deepcopy(lane["source_frame_width_authority"])
        _ordinary(lane["source_frame_width_authority"])
        # The real band has two material regions. It cannot grant the claimed
        # source-wide separator role even though the numerical W is unchanged.
        with self.assertRaises(ValueError):
            _validate_connected_source_width_provenance(lane, production, self.queries)
        lane, production = deepcopy(self.lane), deepcopy(self.production)
        body = lane["source_frame_width_authority"]["connected_native_evidence"]
        for edge in body["native_edges"]:
            if edge["observation_id"] == body["role_facts"][0]["observation_id"]:
                edge["trace_coordinates_px"] = [0, 10]
        for edge in lane["observations"]["sequence_edges"]:
            if edge["observation_id"] == body["role_facts"][0]["observation_id"]:
                edge["trace_coordinates_px"] = [0, 10]
        production["source_frame_width_authority"] = deepcopy(lane["source_frame_width_authority"])
        with self.assertRaises(ValueError):
            _validate_connected_source_width_provenance(lane, production, self.queries)
        # A later candidate's ordinal facts are deliberately irrelevant to
        # the original Source W scope and cannot overwrite its saved facts.
        lane = deepcopy(self.lane)
        lane["phase_competition"]["direct_role_binding_authority"]["facts"] = []
        _validate_connected_source_width_provenance(lane, self.production, self.queries)


if __name__ == "__main__":
    unittest.main()
