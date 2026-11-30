"""Bridge-Lab FEM engine tests."""
import json
import pytest
from pathlib import Path

PROBLEM_PATH = Path(__file__).parent / "problems" / "resilience.json"

# A minimal Pratt-style truss that is statically determinate.
# N=8 nodes, R=3 reactions → need 2*8-3=13 members total.
# Fixed deck members = 4; added = 9.
# All added members use profile "L", lengths ≤ 5 m, on 0.5 m grid.
_DESIGN = {
    "nodes": [
        {"id": "N1", "x_m": 3, "y_m": 3},
        {"id": "N2", "x_m": 6, "y_m": 3},
        {"id": "N3", "x_m": 9, "y_m": 3},
    ],
    "members": [
        {"id": "m1", "a": "D0", "b": "N1", "profile": "L"},  # ~4.24 m
        {"id": "m2", "a": "N1", "b": "N2", "profile": "L"},  # 3 m
        {"id": "m3", "a": "N2", "b": "N3", "profile": "L"},  # 3 m
        {"id": "m4", "a": "N3", "b": "D4", "profile": "L"},  # ~4.24 m
        {"id": "m5", "a": "D1", "b": "N1", "profile": "L"},  # 3 m (vertical)
        {"id": "m6", "a": "D2", "b": "N2", "profile": "L"},  # 3 m (vertical)
        {"id": "m7", "a": "D3", "b": "N3", "profile": "L"},  # 3 m (vertical)
        {"id": "m8", "a": "N1", "b": "D2", "profile": "L"},  # ~4.24 m (diagonal)
        {"id": "m9", "a": "D2", "b": "N3", "profile": "L"},  # ~4.24 m (diagonal)
    ],
}


def test_analyze_bridge_returns_expected_types():
    """analyze_bridge should run without crashing and return valid types."""
    from cli.bridge_lab.engine import analyze_bridge

    problem = json.loads(PROBLEM_PATH.read_text())
    result = analyze_bridge(problem, _DESIGN)

    assert isinstance(result.passed, bool)
    assert isinstance(result.valid, bool)
    assert isinstance(result.cost, float)
    assert isinstance(result.issues, list)
    assert result.first_failure is None or isinstance(result.first_failure, dict)


def test_invalid_design_reports_issues():
    """An obviously invalid design should produce issues and valid=False."""
    from cli.bridge_lab.engine import analyze_bridge

    problem = json.loads(PROBLEM_PATH.read_text())
    bad_design = {
        "nodes": [{"id": "N1", "x_m": 3, "y_m": 3}],
        "members": [{"id": "m1", "a": "D0", "b": "NOEXIST", "profile": "L"}],
    }
    result = analyze_bridge(problem, bad_design)
    assert result.valid is False
    assert len(result.issues) > 0
