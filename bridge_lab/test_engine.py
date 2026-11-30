"""Bridge-Lab FEM engine and animation tests (unittest + pytest compatible)."""
from __future__ import annotations

import json
import math
import sys
import unittest
from pathlib import Path

_ROOT_DIR = Path(__file__).resolve().parent.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from bridge_lab.anim import base_frame, build_frames
from bridge_lab.engine import analyze_bridge, beam_analysis, validate_design
from bridge_lab.test import _make_tools

PROBLEMS_DIR = Path(__file__).parent / "problems"

# Statically determinate Pratt truss for 12m span (resilience.json)
_PRATT_DESIGN = {
    "nodes": [
        {"id": "N1", "x_m": 3, "y_m": 3},
        {"id": "N2", "x_m": 6, "y_m": 3},
        {"id": "N3", "x_m": 9, "y_m": 3},
    ],
    "members": [
        {"id": "m1", "a": "D0", "b": "N1", "profile": "L"},
        {"id": "m2", "a": "N1", "b": "N2", "profile": "L"},
        {"id": "m3", "a": "N2", "b": "N3", "profile": "L"},
        {"id": "m4", "a": "N3", "b": "D4", "profile": "L"},
        {"id": "m5", "a": "D1", "b": "N1", "profile": "L"},
        {"id": "m6", "a": "D2", "b": "N2", "profile": "L"},
        {"id": "m7", "a": "D3", "b": "N3", "profile": "L"},
        {"id": "m8", "a": "N1", "b": "D2", "profile": "L"},
        {"id": "m9", "a": "D2", "b": "N3", "profile": "L"},
    ],
}


def _load_problem(name: str) -> dict:
    return json.loads((PROBLEMS_DIR / f"{name}.json").read_text(encoding="utf-8"))


