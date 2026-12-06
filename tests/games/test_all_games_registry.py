"""Cross-stack registry, manifest, and scoring parity checks across all 19 games."""
from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

from puregamebench.core.paths import resolve_paths
from puregamebench.core.protocol import (
    GAME_PROMPT_CODES,
    OPT_IN_ONLY_GAMES,
    ORIGINAL_V1_0_GAMES,
    StepBudget,
    TIER_MAX_SCORES,
    TIER_WEIGHTS,
    game_prompt_code,
)
from puregamebench.core.registry import GameRegistry
from puregamebench.suites.loader import load_suite

EXPECTED_19_GAMES: frozenset[str] = frozenset(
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
        "kakuro",
        "yinyang",
        "marble_run",
    }
)

ORIGINAL_V1_0_FILE_HASHES: dict[str, str] = {
    "blackbox": "a80f630faa233dd51f53911fe533e5708c11474d6d49829be8d3f4a4249b5570",
    "bridge_lab": "3072c16543576a4e8b7fc1d958854211d95c03c12b961d99aa8f3c4c24eaae9c",
    "bridges": "a92e5b531883d9b387db191ef65fcf5f4ff634592f785590c478545672d2996c",
    "cube": "5dffda08f2a8abdc152f964ba0269a4214df573e07c17d2726958bc13792ee71",
    "dominosa": "074ce978a3ebc789d3fd319f224aee83be98c6508d71d06d53d066e40670143c",
    "flip": "a3f49acffd2c00ca0fd7d56545de0c0849ba55ad3c80ba0b7b75dc13aa80e809",
    "freecell": "fa09f8b7f3f04de2015935443c48afaeeaa58214b8c7aa1304bc8a20b6a198fe",
    "guess": "81ea13c54d9a6750b0faa8c6bfb60882694e0bce679c2cd14bfc0a80343db5cf",
    "klotski": "a7926cec6769fbc10679d28d779ac49b43faacc734b71956c7c52fbbc738bf44",
    "loopy": "56f115315416832c3133944ad33473d4e941ab9648c07143e3729fb0e4890da0",
    "minesweeper": "2f924297a253e3fb7c6e1956566576d0c5324986229e5d2f70f9a515f3ab2ba7",
    "pattern": "edccac956d197551401e62b7eaaa857ac2041222ec896414079a4c4d1cafd1b7",
    "pegs": "3599890dc147132343e792fad2a34b84363f48146bba8192b1d2e10134b97eff",
    "sokoban": "607377bcbbd8358f6651fedd0305fd846b6570fa12a0a8da1633fb2c25955166",
    "sudoku": "444545d7b66f541dce2e2ce82a9b3b9974a75b55a083086f4e0f073523902574",
    "tangram": "0b0007a0feed62a29a0ec693096d2a3d6b3d280e126e4a6e7953515b7a7f4461",
}

_REPO_ROOT = Path(__file__).resolve().parents[2]
_REGISTRY_TS_IMPORT_RE = re.compile(r'import\s+["\']\./([a-z0-9_]+)\.ts["\'];')
_REGISTER_SCENE_CALL_RE = re.compile(r'registerScene\(\s*["\']([a-z0-9_]+)["\']\s*,')


def test_python_registry_discovers_all_19_games_with_rules_v1() -> None:
    reg = GameRegistry().discover_builtins()
    plugins = reg.list_all()
    discovered_ids = {p.meta.id for p in plugins}

    assert discovered_ids == EXPECTED_19_GAMES
    assert len(plugins) == 19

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


def test_frontend_registry_matches_python_registry_19_games() -> None:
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

    assert registered_scene_ids == EXPECTED_19_GAMES


