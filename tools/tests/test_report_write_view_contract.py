"""The report write view reuses immutable facts without changing the JSON tree."""

import gc
import json
import math
import os
import pickle
import sys
import unittest
import weakref
from dataclasses import dataclass, replace
from enum import Enum, IntEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.tests.output_fixture_support import _case
from tools.tests.template_test_support import phase_sequence_measurement
from x5crop.app_info import REPORT_JSONL_NAME
from x5crop.domain import Box, FiniteInterval, PositiveInterval, WorkspaceExtent
from x5crop.detection.photo_geometry.measurement_model import NativeBackgroundTextureQuery
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.template_adjacency_coverage import AdjacencyTraceCoverage
from x5crop.report import outputs
from x5crop.report.outputs import append_report_jsonl
from x5crop.report.read_models import _report_write_view, _report_write_view_with_marker_presence, typed_read_model


@dataclass(frozen=True)
class _PickleNode:
    value: int
    facts: dict


def _json_text(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=True,
                      separators=(",", ":"))


class ReportWriteViewContractTest(unittest.TestCase):
    @unittest.skipUnless(sys.implementation.name == "cpython", "checks prompt reference release")
    def test_recursive_helpers_release_input_and_encoding_memos_before_collection(self):
        class Label(str):
            pass

        enabled = gc.isenabled()
        try:
            gc.disable()
            for project in (typed_read_model, _report_write_view):
                node = _PickleNode(3, {"box": Box(2, 3, 4, 5)})
                source = weakref.ref(node)
                projected = project((node, node))
                del node
                self.assertIsNone(source())
                self.assertEqual(projected[0]["facts"]["box"]["bottom"], 5)

            label = Label("shared")
            original = weakref.ref(label)
            measurement = {"text": label}
            chunks = outputs._encode_shared_report_sections({"photo_geometry": {"lanes": [{
                "sequence_connections": {"measurements": [measurement, measurement]},
            }]}})
            del label, measurement
            self.assertIsNone(original())
            self.assertEqual(b"".join(chunks).count(b'"shared"'), 2)
        finally:
            if enabled:
                gc.enable()

    def test_box_leaf_keeps_markers_public_independence_and_non_integer_fields(self):
        @dataclass(frozen=True)
        class TaggedBox(Box):
            tag: str

        box = Box(1, 2, 3, 4)
        public = typed_read_model((box, box))
        self.assertIsNot(public[0], public[1])
        view, seen = _report_write_view_with_marker_presence(box, BoundaryAxis.X, Box)
        self.assertTrue(seen)
        self.assertEqual(view, vars(box))
        self.assertEqual(_report_write_view(TaggedBox(1, 2, 3, 4, "kept"))["tag"], "kept")
        self.assertEqual(typed_read_model(Box(BoundaryAxis.X, 2, 3, 4))["left"], BoundaryAxis.X.value)

    def test_measurement_rows_keep_public_fields_markers_and_cached_property_isolation(self):
        query = NativeBackgroundTextureQuery("original", BoundaryAxis.X, 30, 32, WorkspaceExtent(96, 64), 4, 2, 2)
        expected = typed_read_model(query)
        self.assertTrue(query.observable)
        self.assertIn("axis_bounds", vars(query))
        self.assertEqual(query.requested_box, Box(25, 28, 40, 33))
        self.assertIn("requested_box", vars(query))
        for member, model in ((BoundaryAxis.X, _PickleNode), (BoundaryAxis.Y, type(query))):
            actual, seen = _report_write_view_with_marker_presence(query, member, model)
            self.assertTrue(seen)
            self.assertEqual(_json_text(actual), _json_text(expected))
            self.assertNotIn("axis_bounds", actual)
            self.assertNotIn("requested_box", actual)

    def test_public_copies_branches_while_write_view_reuses_frozen_template(self):
        @dataclass(frozen=True)
        class FrozenFacts:
            payload: dict

        model = FrozenFacts({
            "说明": "边界",
            "values": [math.nan, math.inf, -math.inf],
        })
        public = typed_read_model((model, model))
        view = _report_write_view((model, model))

        self.assertIsNot(public[0], public[1])
        self.assertIsNot(public[0]["payload"], public[1]["payload"])
        self.assertEqual(_json_text(public), _json_text(view))
        self.assertIn("边界", _json_text(view))
        self.assertIn("NaN", _json_text(view))
        self.assertIn("Infinity", _json_text(view))
        public[0]["payload"]["values"].append("local")
        self.assertEqual(public[1]["payload"]["values"],
                         [math.nan, math.inf, -math.inf])
        self.assertIs(view[0], view[1])

    def test_public_and_private_calls_do_not_share_returned_mutable_trees(self):
        @dataclass(frozen=True)
        class Facts:
            values: dict

        source = Facts({"items": [1, 2]})
        first_public = typed_read_model(source)
        second_public = typed_read_model(source)
        first_view = _report_write_view(source)
        second_view = _report_write_view(source)

        self.assertIsNot(first_public, second_public)
        self.assertIsNot(first_public["values"], second_public["values"])
        self.assertIsNot(first_view, second_view)
        self.assertIsNot(first_view["values"], second_view["values"])
        first_view["values"]["items"].append(3)
        self.assertEqual(second_view["values"], {"items": [1, 2]})

    def test_write_view_memoizes_only_frozen_dataclasses(self):
        @dataclass(frozen=True)
        class FrozenFacts:
            value: int

        @dataclass
        class MutableFacts:
            value: int

        frozen = FrozenFacts(4)
        mutable = MutableFacts(4)
        result = _report_write_view((frozen, frozen, mutable, mutable))

        self.assertIs(result[0], result[1])
        self.assertIsNot(result[2], result[3])
        self.assertEqual(result[2], result[3])

    def test_bytes_enum_opaque_values_private_fields_and_mapping_precedence(self):
        @dataclass(frozen=True)
        class Nested:
            value: int

        nested = Nested(8)

        class Opaque(Enum):
            VALUE = [nested, {"keep": "as-is"}]

        class Binary(bytes):
            pass

        @dataclass(frozen=True)
        class Model:
            bytes_value: bytes
            enum_value: Opaque
            mapping: dict
            _private: str = "hidden"

        @dataclass
        class MappingModel(dict):
            value: int = 7

        @dataclass
        class SequenceModel(list):
            value: int = 9

        @dataclass(frozen=True, init=False)
        class TupleModel(tuple):
            value: int = 11

        mapping_model = MappingModel()
        mapping_model["ignored_mapping_entry"] = 3
        source = Model(
            Binary(b"abcde"),
            Opaque.VALUE,
            {1: "one", (2, 3): "tuple-key"},
        )
        for convert in (typed_read_model, _report_write_view):
            with self.subTest(convert=convert.__name__):
                result = convert(source)
                self.assertEqual(result["bytes_value"], "<bytes:5>")
                self.assertIs(result["enum_value"], Opaque.VALUE.value)
                self.assertIs(result["enum_value"][0], nested)
                self.assertEqual(result["mapping"],
                                 {"1": "one", "(2, 3)": "tuple-key"})
                self.assertNotIn("_private", result)
                self.assertEqual(convert(mapping_model), {"value": 7})
                self.assertEqual(convert(SequenceModel()), {"value": 9})
                self.assertEqual(convert(TupleModel(("hidden",))), {"value": 11})

        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.jsonl"
            append_report_jsonl(path, {"ok": "opaque baseline"})
            before = path.read_bytes()
            opaque_record = _report_write_view(source)
            with self.assertRaises(TypeError):
                append_report_jsonl(path, opaque_record)
            self.assertEqual(path.read_bytes(), before)

    def test_mutating_source_containers_does_not_rewrite_view_opaque_leaf_remains_shared(self):
        opaque_items = ["original"]

        class Opaque(Enum):
            VALUE = opaque_items

        @dataclass(frozen=True)
        class Facts:
            payload: dict
            opaque: Opaque

        payload = {"items": [1, 2]}
        view = _report_write_view(Facts(payload, Opaque.VALUE))
        payload["items"].append(3)
        payload["new"] = "not copied back"

        self.assertEqual(view["payload"], {"items": [1, 2]})
        self.assertIs(view["opaque"], opaque_items)
        opaque_items.append("changed in-place")
        self.assertEqual(view["opaque"], ["original", "changed in-place"])

    def test_interval_subclasses_and_non_scalar_endpoints_keep_existing_semantics(self):
        class Limit(IntEnum):
            LOWER = 1
            UPPER = 2

        @dataclass(frozen=True)
        class AnnotatedInterval(FiniteInterval):
            label: str = "retained"

        values = (
            FiniteInterval(Limit.LOWER, Limit.UPPER),
            PositiveInterval(1.0, 2.0),
            AnnotatedInterval(1.0, 2.0),
        )
        for convert in (typed_read_model, _report_write_view):
            with self.subTest(convert=convert.__name__):
                result = convert(values)
                self.assertEqual(result[0], {"minimum": 1, "maximum": 2})
                self.assertNotIsInstance(result[0]["minimum"], IntEnum)
                self.assertEqual(result[1], {"minimum": 1.0, "maximum": 2.0})
                self.assertEqual(result[2], {
                    "minimum": 1.0,
                    "maximum": 2.0,
                    "label": "retained",
                })

    def test_lru_evicts_oldest_but_keeps_recent_hit_and_is_call_local(self):
        value_reads = []

        @dataclass(frozen=True)
        class Model:
            value: int

            def __getattribute__(self, name):
                if name == "value":
                    value_reads.append(object.__getattribute__(self, name))
                return object.__getattribute__(self, name)

        target = Model(-1)
        recent = Model(-2)
        source = (target, recent, *(Model(index) for index in range(4095)),
                  recent, target)
        result = _report_write_view(source)

        self.assertEqual(len(result), 4099)
        self.assertEqual(value_reads.count(-1), 2)
        self.assertEqual(value_reads.count(-2), 1)
        self.assertIsNot(_report_write_view(target), _report_write_view(target))

    def test_private_view_reuses_complete_measurement_after_ordinary_lru_eviction(self):
        measurement = phase_sequence_measurement("registered-query", FiniteInterval(0.0, 90.0))
        nodes = tuple(_PickleNode(index, {}) for index in range(4096))
        source = (measurement, nodes, measurement)

        private = _report_write_view(source)
        public = typed_read_model(source)
        self.assertIs(private[0], private[2])
        self.assertIsNot(public[0], public[2])
        self.assertEqual(_json_text(private), _json_text(public))

    def test_complete_output_and_trace_reuse_does_not_change_report_bytes(self):
        common = _case()[-1].output_footprints[0]
        traces = (FiniteInterval(-0.0, 1.0), FiniteInterval(2.0, 3.0))
        other = (FiniteInterval(0.0, 1.0), traces[1])
        mutable = (traces[0], {"other": [1]})
        lane = {
            "traces": (traces, mutable),
            "complete_phase_output": {
                "members": tuple({"output_footprints": (member,)} for member in common.members),
                "unrelated": tuple(_PickleNode(index, {}) for index in range(4096)),
                "common_outputs": (common,),
            },
            "history": tuple(_PickleNode(index, {}) for index in range(4096)),
            "output_footprints": (common,),
            "other": (traces, other, mutable),
        }
        source = {"photo_geometry": {"lanes": [lane]}}
        public = typed_read_model(source)
        private = _report_write_view(source)
        row = private["photo_geometry"]["lanes"][0]
        proof = row["complete_phase_output"]
        self.assertIs(row["output_footprints"][0], proof["common_outputs"][0])
        self.assertIs(proof["members"][0]["output_footprints"][0], proof["common_outputs"][0]["members"][0])
        self.assertIs(row["traces"][0], row["other"][0])
        self.assertIsNot(row["traces"][0], row["other"][1])
        self.assertIsNot(row["traces"][1][1], row["other"][2][1])
        self.assertIn("minimum\":-0.0", _json_text(private))
        expected = _json_text(public).encode("utf-8")
        chunks = outputs._encode_shared_report_sections(private)
        self.assertIsNotNone(chunks)
        self.assertEqual(b"".join(chunks), expected)
        with patch("x5crop.report.read_models._MAX_REPLAY_TEMPLATES", 0):
            fallback = _report_write_view(source)
        self.assertEqual(_json_text(fallback).encode("utf-8"), expected)

    def test_guarded_and_final_outputs_keep_identity_order_and_full_json(self):
        common = _case()[-1].output_footprints[0]
        fit = _case()[-1].placements[0].cross_fit
        leaf = {"placement": {"cross_fit": fit}, "outputs": (common.members[0],)}
        guarded = {"groups": ({"leaves": (leaf,), "vetoes": (leaf,)},), "outputs": (common,)}
        lane = {"complete_phase_output": {"guarded_enclosing": guarded}, "output_footprints": (common,)}
        source = {"photo_geometry": {"lanes": (lane,)},
                  "output": {"finalization": {"output_footprints": (replace(common), common)}}}
        private = _report_write_view(source)
        first, second = private["output"]["finalization"]["output_footprints"]
        self.assertIsNot(first, second)
        self.assertIs(second, private["photo_geometry"]["lanes"][0]["output_footprints"][0])
        paths = dict(outputs._proof_locations(private))
        self.assertIs(paths[("output", "finalization", "output_footprints", 1)], second)
        group = ("photo_geometry", "lanes", 0, "complete_phase_output", "guarded_enclosing", "groups", 0)
        self.assertIs(paths[(*group, "leaves", 0, "placement", "cross_fit")],
                      paths[(*group, "vetoes", 0, "placement", "cross_fit")])
        expected = _json_text(typed_read_model(source)).encode("utf-8")
        self.assertEqual(b"".join(outputs._encode_shared_report_sections(private)), expected)
        with patch.object(outputs, "_MAX_PROOF_LIST_ENTRIES", 0):
            self.assertIsNone(outputs._encode_shared_report_sections(private))

    def test_review_cross_bindings_reuse_identity_without_merging_equal_copies(self):
        shared = {"signed": -0., "name": "原始测线"}
        fit = {"width": 54.}
        reviews = [{"cross_input": {"top_bindings": [shared], "bottom_bindings": [dict(shared)]},
                    "cross_best": fit, "placement": {"cross_fit": fit}} for _ in range(2)]
        lane = {"independent_phase_review": {"reviews": reviews}}
        view = {"photo_geometry": {"lanes": [lane]}}
        values = [value for path, value in outputs._proof_locations(view)]
        self.assertEqual(sum(item is shared for item in values), 2)
        self.assertEqual(sum(item is fit for item in values), 4)
        expected = _json_text(view).encode("utf-8")
        self.assertEqual(b"".join(outputs._encode_shared_report_sections(view)), expected)
        with patch.object(outputs, "_MAX_SHARED_ENCODINGS", 0):
            self.assertEqual(b"".join(outputs._encode_shared_report_sections(view)), expected)

    def test_shared_frozen_dag_is_pickleable_and_json_value_equivalent(self):
        node = _PickleNode(7, {"说明": "共享事实", "values": [1, 2]})
        view = _report_write_view({"left": node, "right": node})

        self.assertIs(view["left"], view["right"])
        restored = pickle.loads(pickle.dumps(view))
        self.assertEqual(restored, view)
        self.assertIs(restored["left"], restored["right"])
        self.assertEqual(json.loads(_json_text(view)), view)
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.jsonl"
            append_report_jsonl(path, view)
            self.assertEqual(path.read_bytes(),
                             (_json_text(view) + os.linesep).encode("utf-8"))
            self.assertIn("共享事实".encode("utf-8"), path.read_bytes())
            self.assertEqual(json.loads(path.read_bytes()), {
                "left": view["left"],
                "right": view["right"],
            })

    def test_production_jsonl_reuses_only_identical_registered_measurements(self):
        facts = {"\"边界\n": ["原图", math.nan, math.inf, -math.inf]}
        shared = _PickleNode(7, facts)
        same_value = _PickleNode(7, facts)
        result = _report_write_view({
            "photo_geometry": {"lanes": [{
                "sequence_connections": {"measurements": [shared, same_value]},
                "sequence_polarity_views": {"source": {
                    "measurements": [shared],
                    "original_regions": [1],
                    "normalization_baseline": shared,
                }},
                "contact_material_stage": {
                    "measurements": [shared],
                    "normal_baseline": shared,
                },
            }, {"contact_material_stage": None}]},
            "outside_measurement_paths": shared,
        })
        measurements = result["photo_geometry"]["lanes"][0]["sequence_connections"]["measurements"]
        expected = (_json_text(result) + os.linesep).encode("utf-8")

        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with (patch.object(outputs, "append_summary_csv"),
                  patch.object(outputs._REPORT_JSON, "encode", wraps=outputs._REPORT_JSON.encode) as encoder):
                outputs.write_report_outputs_for_result(result, directory)
            self.assertEqual((directory / REPORT_JSONL_NAME).read_bytes(), expected)
            encoded = [call.args[0] for call in encoder.call_args_list]
            self.assertEqual(sum(node is measurements[0] for node in encoded), 2)
            self.assertEqual(sum(node is measurements[1] for node in encoded), 1)
            self.assertIs(result["outside_measurement_paths"], measurements[0])
            self.assertIsNot(measurements[0], measurements[1])
            self.assertEqual((_json_text(result) + os.linesep).encode("utf-8"), expected)

            public_path = directory / "public.jsonl"
            with patch.object(outputs, "_encode_shared_report_sections") as optimized:
                append_report_jsonl(public_path, result)
                optimized.assert_not_called()
            self.assertEqual(public_path.read_bytes(), expected)

    def test_nested_shared_proof_reuses_registered_measurements_and_preserves_bytes(self):
        @dataclass(frozen=True)
        class ContactStage:
            measurements: tuple[_PickleNode, ...]
            photo_span_reads: dict

        shared = _PickleNode(7, {"名称": "原图"})
        stage = ContactStage((shared,), {"original_reads": [1, 2, 3]})
        result = _report_write_view({"photo_geometry": {"lanes": [{
            "sequence_connections": {"measurements": [shared]},
            "contact_material_stage": stage,
            "independent_phase_review": {
                "cross_runner_parent_context": {"measurement_work": {"contact_material_stage": stage}},
            },
        }]}})
        record = result["photo_geometry"]["lanes"][0]
        measurement = record["sequence_connections"]["measurements"][0]
        reads = record["contact_material_stage"]["photo_span_reads"]

        baseline = (_json_text(result) + os.linesep).encode("utf-8")
        for budget, count in ((64 * 1024 * 1024, 1), (0, 2)):
            with self.subTest(budget=budget), TemporaryDirectory() as temporary:
                path = Path(temporary) / REPORT_JSONL_NAME
                with (patch.object(outputs, "_MAX_SHARED_ENCODING_BYTES", budget),
                      patch.object(outputs._REPORT_JSON, "encode", wraps=outputs._REPORT_JSON.encode) as encoder):
                    outputs._append_report_write_view_jsonl(path, result)
                self.assertEqual(path.read_bytes(), baseline)
                encoded = [call.args[0] for call in encoder.call_args_list]
                self.assertEqual(sum(node is reads for node in encoded), count)
                if budget:
                    self.assertEqual(sum(node is measurement for node in encoded), 1)

    def test_complete_competition_shares_only_the_same_source_and_fit_objects(self):
        domain = {"bounds": [0.0, 128.5], "name": "胶片"}
        scope = {"source_domain": domain, "members": [1, 2]}
        fit = {"coordinates": [0.0, 300.25]}
        other = {"coordinates": [-0.0, 300.25]}
        members = [{"admission": {"source_domain": domain}, "local_fit": fit,
                    "phase_assessment": {"best": fit}, "placement": {"sequence_fit": other}}]
        record = {"photo_geometry": {"lanes": [{"phase_competition_scopes": [scope],
                  "complete_phase_output": {"scopes": [scope], "members": members}}]}}
        with patch.object(outputs._REPORT_JSON, "encode", wraps=outputs._REPORT_JSON.encode) as encoder:
            chunks = outputs._encode_shared_report_sections(record)
        self.assertEqual(b"".join(chunks), _json_text(record).encode("utf-8"))
        nodes = [call.args[0] for call in encoder.call_args_list]
        self.assertEqual(sum(v is domain for v in nodes), 1)
        self.assertEqual(sum(v is fit for v in nodes), 1)

    def test_only_shared_trace_vectors_reuse_bytes_across_independent_membership_checks(self):
        traces = tuple(AdjacencyTraceCoverage(i, ("q",), (FiniteInterval(-0., 4.),), 5, 5, True)
                       for i in (2, 7))
        separate = tuple(replace(row) for row in traces)
        first = {"trace_coverage": traces, "normal_inference_required": False}
        second = {"trace_coverage": traces, "normal_inference_required": True}
        other = {"trace_coverage": separate, "normal_inference_required": True}
        member = {"phase_assessment": {"adjacency_observation_coverage": [first]},
                  "adjacency": {"coverage": [second, other]}}
        record = {"photo_geometry": {"lanes": [{"complete_phase_output": {"members": [member]}}]}}
        public = typed_read_model(record)
        private, seen = _report_write_view_with_marker_presence(record, BoundaryAxis.X, AdjacencyTraceCoverage)
        self.assertTrue(seen)

        def vectors(tree):
            item = tree["photo_geometry"]["lanes"][0]["complete_phase_output"]["members"][0]
            return [x["trace_coverage"] for x in (item["phase_assessment"]["adjacency_observation_coverage"]
                                                   + item["adjacency"]["coverage"])]

        left, right, duplicate = vectors(private)
        self.assertIs(left, right)
        self.assertIsNot(left, duplicate)
        self.assertIsNot(vectors(public)[0], vectors(public)[1])
        with patch.object(outputs._REPORT_JSON, "encode", wraps=outputs._REPORT_JSON.encode) as encoder:
            chunks = outputs._encode_shared_report_sections(private)
        self.assertEqual(sum(c.args[0] is left for c in encoder.call_args_list), 1)
        self.assertEqual(b"".join(chunks), _json_text(public).encode("utf-8"))
        with patch("x5crop.report.read_models._MAX_LOCAL_TEMPLATES", 0):
            separate_view = _report_write_view(record)
        self.assertEqual(separate_view, public)
        self.assertIsNot(vectors(separate_view)[0], vectors(separate_view)[1])

    def test_large_raster_text_only_skips_json_escaping_for_safe_ascii(self):
        text = "01aF" * (outputs._MIN_RASTER_LENGTH // 4)
        values = [text, text + '"', text + "\\", text + "\n", text + "\x00", text + "中📷", "abc", None, 42]
        lane = {"native_divider_ordinals": {"connected_optical": {"divider_rgb_hex": values}}}
        record = {"photo_geometry": {"lanes": [lane]}, "unrelated": text}
        expected = _json_text(record).encode("utf-8")
        chunks = outputs._encode_shared_report_sections(record)
        self.assertEqual(b"".join(chunks), expected)
        self.assertEqual(chunks.count(text.encode("ascii")), 1)
        for setting in ("_MAX_RASTER_LIST_ENTRIES", "_MAX_RASTER_PATHS"):
            with patch.object(outputs, setting, 0):
                self.assertIsNone(outputs._encode_shared_report_sections(record))
            with patch.object(outputs, setting, 1):
                self.assertEqual(b"".join(outputs._encode_shared_report_sections(record)), expected)

    def test_original_end_strip_and_rim_raster_check_every_escape_and_preserve_order(self):
        plain = "0f" * (outputs._MIN_RASTER_LENGTH // 2)
        unsafe = [plain + chr(i) for i in (*range(32), 34, 92)]
        ray = {"top": {"original_patch_hex": plain}, "bottom": {"original_patch_hex": plain + "图"}}
        texture = {"ends": {"first_end_rgb_hex": plain, "opposite_end_rgb_hex": plain + '"'},
                   "neighborhoods": [{"rgb_hex": s} for s in unsafe],
                   "rim_height": {"sections": [{"rays": [ray], "strip_rgb_hex": plain}],
                                  "interior": {"attempts": [{"original_rays": [ray]}]}}}
        optical = {"raster_texture": texture, "strip_scan": {"rail_blocks": [[plain, plain + " "]]}}
        lane = {"native_divider_ordinals": {"connected_optical": optical},
                "raster_exterior": {"profiles_hex": plain, "rail_runs_hex": plain + "\n"},
                "native_aperture_compartments": {"raster_measurement": {"dividers": [{"material_mask_hex": plain}]}}}
        record = {"photo_geometry": {"lanes": [lane]}}
        chunks = outputs._encode_shared_report_sections(record)
        self.assertEqual(b"".join(chunks), _json_text(record).encode("utf-8"))
        self.assertEqual(chunks.count(plain.encode("ascii")), 7)
        self.assertIn((plain + " ").encode("ascii"), chunks)
        with patch.object(outputs, "_MAX_RASTER_LIST_ENTRIES", 1):
            limited = outputs._encode_shared_report_sections(record)
        self.assertEqual(b"".join(limited), b"".join(chunks))
        self.assertLess(limited.count(plain.encode("ascii")), 7)

    def test_ordinal_and_bridge_rasters_are_bounded_and_escaped_independently(self):
        text = "a0b3" * (outputs._MIN_RASTER_LENGTH // 4)
        strips = [{"positive_mask_hex": text, "negative_mask_hex": text+'"',
                   "credible_mask_hex": text+"\n", "gradient_tail_mask_hex": text}]
        lane = {
            "native_optical_ordinals": {"strip_terminals": [{"original_rgb_hex": text}],
                                        "wall_reads": [[{"original_rail_rgb_hex": text}]],
                                        "rail_rgb_medians": [[text, text+"图"]]},
            "photo_frame_output_work": {"support_connection_evidence": {
                "interior_batch": {"strips": [{"peak_records_hex": text}]}}},
            "sequence_connections": {"signal_batch": {"strips": strips}},
        }
        record = {"photo_geometry": {"lanes": [lane]}}
        chunks = outputs._encode_shared_report_sections(record)
        self.assertEqual(b"".join(chunks), _json_text(record).encode("utf-8"))
        self.assertEqual(chunks.count(text.encode("ascii")), 6)
        with patch.object(outputs, "_MAX_RASTER_PATHS", 2):
            limited = outputs._encode_shared_report_sections(record)
        self.assertEqual(b"".join(limited), b"".join(chunks))
        self.assertEqual(limited.count(text.encode("ascii")), 2)

    def test_interior_stock_reads_keep_exact_json_including_failed_and_escaped_reads(self):
        text = "a03b" * outputs._MIN_RASTER_LENGTH
        optical = {"interior_pair": {"scan": {"terminal_rgb_hex": text}},
                   "interior_order": {"terminals": [{"rgb_hex": text}, {"rgb_hex": text+'"' }],
                                      "transverse_end": {"original_rgb_hex": text},
                                      "size": {"extra_medians_hex": text}}}
        record = {"photo_geometry": {"lanes": [{"native_divider_ordinals": {"connected_optical": optical}}]}}
        chunks = outputs._encode_shared_report_sections(record)
        self.assertEqual(b"".join(chunks), _json_text(record).encode("utf-8"))
        self.assertEqual(chunks.count(text.encode("ascii")), 4)

    def test_large_raster_inside_shared_proof_preserves_whole_record_and_failure_atomicity(self):
        text = "F" * outputs._MIN_RASTER_LENGTH
        stage = {"photo_span_reads": [{"twice_tiled_median_rgb_hex": text}]}
        lane = {"contact_material_stage": stage, "independent_phase_review": {
            "cross_runner_parent_context": {"measurement_work": {"contact_material_stage": stage}},
        }}
        record = {"photo_geometry": {"lanes": [lane]}}
        expected = (_json_text(record) + os.linesep).encode("utf-8")
        for budget in (0, outputs._MAX_SHARED_ENCODING_BYTES):
            with TemporaryDirectory() as temporary, patch.object(outputs, "_MAX_SHARED_ENCODING_BYTES", budget):
                path = Path(temporary) / "report.jsonl"
                outputs._append_report_write_view_jsonl(path, record)
                self.assertEqual(path.read_bytes(), expected)
                lane["guarded_raster_ordinals"] = {"terminal_reads": [{"inward_read": text + "\ud800"}]}
                with self.assertRaises(UnicodeEncodeError):
                    outputs._append_report_write_view_jsonl(path, record)
                self.assertEqual(path.read_bytes(), expected)
                del lane["guarded_raster_ordinals"]

    def test_optimized_jsonl_does_not_append_before_every_chunk_encodes(self):
        measurement = {"value": "边界"}
        result = {"photo_geometry": {"lanes": [{
            "sequence_connections": {"measurements": [measurement, measurement]},
        }]}}
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.jsonl"
            outputs._append_report_write_view_jsonl(path, result)
            before = path.read_bytes()
            for value, error in ((object(), TypeError), ("\ud800", UnicodeEncodeError)):
                with self.subTest(error=error.__name__):
                    result["last"] = value
                    with self.assertRaises(error):
                        outputs._append_report_write_view_jsonl(path, result)
                    self.assertEqual(path.read_bytes(), before)

    def test_non_encodable_opaque_and_recursive_records_leave_existing_jsonl_unchanged(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.jsonl"
            append_report_jsonl(path, {"ok": "已写入"})
            before = path.read_bytes()

            opaque = _report_write_view({"opaque": object()})
            with self.assertRaises(TypeError):
                append_report_jsonl(path, opaque)
            self.assertEqual(path.read_bytes(), before)

            for convert in (typed_read_model, _report_write_view):
                recursive_dict = {"cycle": None}
                recursive_dict["cycle"] = recursive_dict
                with self.assertRaises((RecursionError, ValueError)):
                    convert(recursive_dict)

                recursive_list = []
                recursive_list.append(recursive_list)
                with self.assertRaises((RecursionError, ValueError)):
                    convert(recursive_list)

            recursive = {"cycle": None}
            recursive["cycle"] = recursive
            with self.assertRaises((RecursionError, ValueError)):
                append_report_jsonl(path, recursive)
            self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
