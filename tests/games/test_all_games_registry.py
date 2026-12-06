"""Cross-stack registry, manifest, and scoring parity checks across all 16 games."""
from __future__ import annotations

import json
from pathlib import Path
import re

from puregamebench.core.paths import resolve_paths
from puregamebench.core.protocol import OPT_IN_ONLY_GAMES, TIER_MAX_SCORES, TIER_WEIGHTS
from puregamebench.core.registry import GameRegistry
from puregamebench.suites.loader import load_suite

EXPECTED_16_GAMES: frozenset[str] = frozenset(
    {
        "sokoban",
        "cube",
        "bridge_lab",
        "sudoku",
        "minesweeper",
        "freecell",
        "klotski",
        "tangram",
        "blackbox",
        "bridges",
        "loopy",
        "dominosa",
        "guess",
        "pattern",
        "flip",
        "pegs",
    }
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_REGISTRY_TS_IMPORT_RE = re.compile(r'import\s+["\']\./([a-z0-9_]+)\.ts["\'];')
_REGISTER_SCENE_CALL_RE = re.compile(r'registerScene\(\s*["\']([a-z0-9_]+)["\']\s*,')


def test_python_registry_discovers_all_16_games_with_rules_v1() -> None:
    reg = GameRegistry().discover_builtins()
    plugins = reg.list_all()
    discovered_ids = {p.meta.id for p in plugins}

    assert discovered_ids == EXPECTED_16_GAMES
    assert len(plugins) == 16

    for plugin in plugins:
        assert plugin.meta.rules_version == "1.0", (
            f"[{plugin.meta.id}] expected rules_version='1.0', got {plugin.meta.rules_version!r}"
        )
        for tier in ("easy", "medium", "hard"):
            assert tier in plugin.meta.default_limits
            assert plugin.meta.default_limits[tier].max_duration_sec == 600, (
                f"[{plugin.meta.id}:{tier}] expected 600s timeout, "
                f"got {plugin.meta.default_limits[tier].max_duration_sec}"
            )


def test_frontend_registry_matches_python_registry_16_games() -> None:
    py_ids = {p.meta.id for p in GameRegistry().discover_builtins().list_all()}
    scenes_dir = _REPO_ROOT / "web" / "src" / "scenes"
    registry_ts = scenes_dir / "registry.ts"
    assert registry_ts.is_file()

    ts_imports = _REGISTRY_TS_IMPORT_RE.findall(registry_ts.read_text(encoding="utf-8"))
    assert len(ts_imports) == len(set(ts_imports)), "Duplicate scene imports in web/src/scenes/registry.ts"
    frontend_imported_ids = set(ts_imports)
    assert frontend_imported_ids == py_ids, (
        f"Frontend registry mismatch: missing={sorted(py_ids - frontend_imported_ids)}, "
        f"extra={sorted(frontend_imported_ids - py_ids)}"
    )

    registered_scene_ids: set[str] = set()
    for scene_id in sorted(frontend_imported_ids):
        scene_file = scenes_dir / f"{scene_id}.ts"
        assert scene_file.is_file(), f"Missing Three.js scene module: {scene_file}"
        src = scene_file.read_text(encoding="utf-8")
        matches = _REGISTER_SCENE_CALL_RE.findall(src)
        assert scene_id in matches, (
            f"{scene_file} does not call registerScene({scene_id!r}, ...); found {matches!r}"
        )
        registered_scene_ids.update(matches)

    assert registered_scene_ids == EXPECTED_16_GAMES


def test_official_v1_manifest_and_max_weighted_score_864() -> None:
    paths = resolve_paths()
    assert isinstance(paths.official_dir, Path)
    manifest_path = paths.official_dir / "manifest.json"
    assert manifest_path.is_file()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["suite_type"] == "official"
    assert manifest["suite_version"] == "v1.0"
    assert manifest["suite_id"] == "v1.0"

    manifest_games = manifest["games"]
    assert set(manifest_games.keys()) == EXPECTED_16_GAMES

    total_puzzles = 0
    tier_totals = {"easy": 0, "medium": 0, "hard": 0}
    max_weighted_score = 0

    for gid, entry in manifest_games.items():
        assert entry["rules_version"] == "1.0", f"[{gid}] manifest rules_version != '1.0'"
        assert entry["puzzle_count"] == 27, f"[{gid}] expected 27 puzzles"
        counts = entry["counts_by_tier"]
        assert counts == {"easy": 9, "medium": 9, "hard": 9}
        total_puzzles += int(entry["puzzle_count"])
        for tier, count in counts.items():
            tier_totals[tier] += int(count)
            max_weighted_score += int(count) * TIER_WEIGHTS[tier]

    assert total_puzzles == 432
    assert tier_totals == {"easy": 144, "medium": 144, "hard": 144}
    assert max_weighted_score == 16 * 54 == 864

    loaded = load_suite("official", paths, verify_hash=True)
    assert loaded.suite_version == "v1.0"
    assert set(loaded.puzzles_by_game.keys()) == EXPECTED_16_GAMES
    assert sum(len(ps) for ps in loaded.puzzles_by_game.values()) == 432

    actual_weighted_score = sum(
        TIER_WEIGHTS[p.tier]
        for puzzles in loaded.puzzles_by_game.values()
        for p in puzzles
    )
    assert actual_weighted_score == 864

    actual_v2_max_score = round(
        sum(
            TIER_MAX_SCORES[p.tier]
            for puzzles in loaded.puzzles_by_game.values()
            for p in puzzles
        ),
        4,
    )
    assert actual_v2_max_score == 16 * 67.5 == 1080.0
    assert (actual_v2_max_score - actual_weighted_score) / actual_v2_max_score == 0.2

    assert OPT_IN_ONLY_GAMES == frozenset({"bridges", "dominosa", "flip", "sudoku"})
    assert OPT_IN_ONLY_GAMES < EXPECTED_16_GAMES
    default_core_games = EXPECTED_16_GAMES - OPT_IN_ONLY_GAMES
    assert len(default_core_games) == 12
    default_puzzles = [
        p
        for gid, puzzles in loaded.puzzles_by_game.items()
        if gid in default_core_games
        for p in puzzles
    ]
    assert len(default_puzzles) == 12 * 27 == 324
    default_v2_base = sum(TIER_WEIGHTS[p.tier] for p in default_puzzles)
    default_v2_max = round(sum(TIER_MAX_SCORES[p.tier] for p in default_puzzles), 4)
    assert default_v2_base == 12 * 54 == 648
    assert default_v2_max == 12 * 67.5 == 810.0
    assert (default_v2_max - default_v2_base) / default_v2_max == 0.2