def test_official_v1_1_manifest_immutability_and_scoring() -> None:
    import hashlib

    paths = resolve_paths()
    assert isinstance(paths.official_dir, Path)
    manifest_path = paths.official_dir / "manifest.json"
    assert manifest_path.is_file()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["suite_type"] == "official"
    assert manifest["suite_version"] == "v1.1"
    assert manifest["suite_id"] == "v1.1"

    manifest_games = manifest["games"]
    assert set(manifest_games.keys()) == EXPECTED_19_GAMES
    assert set(ORIGINAL_V1_0_FILE_HASHES.keys()) == ORIGINAL_V1_0_GAMES

    # Immutability lock: all 16 original v1.0 official JSON files stay byte-for-byte identical.
    for gid, expected_hash in ORIGINAL_V1_0_FILE_HASHES.items():
        assert manifest_games[gid]["file_hash"] == expected_hash, (
            f"[{gid}] manifest file_hash drifted from official v1.0"
        )
        raw = (paths.official_dir / f"{gid}.json").read_bytes()
        assert hashlib.sha256(raw).hexdigest() == expected_hash, (
            f"[{gid}] on-disk SHA-256 drifted from official v1.0"
        )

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

    assert total_puzzles == 513
    assert tier_totals == {"easy": 171, "medium": 171, "hard": 171}
    assert max_weighted_score == 19 * 54 == 1026

    loaded = load_suite("official", paths, verify_hash=True)
    assert loaded.suite_version == "v1.1"
    assert set(loaded.puzzles_by_game.keys()) == EXPECTED_19_GAMES
    assert sum(len(ps) for ps in loaded.puzzles_by_game.values()) == 513

    actual_weighted_score = sum(
        TIER_WEIGHTS[p.tier]
        for puzzles in loaded.puzzles_by_game.values()
        for p in puzzles
    )
    assert actual_weighted_score == 1026

    actual_v2_max_score = round(
        sum(
            TIER_MAX_SCORES[p.tier]
            for puzzles in loaded.puzzles_by_game.values()
            for p in puzzles
        ),
        4,
    )
    assert actual_v2_max_score == 19 * 67.5 == 1282.5
    assert (actual_v2_max_score - actual_weighted_score) / actual_v2_max_score == 0.2

    assert OPT_IN_ONLY_GAMES == frozenset(
        {"bridges", "dominosa", "flip", "kakuro", "marble_run", "sudoku", "yinyang"}
    )
    assert OPT_IN_ONLY_GAMES < EXPECTED_19_GAMES
    default_core_games = EXPECTED_19_GAMES - OPT_IN_ONLY_GAMES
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


_FORBIDDEN_PROMPT_NAME_RE = re.compile(
    r"(?:"
    r"bridge[\s_-]*lab|poly[\s_-]*bridge|puregamebench|"
    r"rubik|singmaster|\bcube\b|"
    r"sokoban|"
    r"free[\s_-]*cell|"
    r"klotski|hua[\s_-]*rong|cao[\s_-]*cao|"
    r"minesweeper|"
    r"sudoku|"
    r"tangram|"
    r"black[\s_-]*box|"
    r"hashiwokakero|\bhashi\b|"
    r"dominosa|"
    r"mastermind|"
    r"slitherlink|\bloopy\b|"
    r"lights[\s_-]*out|"
    r"nonogram|picross|"
    r"peg[\s_-]*solitaire|simon[\s_-]*tatham|"
    r"cross_5x5|diamond_7x7|english_7x7|european_7x7|full_5x5|"
    r"kakuro|cross[\s_-]*sums?|加算クロス|数和|"
    r"yin[\s_-]*yang|yinyang|shiromaru|kuromaru|阴阳|"
    r"\bmarble\b|cuboro|gravity[\s_-]*maze|thinkfun|弹珠|"
    r"华容道|推箱子|魔方|扫雷|数独|七巧板|空当接龙|曹操|数回|数织|数桥|点灯|孔明棋|珠玑妙算"
    r")",
    re.IGNORECASE,
)

_FORBIDDEN_HEADER_TITLE_RE = re.compile(
    r"^(?:Bridges|Flip|Pattern|Pegs|Guess)(?=\s+(?:\d+×\d+|\d+x\d+|\(|—|-))"
    r"|\b(?:playing|solving)\s+(?:a\s+)?(?:deterministic\s+)?(?:\d+[×x]\d+\s+)?(?:Bridges|Flip|Pattern|Pegs|Guess)\b"
    r"|\bInitial\s+(?:\d+[×x]\d+\s+)?(?:Bridges|Flip|Pattern|Pegs|Guess)\b",
    re.MULTILINE,
)


