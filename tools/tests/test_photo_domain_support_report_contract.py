"""Report-boundary contracts for native photo-local Cross support."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tools.regression.photo_domain_support_validation import (
    validate_photo_domain_support,
)
from tools.regression.report_validation import _read_common_proof
from tools.tests.template_test_support import cross_binding
from tools.tests.test_photo_domain_support_contract import (
    _domain_fixture,
    _measurement,
)
from x5crop.domain import WorkspaceExtent
from x5crop.detection.photo_geometry.measurement_model import (
    PhotoBoundaryMeasurementSet,
)
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis,
    BoundaryRole,
    QueryPurpose,
)
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.detection.photo_geometry.template_photo_support import (
    PhotoDomainSupportWork,
    photo_domain_support_for_observation,
)
from x5crop.detection.photo_geometry.template_registration import (
    CrossRegistrationWorkReceipt,
)
from x5crop.report.read_models import typed_read_model


class PhotoDomainSupportReportContractTest(TestCase):
    @staticmethod
    def _positive_fixture():
        _fit, direct, _edges, domains, extent = _domain_fixture()
        observation, measurement = _measurement(
            (30, 40, 50, 60, 70, 110, 120, 130, 140, 150, 190),
            source_extent=extent,
        )
        proof = photo_domain_support_for_observation(observation, measurement, domains)
        if proof is None:
            raise AssertionError("fixture must produce a positive photo proof")
        return direct, observation, measurement, proof, extent

    @staticmethod
    def _ordinary_record(proof, direct):
        item = {
            "observation_id": str(proof.observation_id),
            "role": proof.role.value,
            "independent_support_region_count": (
                proof.original_observation.independent_support_region_count
            ),
            "photo_domain_support": proof,
        }
        return {
            "photo_geometry": {
                "lanes": [{
                    "cross_direct_support_regions": [item],
                    "template_alignment": {
                        "direct_role_binding_authority": {
                            "facts": [typed_read_model(fact) for fact in direct.facts],
                        },
                    },
                }],
            },
        }

    def test_report_rejects_replaced_source_extent(self):
        direct, _observation, _measurement_set, _proof, extent = self._positive_fixture()
        replacement = WorkspaceExtent(241, 200)
        _fit, _direct, _edges, bad_domains, _ = _domain_fixture(
            source_extent=replacement,
        )
        bad_observation, bad_measurement = _measurement(
            (30, 40, 50, 60, 70, 110, 120, 130, 140, 150, 190),
            source_extent=replacement,
        )
        changed = photo_domain_support_for_observation(
            bad_observation, bad_measurement, bad_domains,
        )
        self.assertIsNotNone(changed)
        record = self._ordinary_record(changed, direct)
        with self.assertRaisesRegex(ValueError, "source extent"):
            validate_photo_domain_support(
                record,
                read_proof=lambda value, _model: value,
                source_extent=extent,
            )

    def test_report_accepts_strictly_typed_positive_proof(self):
        direct, _observation, _measurement, proof, extent = self._positive_fixture()
        record = self._ordinary_record(proof, direct)
        record["photo_geometry"]["lanes"][0]["cross_direct_support_regions"][0][
            "photo_domain_support"
        ] = typed_read_model(proof)
        validate_photo_domain_support(
            record,
            read_proof=_read_common_proof,
            source_extent=extent,
        )

    def test_report_rejects_external_best_fact_or_native_matrix_mismatch(self):
        direct, _observation, _measurement, proof, extent = self._positive_fixture()
        record = self._ordinary_record(proof, direct)
        facts = record["photo_geometry"]["lanes"][0]["template_alignment"][
            "direct_role_binding_authority"
        ]["facts"]
        facts[0]["observation_id"] = "photo:foreign-authority"
        with self.assertRaisesRegex(ValueError, "authoritative role fact"):
            validate_photo_domain_support(
                record,
                read_proof=lambda value, _model: value,
                source_extent=extent,
            )

        record = self._ordinary_record(proof, direct)
        facts = record["photo_geometry"]["lanes"][0]["template_alignment"][
            "direct_role_binding_authority"
        ]["facts"]
        facts[-1]["observation_id"] = "photo:wrong-matrix"
        with self.assertRaisesRegex(ValueError, "authoritative role fact|native role matrix"):
            validate_photo_domain_support(
                record,
                read_proof=lambda value, _model: value,
                source_extent=extent,
            )

    def test_report_rejects_tampered_original_query_payload(self):
        direct, _observation, _measurement, proof, extent = self._positive_fixture()
        raw = deepcopy(typed_read_model(proof))
        raw["original_query"]["query_id"] = "photo:tampered-query"
        item = {
            "observation_id": str(proof.observation_id),
            "role": proof.role.value,
            "independent_support_region_count": (
                proof.original_observation.independent_support_region_count
            ),
            "photo_domain_support": raw,
        }
        record = {
            "photo_geometry": {
                "lanes": [{
                    "cross_direct_support_regions": [item],
                    "template_alignment": {
                        "direct_role_binding_authority": {
                            "facts": [typed_read_model(fact) for fact in direct.facts],
                        },
                    },
                }],
            },
        }
        with self.assertRaises(ValueError):
            validate_photo_domain_support(
                record,
                read_proof=_read_common_proof,
                source_extent=extent,
            )

    @staticmethod
    def _development_record(
        *,
        observation,
        binding,
        phase,
        phase_input,
        cross_input,
        work,
        top_measurement=None,
        bottom_measurement=None,
    ):
        queries = []
        if top_measurement is not None and bottom_measurement is not None:
            for measurement in (top_measurement, bottom_measurement):
                row = typed_read_model(measurement)
                row["query"] = dict(row["query"])
                row["query"]["lane_id"] = "lane:photo"
                queries.append(row)
        return {
            "development": {
                "measurement": {
                    "queries": queries,
                    "source_lanes": [{
                        "domain": {
                            "lane_id": "lane:photo",
                            "work_box": {
                                "left": 0,
                                "top": 0,
                                "right": 100,
                                "bottom": 80,
                            },
                        },
                    }],
                },
                "lanes": [{
                    "lane_id": "lane:photo",
                    "phase_competition": phase,
                    "phase_input": phase_input,
                    "cross_input": cross_input,
                    "cross_registration_work": work,
                    "observations": {
                        "raw_top_bottom_lines": [observation],
                        "registered_top_bottom_bindings": [binding],
                        "cross_boundary_family_resolutions": [],
                    },
                }],
            },
        }

    @staticmethod
    def _binding_for_observation(observation):
        return replace(
            cross_binding(
                BoundaryRole.TOP,
                "photo-native",
                observation.line.offset_px,
                traces=observation.trace_coordinates_px,
                independent_regions=observation.independent_support_region_count,
                source_spanning=observation.source_spanning_continuous,
                role_authorized=True,
            ),
            observation_id=observation.observation_id,
            physical_line_region=observation.physical_line_region,
            trace_position_intervals_px=observation.trace_position_intervals_px,
        )

    @staticmethod
    def _photo_work():
        return PhotoDomainSupportWork(
            observation_count=1,
            frame_count=1,
            native_edge_count=2,
            native_vertex_bound=4,
            transition_count=5,
            transition_reference_count=5,
            registered_trace_count=5,
            maximum_assessments=1,
            maximum_temporary_bytes=100000000,
            native_domains_available=True,
            qualified_observation_count=1,
        )

    def test_development_rejects_retained_photo_work_when_phase_has_no_best(self):
        _fit, _direct, _edges, _domains, extent = _domain_fixture(count=1)
        observation, _measurement_set = _measurement(
            (30, 40, 50, 60, 70),
            source_extent=extent,
        )
        binding = self._binding_for_observation(observation)
        phase = SimpleNamespace(
            status=PhaseFitStatus.UNRESOLVED,
            best=None,
            direct_role_binding_authority=None,
        )
        phase_input = SimpleNamespace(observations=())
        cross_input = SimpleNamespace(
            boundary_axis=BoundaryAxis.Y,
            registered_top_run_count=1,
            registered_bottom_run_count=0,
            maximum_compatible_pairs=1,
            photo_support_role_observation_ids=(),
        )
        receipt = CrossRegistrationWorkReceipt(
            fit_attempt_count=1,
            raw_observation_count=1,
            local_fragment_count=0,
            photo_domain_support_work=self._photo_work(),
        )
        record = self._development_record(
            observation=observation,
            binding=binding,
            phase=phase,
            phase_input=phase_input,
            cross_input=cross_input,
            work=receipt,
        )
        with self.assertRaisesRegex(ValueError, "non-resolved canonical phase"):
            validate_photo_domain_support(
                record,
                read_proof=lambda value, _model: value,
                source_extent=extent,
            )

    def test_development_rejects_binding_when_replayed_proof_differs(self):
        _fit, _direct, _edges, domains, extent = _domain_fixture(count=1)
        observation, measurement = _measurement(
            (30, 40, 50, 60, 70),
            source_extent=extent,
        )
        proof = photo_domain_support_for_observation(observation, measurement, domains)
        self.assertIsNotNone(proof)
        binding = self._binding_for_observation(observation)
        phase = SimpleNamespace(
            status=PhaseFitStatus.RESOLVED,
            best=SimpleNamespace(
                role_bindings=(
                    SimpleNamespace(observation_id=observation.observation_id),
                ),
            ),
            direct_role_binding_authority=SimpleNamespace(),
        )
        phase_input = SimpleNamespace(observations=())
        cross_input = SimpleNamespace(
            boundary_axis=BoundaryAxis.Y,
            registered_top_run_count=1,
            registered_bottom_run_count=0,
            maximum_compatible_pairs=1,
            photo_support_role_observation_ids=(),
        )
        receipt = CrossRegistrationWorkReceipt(
            fit_attempt_count=1,
            raw_observation_count=1,
            local_fragment_count=0,
            photo_domain_support_work=self._photo_work(),
        )
        bottom = replace(
            measurement,
            query=replace(
                measurement.query,
                purpose=QueryPurpose.BOTTOM_CORRIDOR,
            ),
        )
        record = self._development_record(
            observation=observation,
            binding=binding,
            phase=phase,
            phase_input=phase_input,
            cross_input=cross_input,
            work=receipt,
            top_measurement=measurement,
            bottom_measurement=bottom,
        )

        def replay_with_unrecorded_proof(base, **_kwargs):
            return replace(
                base,
                top_bindings=(
                    replace(base.top_bindings[0], photo_domain_support=proof),
                ),
                photo_domain_support_work=self._photo_work(),
            )

        def read(value, model):
            if model is PhotoBoundaryMeasurementSet:
                if value["query"]["purpose"] == QueryPurpose.TOP_CORRIDOR.value:
                    return measurement
                return bottom
            return value

        with patch(
            "tools.regression.photo_domain_support_validation.apply_native_photo_domain_support",
            side_effect=replay_with_unrecorded_proof,
        ):
            with self.assertRaisesRegex(ValueError, "binding photo proof"):
                validate_photo_domain_support(
                    record,
                    read_proof=read,
                    source_extent=extent,
                )


if __name__ == "__main__":
    import unittest

    unittest.main()
