"""Profile policy contract. The coordinator runs this on the server."""
import ast
import importlib.util
import io
import json
import re
import sys
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location(
    "profile_lock_inspector", ROOT / "src" / "motor_ai_sim" / "cad" / "profile_lock.py")
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)


class ProfileLockPolicyTest(unittest.TestCase):
    def test_schema_is_exactly_partitioned(self):
        yaml = (ROOT / "config" / "motor_config.yaml").read_text(encoding="utf-8")
        schema = yaml.split("geometry_schema:", 1)[1].split("parameter_groups:", 1)[0]
        yaml_keys = set(re.findall(r"^  ([a-z][a-z0-9_]*):\s*$", schema, re.M))
        source = (ROOT / "src" / "motor_ai_sim" / "routes" / "_validation.py").read_text(encoding="utf-8")
        fallback = set()
        for node in ast.parse(source).body:
            if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", None) == "SCHEMA_FALLBACK":
                fallback = {key.value for key in node.value.keys}
        self.assertEqual(len(yaml_keys), 33)
        self.assertEqual(len(fallback), 15)
        self.assertEqual(P.LOCKED_KEYS | P.FREE_KEYS, yaml_keys | fallback)
        self.assertFalse(P.LOCKED_KEYS & P.FREE_KEYS)
        self.assertIn("rotor_house_height", P.LOCKED_KEYS)
        self.assertIn("motor_length", P.LOCKED_KEYS)
        self.assertIn("stator_outer_notches", P.LOCKED_KEYS)
        self.assertIn("wire_width", P.FREE_KEYS)
        builder = (ROOT / "src" / "motor_ai_sim" / "geometry" /
                   "motor_geometry.py").read_text(encoding="utf-8")
        unused = set()
        for node in ast.parse(builder).body:
            if isinstance(node, ast.Assign) and any(
                    getattr(target, "id", None) == "UNUSED_GEOMETRY_KEYS"
                    for target in node.targets):
                unused = set(ast.literal_eval(node.value.args[0]))
        self.assertTrue(unused)
        self.assertFalse(P.PROFILE_KEYS & unused)

    def test_stored_parameter_rows_use_expression_and_unit(self):
        def doc(expr, unit="mm", comment="", model=False):
            return {"params": [{"name": "air_gap", "expr": expr, "unit": unit,
                                "comment": comment, "model": model}]}
        self.assertEqual(P.differences(doc("0.250 mm"), doc("0.25 mm", comment="edit", model=True)), [])
        self.assertEqual(P.differences(doc("0.25", "mm"), doc("0.025", "cm")), [])
        self.assertEqual(P.differences(doc("0.25 mm"), doc("0.25 mm", "deg"))[0]["key"], "air_gap")
        self.assertEqual(P.differences(doc("0.25 mm"), doc("0.3 mm"))[0]["new"], 0.3)

    def test_named_expression_with_nonbase_declared_unit_fails_closed(self):
        base = {"params": [{"name": "driver", "expr": "2 mm", "unit": "mm"},
                           {"name": "air_gap", "expr": "driver", "unit": "cm"}]}
        changed = {"params": [{"name": "driver", "expr": "2 mm", "unit": "mm"},
                              {"name": "air_gap", "expr": "20 mm", "unit": "mm"}]}
        self.assertEqual(P.differences(base, changed)[0]["key"], "air_gap")
        self.assertEqual(P.differences(base, base), [])
        dependent = {"params": [{"name": "driver", "expr": "3 mm", "unit": "mm"},
                                {"name": "air_gap", "expr": "driver", "unit": "cm"}]}
        self.assertEqual(P.differences(base, dependent)[0]["key"], "air_gap")

    def test_real_shape_core_sketch_and_constraint_dependency(self):
        def design(point=1.0, dimension="2 mm", holder=3.0):
            return {"params": [{"name": "d44", "expr": dimension, "unit": "mm"}],
                    "components": [{"id": 4, "name": "Stator"},
                                   {"id": 7, "name": "Stator_holder"}],
                    "features": [
                        {"id": 10, "name": "Generic outline", "type": "sketch", "component": 4,
                         "sketch": {"points": [{"id": "p1", "pos": [point, 0]},
                                               {"id": "p2", "pos": [0, 0]}],
                                    "curves": [{"id": "l1", "type": "line", "a": 0, "b": 1}],
                                    "constraints": [{"param": "d44", "type": "distance_x",
                                                     "p": 0, "q": 1, "value": 2.0}]}},
                        {"id": 11, "name": "StatorSheet", "type": "extrude", "component": 4,
                         "sketch": 10, "body_names": ["Sheet"]},
                        {"id": 20, "name": "Holder outline", "type": "sketch", "component": 7,
                         "sketch": {"points": [{"id": "p1", "pos": [holder, 0]}],
                                    "curves": [], "constraints": []}}]}
        model = {"die": "Example"}
        self.assertEqual(P.compare(model, design(), design(holder=4.0))["changes"], [])
        self.assertIn("features:Generic outline",
                      {r["key"] for r in P.compare(model, design(), design(point=1.5))["changes"]})
        self.assertIn("features:Generic outline",
                      {r["key"] for r in P.compare(model, design(), design(dimension="3 mm"))["changes"]})

    def test_feature_dependency_chain_is_order_independent(self):
        def doc(point=1.0, reverse=False):
            features = [
                {"id": 1, "name": "Generic outline", "type": "sketch",
                 "sketch": {"points": [{"id": "p1", "pos": [point, 0]},
                                       {"id": "p2", "pos": [0, 0]}],
                            "curves": [{"id": "l1", "type": "line", "a": 0, "b": 1}],
                            "constraints": []}},
                {"id": 2, "name": "Intermediate", "type": "pattern", "features": [1]},
                {"id": 3, "name": "StatorSheet", "type": "extrude", "features": [2]},
            ]
            return {"features": list(reversed(features)) if reverse else features}
        model = {"die": "Example"}
        self.assertEqual(P.compare(model, doc(), doc(reverse=True))["changes"], [])
        self.assertIn("features:Generic outline",
                      {r["key"] for r in P.compare(model, doc(), doc(1.5, True))["changes"]})

    def test_equivalent_expression_and_units(self):
        self.assertEqual(P.differences({"parameters": {"air_gap": "40 mm"}},
                                       {"parameters": {"air_gap": "20*2 mm"}}), [])
        self.assertEqual(P.differences({"parameters": {"air_gap": "40 mm"}},
                                       {"parameters": {"air_gap": "4 cm"}}), [])
        self.assertEqual(P.differences({"parameters": {"air_gap": "40 mm"}},
                                       {"parameters": {"air_gap": "40 deg"}})[0]["key"], "air_gap")

    def test_dependency_is_evaluated_against_each_version(self):
        base = {"parameters": [{"name": "wire_width", "expression": "2 mm"},
                               {"name": "air_gap", "expression": "wire_width / 2"}]}
        new = {"parameters": [{"name": "wire_width", "expression": "4 mm"},
                              {"name": "air_gap", "expression": "wire_width / 2"}]}
        self.assertEqual(P.differences(base, new)[0]["key"], "air_gap")

    def test_unsupported_expression_detects_changed_dependency(self):
        base = {"parameters": {"air_gap": "sin(driver) * 1 mm", "driver": 1}}
        new = {"parameters": {"air_gap": "sin(driver) * 1 mm", "driver": 2}}
        self.assertEqual(P.differences(base, new)[0]["key"], "air_gap")

    def test_all_configuration_rows_are_protected_without_order_noise(self):
        base = {"configs": {"columns": [{"param": "motor_length"}, {"param": "wire_width"}],
                            "rows": [{"name": "L10", "cells": ["10 mm", "2 mm"]},
                                     {"name": "L20", "cells": ["20 mm", "2 mm"]}]}}
        reordered = {"configs": {"columns": [{"param": "wire_width"}, {"param": "motor_length"}],
                                 "rows": [{"name": "L20", "cells": ["2 mm", "20.0 mm"]},
                                          {"name": "L10", "cells": ["2 mm", "10 mm"]}]}}
        self.assertEqual(P.differences(base, reordered), [])
        reordered["configs"]["rows"][0]["cells"][1] = "21 mm"
        self.assertEqual(P.differences(base, reordered)[0]["key"], "config:L20:motor_length")
        renamed = {"configs": {"columns": [{"param": "motor_length"}],
                               "rows": [{"name": "L30", "cells": ["20 mm"]}]}}
        self.assertIn("config:L20:motor_length", {r["key"] for r in P.differences(base, renamed)})
        self.assertTrue(P.locked_model({}, {"document": base}))
        self.assertEqual(P.config_values({"document": base})["config:L20:motor_length"], 20.0)

    def test_missing_and_added_locked_names_are_changes(self):
        self.assertEqual(P.differences({"parameters": {"air_gap": ".5"}},
                                       {"parameters": {}})[0]["new"], "(missing)")
        self.assertEqual(P.differences({"parameters": {}},
                                       {"parameters": {"air_gap": ".5"}})[0]["old"], "(missing)")

    def test_duplicate_locked_parameter_fails_closed(self):
        doc = {"parameters": [{"name": "air_gap", "expression": "1 mm"},
                              {"name": "air_gap", "expression": "2 mm"}]}
        with self.assertRaises(P.ProfileLockError):
            P.differences(doc, {"parameters": {"air_gap": "1 mm"}})

    def test_decoy_table_cannot_hide_actual_profile(self):
        base = {"parameters": {"unrelated": 2}, "params": {"air_gap": "0.2 mm"}}
        new = {"parameters": {"unrelated": 2}, "params": {"air_gap": "0.3 mm"}}
        self.assertEqual(P.differences(base, new)[0]["key"], "air_gap")
        with self.assertRaises(P.ProfileLockError):
            P.parameters({"parameters": {"air_gap": "0.2 mm"},
                          "params": {"air_gap": "0.3 mm"}})

    def test_board_without_reference_or_profile_is_untouched(self):
        board = {"parameters": {"width": "40 mm"}, "sketches": [{"name": "Board", "points": [1, 2]}]}
        self.assertFalse(P.locked_model({"title": "board", "config": "Main"}, board))
        self.assertEqual(P.compare({"title": "board", "config": "Main"}, board,
                                   {"parameters": {"width": "50 mm"}})["changes"], [])

    def test_named_profile_sketch_changes_but_unknown_edit_warns(self):
        base = {"sketches": [{"name": "StatorSketch", "points": [[0, 1], [1, 0]]},
                             {"name": "OtherSketch", "points": [[0, 0]]}]}
        new = {"sketches": [{"name": "StatorSketch", "points": [[1, 0], [0, 1]]},
                            {"name": "OtherSketch", "points": [[1, 1]]}]}
        result = P.compare({"die": "Example", "config": "L10"}, base, new)
        self.assertEqual(result["changes"][0]["key"], "sketches:StatorSketch")
        self.assertTrue(result["warnings"])

    def test_format_and_id_order_do_not_change_profile(self):
        base = {"format_version": 1, "parameters": [{"name": "air_gap", "value": 0.2}],
                "sketches": [{"id": 1, "name": "StatorSketch", "points": [[0, 1]],
                              "feature_ids": [1, 2], "sketch_id": 10}]}
        new = {"format_version": 2, "parameters": [{"name": "air_gap", "value": 0.2}],
               "sketches": [{"id": 99, "name": "StatorSketch", "points": [[0, 1]],
                             "feature_ids": [7, 9], "sketch_id": 80}]}
        self.assertEqual(P.compare({"die": "Example"}, base, new)["changes"], [])

    def test_known_sketch_reference_rewiring_is_refused(self):
        sketches = [{"id": 1, "name": "StatorSketch", "points": [[0, 0]]},
                    {"id": 2, "name": "RotorSketch", "points": [[1, 0]]}]
        base = {"sketches": sketches, "features": [{"name": "StatorCore", "sketch_id": 1}]}
        new = {"sketches": sketches, "features": [{"name": "StatorCore", "sketch_id": 2}]}
        self.assertEqual(P.compare({"die": "Example", "config": "L10"}, base, new)
                         ["changes"][0]["key"], "features:StatorCore")

    def test_unresolved_reference_change_warns(self):
        base = {"features": [{"name": "StatorCore", "source_id": 111}]}
        new = {"features": [{"name": "StatorCore", "source_id": 222}]}
        result = P.compare({"die": "Example", "config": "L10"}, base, new)
        self.assertEqual(result["changes"], [])
        self.assertTrue(result["warnings"])

    def test_duplicate_entity_names_make_rewiring_uncertain(self):
        sketches = [{"id": 1, "name": "StatorSketch", "points": [[0, 0]]},
                    {"id": 2, "name": "StatorSketch", "points": [[0, 0]]}]
        base = {"sketches": sketches, "features": [{"name": "StatorCore", "sketch_id": 1}]}
        new = {"sketches": sketches, "features": [{"name": "StatorCore", "sketch_id": 2}]}
        result = P.compare({"die": "Example", "config": "L10"}, base, new)
        self.assertEqual(result["changes"], [])
        self.assertTrue(result["warnings"])

    def test_unattributed_body_change_in_nested_document_warns(self):
        base = {"design": {"bodies": [{"name": "Unknown", "brep": "old"}]}}
        new = {"design": {"bodies": [{"name": "Unknown", "brep": "new"}]}}
        result = P.compare({"die": "Example", "config": "L10"}, base, new)
        self.assertEqual(result["changes"], [])
        self.assertTrue(result["warnings"])

    def test_imported_part_or_placement_change_warns(self):
        base = {"occurrences": [{"name": "Auxiliary", "component": 8}],
                "parts": {"Auxiliary": {"opaque": "old"}}}
        new = {"occurrences": [{"name": "Auxiliary", "component": 9}],
               "parts": {"Auxiliary": {"opaque": "new"}}}
        result = P.compare({"die": "Example"}, base, new)
        self.assertEqual(result["changes"], [])
        self.assertTrue(result["warnings"])

    def test_zip_document_and_catalogue_mark(self):
        doc = {"parameters": [{"name": "air_gap", "expression": "0.1 mm"}]}
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("document.json", json.dumps(doc))
        loaded = P.parse_design(stream.getvalue())
        self.assertEqual(P.catalogue_differences({"die": "Example"}, loaded,
                                                 {"geometry": {"air_gap": 0.2}}),
                         [{"key": "air_gap", "model": 0.1, "catalogue": 0.2}])
        # A sparse legacy model has no declared value to compare.
        self.assertEqual(P.catalogue_differences({"die": "Example"}, {"parameters": {}},
                                                 {"geometry": {"motor_length": 10}}), [])

    def test_bad_json_is_not_an_ambiguous_base(self):
        with self.assertRaises(P.ProfileLockError):
            P.parse_design(b'{"parameters":{"air_gap":1,"air_gap":2}}')
        with self.assertRaises(P.ProfileLockError):
            P.parse_design(b'{"parameters":{"air_gap":NaN}}')


if __name__ == "__main__":
    unittest.main()