def _assert_no_game_name_leak(text: str, *, gid: str, puzzle_id: str, surface: str) -> None:
    assert puzzle_id.lower() not in text.lower(), (
        f"[{gid}:{puzzle_id}] {surface} leaked puzzle.id"
    )
    m = _FORBIDDEN_PROMPT_NAME_RE.search(text)
    assert m is None, (
        f"[{gid}:{puzzle_id}] {surface} leaked forbidden game term {m.group(0)!r}"
    )
    mh = _FORBIDDEN_HEADER_TITLE_RE.search(text)
    assert mh is None, (
        f"[{gid}:{puzzle_id}] {surface} leaked game title header {mh.group(0)!r}"
    )


def test_all_19_games_anonymize_prompts_with_fixed_game_codes() -> None:
    reg = GameRegistry().discover_builtins()
    plugins = reg.list_all()
    assert set(GAME_PROMPT_CODES.keys()) == EXPECTED_19_GAMES
    assert set(GAME_PROMPT_CODES.values()) == {f"game{i}" for i in range(1, 20)}
    assert GAME_PROMPT_CODES["kakuro"] == "game17"
    assert GAME_PROMPT_CODES["yinyang"] == "game18"
    assert GAME_PROMPT_CODES["marble_run"] == "game19"
    for gid, code in GAME_PROMPT_CODES.items():
        assert game_prompt_code(gid) == code
    with pytest.raises(KeyError):
        game_prompt_code("unknown_game")

    loaded = load_suite("official", resolve_paths(), verify_hash=False)
    for plugin in plugins:
        gid = plugin.meta.id
        code = game_prompt_code(gid)
        code_re = re.compile(rf"\b{re.escape(code)}\b")
        other_codes_re = re.compile(
            r"\b(?:"
            + "|".join(re.escape(c) for k, c in GAME_PROMPT_CODES.items() if k != gid)
            + r")\b"
        )
        puzzles = loaded.puzzles_by_game[gid]

        for p in puzzles:
            inst = plugin.create_instance(p)
            sp = inst.system_prompt()
            im = inst.initial_message()
            asc = inst.render_ascii()
            tools_json = json.dumps(inst.tools(), ensure_ascii=False)

            assert code_re.search(sp), f"[{gid}:{p.id}] system_prompt missing {code!r}"
            assert code_re.search(im), f"[{gid}:{p.id}] initial_message missing {code!r}"
            assert not other_codes_re.search(sp), f"[{gid}:{p.id}] system_prompt mentions wrong game code"
            assert not other_codes_re.search(im), f"[{gid}:{p.id}] initial_message mentions wrong game code"

            for surface, blob in (
                ("system_prompt", sp),
                ("initial_message", im),
                ("render_ascii", asc),
                ("tools", tools_json),
            ):
                _assert_no_game_name_leak(blob, gid=gid, puzzle_id=p.id, surface=surface)

            if gid == "bridge_lab":
                assert '"version"' not in im, f"[{gid}:{p.id}] nested 'version' field leaked"
                assert '"generatorVersion"' not in im, f"[{gid}:{p.id}] nested 'generatorVersion' leaked"

        # Also check runtime feedback on easy-01 (invalid call + witness replay to SOLVED)
        sample = puzzles[0]
        limits = plugin.meta.default_limits[sample.tier]
        budget = StepBudget(
            remaining_steps=limits.max_steps,
            remaining_calls=limits.max_tool_calls,
            max_batch_size=limits.max_batch_size,
        )
        inst_err = plugin.create_instance(sample)
        err_out = inst_err.apply_tool_call("__invalid_tool__", {}, budget)
        _assert_no_game_name_leak(
            err_out.feedback, gid=gid, puzzle_id=sample.id, surface="invalid_feedback"
        )

        # Replay witness steps and verify every feedback payload stays anonymized
        inst_ok = plugin.create_instance(sample)
        witness_calls = sample.witness["tool_calls"]
        assert witness_calls, f"[{gid}:{sample.id}] missing witness tool_calls"
        for raw_call in witness_calls:
            tool_name = raw_call["name"]
            args = (
                raw_call.get("arguments")
                if "arguments" in raw_call
                else raw_call.get("input")
            ) or {}
            out = inst_ok.apply_tool_call(tool_name, args, budget)
            _assert_no_game_name_leak(
                out.feedback, gid=gid, puzzle_id=sample.id, surface=f"feedback:{tool_name}"
            )
            if out.terminal is not None:
                break
        assert out.terminal is not None and out.terminal.value == "solved", (
            f"[{gid}:{sample.id}] witness replay did not solve (got {out.terminal!r})"
        )