class TestBridgeEngine(unittest.TestCase):
    def test_analyze_bridge_returns_expected_types(self):
        problem = _load_problem("resilience")
        result = analyze_bridge(problem, _PRATT_DESIGN)

        self.assertIsInstance(result.passed, bool)
        self.assertIsInstance(result.valid, bool)
        self.assertIsInstance(result.cost, float)
        self.assertIsInstance(result.issues, list)
        self.assertTrue(result.first_failure is None or isinstance(result.first_failure, dict))
        # Determinate truss must fail under damage (removing any single added member makes it unstable or overstressed)
        self.assertTrue(result.valid)
        self.assertFalse(result.passed)

    def test_invalid_design_reports_issues(self):
        problem = _load_problem("resilience")
        bad_design = {
            "nodes": [{"id": "N1", "x_m": 3, "y_m": 3}],
            "members": [{"id": "m1", "a": "D0", "b": "NOEXIST", "profile": "L"}],
        }
        result = analyze_bridge(problem, bad_design)
        self.assertFalse(result.valid)
        self.assertGreater(len(result.issues), 0)

    def test_duplicate_node_float_vs_int_rejected(self):
        problem = _load_problem("resilience")
        # D1 is at (3, 0) as int; submitting (3.0, 0.0) must be caught as overlapping node
        dup_design = {
            "nodes": [{"id": "N1", "x_m": 3.0, "y_m": 0.0}],
            "members": [
                {"id": "m1", "a": "D0", "b": "N1", "profile": "L"},
                {"id": "m2", "a": "N1", "b": "D2", "profile": "L"},
                {"id": "m3", "a": "D1", "b": "N1", "profile": "L"},
            ],
        }
        res = validate_design(dup_design, problem)
        self.assertIsNone(res.get("design"))
        self.assertTrue(any("重合" in msg for msg in res["issues"]))

    def test_boolean_coord_rejected(self):
        problem = _load_problem("resilience")
        res = validate_design(
            {"nodes": [{"id": "N1", "x_m": True, "y_m": 1}], "members": []},
            problem,
        )
        self.assertIsNone(res.get("design"))

    def test_singular_mechanism_does_not_crash(self):
        # Rectangle with missing diagonal: positive diagonal stiffness, singular matrix
        problem = _load_problem("resilience")
        problem["advanced"] = {"kind": "static"}
        problem.pop("damage", None)
        mechanism_design = {
            "nodes": [
                {"id": "N1", "x_m": 3, "y_m": 3},
                {"id": "N2", "x_m": 6, "y_m": 3},
                {"id": "N3", "x_m": 9, "y_m": 3},
            ],
            "members": [
                {"id": "m1", "a": "D0", "b": "N1", "profile": "L"},
                {"id": "m2", "a": "N1", "b": "N2", "profile": "L"},
                {"id": "m3", "a": "N2", "b": "N3", "profile": "L"},
                {"id": "m4", "a": "N3", "b": "D4", "profile": "L"},
                {"id": "m5", "a": "D1", "b": "N1", "profile": "L"},
                {"id": "m6", "a": "D2", "b": "N2", "profile": "L"},
                {"id": "m7", "a": "D3", "b": "N3", "profile": "L"},
                # No diagonals at D1/D2/D3 -> geometrically unstable mechanism
                {"id": "m8", "a": "D1", "b": "N2", "profile": "L"},
                # Still leave D3-N3-N2-D2 rectangle unbraced
            ],
        }
        # Remove m8 to guarantee pure unbraced mechanism while keeping >=3 non-collinear at each N*
        mechanism_design["members"].pop()
        result = analyze_bridge(problem, mechanism_design)
        self.assertTrue(result.valid)
        self.assertFalse(result.passed)
        self.assertTrue(len(result.issues) > 0)

    def test_beam_analysis_interior_moment_peak(self):
        # Simply supported beam span=10, w=1000 N/m, point load 1000 N at x=1.0
        # R_left = 5000 + 900 = 5900. For x > 1, V(x) = 4900 - 1000*x = 0 at xm = 4.9.
        # Exact M(4.9) = 5900*4.9 - 1000*(4.9-1.0) - 500*4.9^2 = 13005.0
        ba = beam_analysis(span=10.0, EI=1e7, w=1000.0, point_loads=[{"x_m": 1.0, "force_N": 1000.0}])
        self.assertAlmostEqual(ba["maxMoment"], 13005.0, places=5)

    def test_no_build_zones_rejected(self):
        problem = _load_problem("convoy")
        # ceiling zone is minY_m=0.5..5; node at y=1.0 must be rejected
        bad_design = {
            "nodes": [{"id": "N1", "x_m": 6, "y_m": 1.0}],
            "members": [
                {"id": "m1", "a": "D2", "b": "N1", "profile": "L"},
                {"id": "m2", "a": "D3", "b": "N1", "profile": "L"},
                {"id": "m3", "a": "D4", "b": "N1", "profile": "L"},
            ],
        }
        res = validate_design(bad_design, problem)
        self.assertIsNone(res.get("design"))
        self.assertTrue(any("禁建区" in msg for msg in res["issues"]))

    def test_load_cases_evaluated(self):
        problem = _load_problem("convoy")
        # Valid under-deck truss along D0..D9 (every 2m) avoiding ceiling (y>=0.5)
        # and navigation windows (x in [3,4] or [14,15], y<=-1.5)
        nodes = [
            {"id": "N1", "x_m": 2, "y_m": -1.0},
            {"id": "N2", "x_m": 5, "y_m": -1.0},
            {"id": "N3", "x_m": 8, "y_m": -2.0},
            {"id": "N4", "x_m": 10, "y_m": -2.0},
            {"id": "N5", "x_m": 13, "y_m": -1.0},
            {"id": "N6", "x_m": 16, "y_m": -1.0},
        ]
        members = [
            {"id": "m1", "a": "D0", "b": "N1", "profile": "L"},
            {"id": "m2", "a": "D1", "b": "N1", "profile": "L"},
            {"id": "m3", "a": "D2", "b": "N1", "profile": "L"},
            {"id": "m4", "a": "N1", "b": "N2", "profile": "L"},
            {"id": "m5", "a": "D2", "b": "N2", "profile": "L"},
            {"id": "m6", "a": "D3", "b": "N2", "profile": "L"},
            {"id": "m7", "a": "N2", "b": "N3", "profile": "L"},
            {"id": "m8", "a": "D3", "b": "N3", "profile": "L"},
            {"id": "m9", "a": "D4", "b": "N3", "profile": "L"},
            {"id": "m10", "a": "N3", "b": "N4", "profile": "L"},
            {"id": "m11", "a": "D4", "b": "N4", "profile": "L"},
            {"id": "m12", "a": "D5", "b": "N4", "profile": "L"},
            {"id": "m13", "a": "D6", "b": "N4", "profile": "L"},
            {"id": "m14", "a": "N4", "b": "N5", "profile": "L"},
            {"id": "m15", "a": "D6", "b": "N5", "profile": "L"},
            {"id": "m16", "a": "D7", "b": "N5", "profile": "L"},
            {"id": "m17", "a": "N5", "b": "N6", "profile": "L"},
            {"id": "m18", "a": "D7", "b": "N6", "profile": "L"},
            {"id": "m19", "a": "D8", "b": "N6", "profile": "L"},
            {"id": "m20", "a": "D9", "b": "N6", "profile": "L"},
        ]
        res = analyze_bridge(problem, {"nodes": nodes, "members": members})
        self.assertTrue(res.valid, f"Unexpected issues: {res.issues}")
        if not res.passed and res.first_failure:
            self.assertIn("case_id", res.first_failure)

    def test_cargo_lift_tool_schema_and_validation(self):
        problem = _load_problem("cargo-lift")
        tools = _make_tools(problem)
        design_props = tools[0]["parameters"]["properties"]["design"]["properties"]
        self.assertIn("mechanism", design_props)

        # Missing mechanism should fail validation
        res = validate_design({"nodes": [], "members": []}, problem)
        self.assertIsNone(res.get("design"))
        self.assertTrue(any("mechanism" in msg for msg in res["issues"]))

        # Valid structural truss + valid mechanism runs through cargo-lift solver cleanly
        valid_lift = {
            "nodes": [
                {"id": "N1", "x_m": 2, "y_m": -1.5},
                {"id": "N2", "x_m": 4, "y_m": -1.5},
                {"id": "N3", "x_m": 6, "y_m": -1.5},
                {"id": "N4", "x_m": 8, "y_m": -1.5},
                {"id": "N5", "x_m": 10, "y_m": -1.5},
            ],
            "members": [
                {"id": "m1", "a": "D0", "b": "N1", "profile": "L"},
                {"id": "m2", "a": "D1", "b": "N1", "profile": "L"},
                {"id": "m3", "a": "N1", "b": "N2", "profile": "L"},
                {"id": "m4", "a": "D1", "b": "N2", "profile": "L"},
                {"id": "m5", "a": "D2", "b": "N2", "profile": "L"},
                {"id": "m6", "a": "N2", "b": "N3", "profile": "L"},
                {"id": "m7", "a": "D2", "b": "N3", "profile": "L"},
                {"id": "m8", "a": "D3", "b": "N3", "profile": "L"},
                {"id": "m9", "a": "N3", "b": "N4", "profile": "L"},
                {"id": "m10", "a": "D3", "b": "N4", "profile": "L"},
                {"id": "m11", "a": "D4", "b": "N4", "profile": "L"},
                {"id": "m12", "a": "N4", "b": "N5", "profile": "L"},
                {"id": "m13", "a": "D4", "b": "N5", "profile": "L"},
                {"id": "m14", "a": "D5", "b": "N5", "profile": "L"},
                {"id": "m15", "a": "D6", "b": "N5", "profile": "L"},
            ],
            "mechanism": {"actuator_node": "N2", "open_deg": 45},
        }
        res_lift = analyze_bridge(problem, valid_lift)
        self.assertTrue(res_lift.valid, f"Unexpected issues: {res_lift.issues}")
        self.assertGreater(res_lift.cost, 0.0)

    def test_assembly_requires_empty_root_and_evaluates_valid_twin_leaf(self):
        problem = _load_problem("twin-leaf")
        res = validate_design({"nodes": [{"id": "N1", "x_m": 2, "y_m": 2}], "members": []}, problem)
        self.assertIsNone(res.get("design"))
        self.assertTrue(any("assembly" in msg for msg in res["issues"]))

        def _make_leaf(span_nodes: int) -> dict:
            nodes = [{"id": f"N{i}", "x_m": 2 * i, "y_m": -1.5} for i in range(1, span_nodes)]
            members = []
            mid = 1
            for i in range(1, span_nodes):
                members.append({"id": f"m{mid}", "a": f"D{i-1}", "b": f"N{i}", "profile": "L"}); mid += 1
                members.append({"id": f"m{mid}", "a": f"D{i}", "b": f"N{i}", "profile": "L"}); mid += 1
                if i > 1:
                    members.append({"id": f"m{mid}", "a": f"N{i-1}", "b": f"N{i}", "profile": "L"}); mid += 1
            members.append({"id": f"m{mid}", "a": f"D{span_nodes}", "b": f"N{span_nodes-1}", "profile": "L"})
            return {
                "nodes": nodes,
                "members": members,
                "mechanism": {"actuator_node": "N2", "open_deg": 60},
            }

        asm_design = {
            "nodes": [],
            "members": [],
            "assembly": {
                "left": _make_leaf(4),   # 8m span -> D0..D4
                "right": _make_leaf(5),  # 10m span -> D0..D5
                "stages": [
                    {"angles_deg": [60, 60], "order": ["left", "right"], "action": "ship"},
                    {"angles_deg": [0, 0], "order": ["right", "left"], "action": "cross"},
                ],
            },
        }
        trace = []
        res_asm = analyze_bridge(problem, asm_design, trace=trace)
        self.assertTrue(res_asm.valid, f"Unexpected issues: {res_asm.issues}")
        self.assertGreater(res_asm.cost, 0.0)
        # Anim handles assembly designs cleanly
        frames = build_frames(problem, asm_design, trace, res_asm, width=60, height=16, action="asm")
        self.assertGreater(len(frames), 0)

    def test_anim_handles_tiny_canvas_and_reversed_deck_members(self):
        problem = _load_problem("resilience")
        # Reverse a fixed deck member endpoint order
        problem["fixedMembers"][0] = {"id": "c0", "a": "D1", "b": "D0", "profile": "C"}
        trace = []
        result = analyze_bridge(problem, _PRATT_DESIGN, trace=trace)
        # Render on very small canvas without IndexError
        bf = base_frame(problem, width=8, height=5)
        self.assertIsNotNone(bf)
        frames = build_frames(problem, _PRATT_DESIGN, trace, result, width=8, height=5, action="test")
        self.assertGreater(len(frames), 0)


# Keep pytest function aliases
def test_analyze_bridge_returns_expected_types():
    TestBridgeEngine().test_analyze_bridge_returns_expected_types()


def test_invalid_design_reports_issues():
    TestBridgeEngine().test_invalid_design_reports_issues()


if __name__ == "__main__":
    unittest.main()
