"""Focused tests for compact process animation records."""
import json
import tempfile
import unittest
from pathlib import Path

from motor_ai_sim.machining.process import build_process, write_process


class ProcessAnimationRecordTests(unittest.TestCase):
    def setUp(self):
        self.catalogue = {
            "machine": {"collet_size": "ER20", "nut_id": "nut-1", "nut_thread": "M25x1.5",
                        "body_diameter_mm": 80, "body_start_mm": 19, "assumed": True,
                        "source": "assumed test installation"},
            "tools": [{"id": "nut-1", "kind": "nut", "diameter_mm": 34,
                        "overall_length_mm": 20},
                       {"id": "collet-1", "kind": "collet", "maker": "Example maker",
                        "article": "ER20-4", "collet_size": "ER20", "clamp_min_mm": 3,
                        "clamp_max_mm": 4, "diameter_mm": None, "overall_length_mm": None,
                        "enabled": True},
                       {"id": "mill-1", "kind": "square", "name": "M4",
                        "diameter_mm": 4, "corner_radius_mm": 0, "flute_length_mm": 12,
                        "neck_diameter_mm": 3.8, "shank_mm": 4, "overall_length_mm": 50,
                        "teeth": 3}],
        }
        self.part = {
            "verdict": "Can be made",
            "route": [{"id": "M01", "type": "roughing", "title": "Bulk roughing",
                       "stage": "rough", "setup": "S1", "tool": "M4", "catalogue_id": "mill-1",
                       "feed_mm_min": 120, "cutting_min": 2.5, "needed_stickout_mm": 18,
                       "collet_size": "ER20"}],
            "process_tools": [],
            "checker_cutters": [{"catalogue_id": "mill-1", "name": "M4", "stickout": 18}],
        }
        self.result = {"verdict": "ready", "setups": [{"id": "S1", "direction": [0, 0, 1],
                                                            "frame": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}],
                       "remaining_material": {"volume_mm3": 12},
                       "resolution": {"reach_grid_mm": .1}}

    def test_route_stage_and_checker_free_length_are_preserved(self):
        row = build_process(self.part, self.result, [], {"bbox_mm": [[0, 0, 0], [10, 10, 10]]},
                            self.catalogue, {})["operations"][0]
        self.assertEqual(row["stage"], "rough")
        self.assertEqual(row["cutting_minutes"], 2.5)
        self.assertEqual(row["tool"]["dimensions_mm"]["free_length"], 18)
        self.assertEqual(row["tool"]["assembly"]["collet"]["dimensions_mm"],
                         {"outer_diameter": 21.0, "length": 31.5})
        self.assertEqual(row["path"], [])
        self.assertIsNotNone(row["unsupported_reason"])

    def test_stage_fallback_and_explicit_missing_geometry(self):
        self.part["route"][0].pop("stage")
        row = build_process(self.part, self.result, [], {}, self.catalogue, {})["operations"][0]
        self.assertEqual(row["stage"], "rough")
        payload = build_process(self.part, self.result, [], {}, self.catalogue, {}, triangles=[])
        self.assertFalse(payload["stock"]["valid"])
        self.assertIsNone(payload["calculation"]["volume_check"]["within_2_percent"])
        self.assertTrue(any("display-mesh" in limit for limit in payload["limits"]))

    def test_writer_is_compact_deterministic_and_bounded(self):
        payload = build_process(self.part, self.result, [], {}, self.catalogue, {})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "process.json"
            raw = write_process(path, payload)
            self.assertEqual(raw, path.read_bytes())
            self.assertEqual(json.loads(raw), payload)
            self.assertLess(len(raw), 3 * 1024 * 1024)

    def test_selected_machine_route_list_and_total_time_are_used(self):
        self.part.pop("route")
        self.part["machine_routes"] = [{"id": "lathe_mill", "operations": [
            {"id": "M01", "type": "milling", "title": "Wall finish", "setup": "S1",
             "tool": "M4", "catalogue_id": "mill-1", "cutting_min": 3.0, "total_min": 4.2,
             "collet_size": "ER20"}]}]
        self.part["selected_machine_route"] = "lathe_mill"
        payload = build_process(self.part, self.result, [], {}, self.catalogue, {})
        self.assertEqual(payload["route_id"], "lathe_mill")
        self.assertEqual(payload["operations"][0]["cutting_minutes"], 3.0)
        self.assertEqual(payload["operations"][0]["total_minutes"], 4.2)

    def test_missing_catalogue_collet_is_not_substituted(self):
        self.catalogue["tools"] = [r for r in self.catalogue["tools"] if r["kind"] != "collet"]
        tool = build_process(self.part, self.result, [], {}, self.catalogue, {})["operations"][0]["tool"]
        self.assertIsNone(tool["assembly"]["collet"]["dimensions_mm"])
        self.assertIn("collet.catalogue_match", tool["missing_dimensions"])

    def test_route_stickout_wins_over_larger_checker_stickout(self):
        self.part["route"][0]["needed_stickout_mm"] = 26
        self.part["checker_cutters"] = [{"catalogue_id": "mill-1", "name": "M4", "stickout": 45}]
        row = build_process(self.part, self.result, [], {}, self.catalogue, {})["operations"][0]
        self.assertEqual(row["tool"]["dimensions_mm"]["free_length"], 26)
        self.assertEqual(row["tool"]["free_length_assumed"], False)

    def test_sparse_process_record_merges_catalogue_dimensions_and_basis_fallback(self):
        self.part["process_tools"] = [{"catalogue_id": "mill-1", "name": "M4", "diameter": 4}]
        operation = self.part["route"][0]
        operation.pop("needed_stickout_mm")
        operation.pop("stage")
        operation.pop("feed_mm_min")
        operation["basis"] = {"needed_stickout_mm": 22, "stage": "finish", "feed_mm_min": 75}
        self.part["checker_cutters"] = [{"catalogue_id": "mill-1", "name": "M4", "stickout": 45}]
        row = build_process(self.part, self.result, [], {}, self.catalogue, {})["operations"][0]
        self.assertEqual(row["tool"]["dimensions_mm"]["shank_diameter"], 4)
        self.assertEqual(row["tool"]["dimensions_mm"]["free_length"], 22)
        self.assertEqual(row["stage"], "finish")
        self.assertEqual(row["feed_mm_min"], 75)
        self.assertEqual(row["tool"]["free_length_assumed"], False)
        self.assertEqual(row["tool_axis_convention"], "local +Z points from cutter tip toward spindle")

    def test_checker_max_stickout_is_assumed_only_as_fallback(self):
        self.part["route"][0].pop("needed_stickout_mm")
        self.part["checker_cutters"] = [{"catalogue_id": "mill-1", "name": "M4", "stickout": 12},
                                         {"catalogue_id": "mill-1", "name": "M4", "stickout": 45}]
        tool = build_process(self.part, self.result, [], {}, self.catalogue, {})["operations"][0]["tool"]
        self.assertEqual(tool["dimensions_mm"]["free_length"], 45)
        self.assertTrue(tool["free_length_assumed"])
        self.assertEqual(tool["free_length_source"], "maximum checker stickout fallback")

    def test_writer_uses_exact_artifact_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "3 MB"):
                write_process(Path(folder) / "process.json", {"blob": "x" * 3_000_000})


if __name__ == "__main__":
    unittest.main()
