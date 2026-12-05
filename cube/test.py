"""Cube (Rubik's Cube) test runner.

Calls the LLM API in a tool-use loop, executes moves via the game engine,
and writes results to JSON.

CLI:
    python cube/test.py [--models MODEL ...] [--module_mode KEY:VALUE]
                        [--output DIR] [--thinking]

API:
    from cube.test import run_cube
    run_cube(models, output_dir)
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

_ROOT_DIR = Path(__file__).resolve().parent.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from common.history import append_history
from common.config import load_models, filter_models, parse_module_mode, sanitize_filename
from common.llm_client import LLMClient
from common.trajectory import TrajectoryWriter
from common.tui import TUI, cube_to_rich, msg_preview, format_cube_moves, print_summary_ascii
from cube.game import CubeGame, FACES, NORMALS, ROW_DIR, COL_DIR

logger = logging.getLogger(__name__)

_PUZZLES_PATH = Path(__file__).parent / "puzzles.json"
_CONFIG_PATH = Path(__file__).parent.parent / "config.yaml"
MAX_DURATION_SEC = 600  # 10 minutes per attempt, matching system prompt

# ---------------------------------------------------------------------------
# Limits by cube size (from JS ou(size))
# ---------------------------------------------------------------------------

_LIMITS: dict[int, dict[str, int]] = {
    2: {"maxMoves": 100, "maxToolCalls": 40, "maxMovesPerCall": 20},
    3: {"maxMoves": 200, "maxToolCalls": 60, "maxMovesPerCall": 20},
}

# ---------------------------------------------------------------------------
# Tool schema
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "name": "apply_moves",
        "description": (
            "Apply cube moves in order and return the resulting state. "
            "moves is a space-separated list of moves, e.g. \"R U R' U'\", "
            "at most 20 per call."
        ),
        "parameters": {
            "type": "object",
            "properties": {"moves": {"type": "string"}},
            "required": ["moves"],
        },
    }
]

# ---------------------------------------------------------------------------
# System prompts
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT_2 = """\
You are solving a 2×2×2 Rubik's Cube. The goal is to make each of the six faces a single color.
Solve freely from the supplied state. There is no prescribed method or intermediate objective. Only full restoration counts.
State format: the six faces U R F D L B, each with 4 cells written as 2 rows (rows separated by " / "), each row left to right, all as seen looking straight at the face from outside. The top edge of U touches B, the top edge of D touches F, and the top edge of F, R, B and L touches U. Each letter is the color of that sticker, using U R F D L B for the six colors (colors, not positions). A 2×2 has no center pieces and no fixed reference: it counts as solved as soon as each of the six faces is a single color, whichever color ends up on which face.
Neighbors of each face (up/down/left/right): U:B/F/L/R  R:U/D/F/B  F:U/D/L/R  D:F/B/L/R  L:U/D/B/F  B:U/D/R/L.
The 4 cells of each face are numbered 1–4, row by row, left to right (row 1: 1 2; row 2: 3 4).
Move notation: U R F D L B turn that face 90° clockwise as seen from outside; a trailing ' means 90° counterclockwise and a trailing 2 means 180°. Every move, 180° included, counts as 1 move. Whole-cube rotations are not allowed.
Use the apply_moves tool to make moves (space-separated, at most 20 per call); it returns the full state after the moves. You may call it as many times as you like, observing and adjusting as you go, until the cube is solved.
Limits: at most 100 moves, 40 tool calls, and 10 minutes for the entire attempt. Generated tokens (reasoning included) are recorded for statistics only, with no cumulative token limit. Invalid calls consume a call and apply no moves. No reset is available. Full restoration ends the attempt immediately, including within a batch; the remaining suffix is not executed. No final submission is required. Every attempt counts; partial structures earn no points."""

_SYSTEM_PROMPT_3 = """\
You are solving a 3×3×3 Rubik's Cube. The goal is to make each of the six faces a single color.
Solve freely from the supplied state. There is no prescribed method or intermediate objective. Only full restoration counts.
State format: the six faces U R F D L B, each with 9 cells written as 3 rows (rows separated by " / "), each row left to right, all as seen looking straight at the face from outside. The top edge of U touches B, the top edge of D touches F, and the top edge of F, R, B and L touches U. Each letter says which face's center color that sticker has (a color, not a position); center pieces never move.
Neighbors of each face (up/down/left/right): U:B/F/L/R  R:U/D/F/B  F:U/D/L/R  D:F/B/L/R  L:U/D/B/F  B:U/D/R/L.
The 9 cells of each face are numbered 1–9, row by row, left to right (row 1: 1 2 3; row 2: 4 5 6; row 3: 7 8 9); the center is 5.
Move notation: U R F D L B turn that face 90° clockwise as seen from outside; a trailing ' means 90° counterclockwise and a trailing 2 means 180°. Every move, 180° included, counts as 1 move. Whole-cube rotations and middle-layer turns are not allowed.
Use the apply_moves tool to make moves (space-separated, at most 20 per call); it returns the full state after the moves. You may call it as many times as you like, observing and adjusting as you go, until the cube is solved.
Limits: at most 200 moves, 60 tool calls, and 10 minutes for the entire attempt. Generated tokens (reasoning included) are recorded for statistics only, with no cumulative token limit. Invalid calls consume a call and apply no moves. No reset is available. Full restoration ends the attempt immediately, including within a batch; the remaining suffix is not executed. No final submission is required. Every attempt counts; partial structures earn no points."""


def _make_system_prompt(size: int) -> str:
    return _SYSTEM_PROMPT_2 if size == 2 else _SYSTEM_PROMPT_3


# ---------------------------------------------------------------------------
# State injection
# ---------------------------------------------------------------------------


def _load_state(game: CubeGame, state_str: str) -> None:
    """Inject a compact color string into a fresh CubeGame.

    state_str encodes colors face-by-face in FACES order (U R F D L B),
    n*n chars per face, row-major (same ordering as render() output).
    Operates directly on game._stickers; must be called on a freshly
    created (solved) game so that sticker normals == face normals.
    """
    def dot(v: tuple, w: tuple) -> float:
        return v[0] * w[0] + v[1] * w[1] + v[2] * w[2]

    idx = 0
    for face in FACES:
        normal = NORMALS[face]
        row_v = ROW_DIR[face]
        col_v = COL_DIR[face]
        face_stickers = [s for s in game._stickers if s["normal"] == normal]
        face_stickers.sort(
            key=lambda s: (-dot(s["position"], row_v), dot(s["position"], col_v))
        )
        for s in face_stickers:
            s["color"] = state_str[idx]
            idx += 1


# ---------------------------------------------------------------------------
# Level ID mapping
# ---------------------------------------------------------------------------

# Maps level ID -> (tier_key, index_within_tier)
# 2x01..04 = 2/easy[0..3], 2x05..08 = 2/medium[0..3]
# 3x01..04 = 3/easy[0..3], 3x05..08 = 3/medium[0..3]  (not in DEFAULT_LEVELS)
_LEVEL_MAP: dict[str, tuple[str, int]] = {
    "2x01": ("2/easy", 0),
    "2x02": ("2/easy", 1),
    "2x03": ("2/easy", 2),
    "2x04": ("2/easy", 3),
    "2x05": ("2/medium", 0),
    "2x06": ("2/medium", 1),
    "2x07": ("2/medium", 2),
    "2x08": ("2/medium", 3),
    # 3×3 levels — not in DEFAULT_LEVELS; pass explicitly to avoid high cost
    "3x01": ("3/easy", 0),
    "3x02": ("3/easy", 1),
    "3x03": ("3/easy", 2),
    "3x04": ("3/easy", 3),
    "3x05": ("3/medium", 0),
    "3x06": ("3/medium", 1),
    "3x07": ("3/medium", 2),
    "3x08": ("3/medium", 3),
}

DEFAULT_LEVELS = ["2x01", "2x02", "2x03", "2x04", "2x05", "2x06", "2x07", "2x08"]
_DEFAULT_3X_LEVELS = ["3x01", "3x02", "3x03", "3x04", "3x05", "3x06", "3x07", "3x08"]


def _load_puzzles() -> dict:
    return json.loads(_PUZZLES_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Single puzzle run
# ---------------------------------------------------------------------------


def _run_puzzle(
    client: LLMClient,
    level_id: str,
    tier_key: str,
    state_str: str,
    size: int,
    tui: "TUI | None" = None,
    traj: "TrajectoryWriter | None" = None,
    tui_ctx: dict | None = None,
    level_data: dict | None = None,
    flush_fn=None,
) -> dict:
    """Run one puzzle; return a level result dict."""
    lim = _LIMITS[size]
    max_moves = lim["maxMoves"]
    max_calls = lim["maxToolCalls"]
    max_per_call = lim["maxMovesPerCall"]

    game = CubeGame(size=size)
    _load_state(game, state_str)

    moves_used = 0
    tool_calls_used = 0
    terminal: str | None = None
    start_time = time.time()

    tier_short = tier_key.split("/")[1]  # "easy", "medium", "hard"

    def budget_line() -> str:
        solved = "yes" if game.is_solved() else "no"
        return f"Solved: {solved}. Moves used: {moves_used}/{max_moves}. Tool calls left: {max_calls - tool_calls_used}."

    messages: list[dict] = [
        {"role": "system", "content": _make_system_prompt(size)},
        {
            "role": "user",
            "content": f"Current state of the cube:\n{game.render()}\nPlease begin.",
        },
    ]

    consecutive_empty = 0
    MAX_EMPTY = 3

    if tui:
        tui.update_game(cube_to_rich(game.render()))
        tui.update_output(
            f"Level: {level_id}  开始",
            "",
            budget_line(),
        )

    while terminal is None:
        if time.time() - start_time >= MAX_DURATION_SEC:
            terminal = "timeout"
            break
        if tool_calls_used >= max_calls:
            terminal = "out_of_calls"
            break
        if moves_used >= max_moves:
            terminal = "out_of_moves"
            break

        if tui:
            _q = msg_preview(messages[-1]["content"], maxlen=400)
            _resp_buf = [""]

            def _on_tok(tok: str) -> None:
                _resp_buf[0] += tok
                tui.stream_response(_resp_buf[0].replace("\n", " "))

            tui.begin_query(_q, budget_line())
        else:
            _on_tok = None
        _on_counts = (lambda i, o: tui.stream_token_counts(i, o)) if tui else None

        try:
            turn_start = time.time()
            resp = client.chat(messages, TOOLS, on_token=_on_tok, on_token_counts=_on_counts)
        except Exception as exc:
            logger.warning("LLM call failed for %s: %s", level_id, exc)
            terminal = "error"
            break

        if traj:
            traj.log_turn(messages, TOOLS, resp)
        if tui:
            tui.update_tokens(resp.input_tokens, resp.output_tokens)
        if time.time() - start_time >= MAX_DURATION_SEC:
            terminal = "timeout"
            break

        if not resp.tool_calls:
            consecutive_empty += 1
            if consecutive_empty >= MAX_EMPTY:
                terminal = "out_of_calls"
                break
            messages.append({"role": "assistant", "content": resp.text or "(no tool call)"})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "The cube is not solved. Continue using apply_moves "
                        f"within the remaining budget.\n{budget_line()}"
                    ),
                }
            )
            continue

        consecutive_empty = 0

        messages.append(
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": tc.id,
                        "name": tc.name,
                        "input": tc.input,
                    }
                    for tc in resp.tool_calls
                ],
            }
        )

        tool_results: list[dict] = []

        for tc in resp.tool_calls:
            if terminal is not None:
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tc.id,
                        "content": "Attempt has ended.",
                    }
                )
                continue

            tool_calls_used += 1

            if tc.name == "apply_moves":
                moves_str = (
                    tc.input.get("moves", "") if isinstance(tc.input, dict) else ""
                )
                tokens = moves_str.split() if moves_str.strip() else []

                if len(tokens) > max_per_call:
                    feedback = (
                        f"Error: too many moves ({len(tokens)}), "
                        f"at most {max_per_call} per call.\n{budget_line()}"
                    )
                else:
                    remaining_moves = max(0, max_moves - moves_used)
                    result = game.apply_moves(moves_str, max_moves=remaining_moves)
                    moves_used += result.moves_executed
                    if tui:
                        tui.update_game(cube_to_rich(game.render()))
                        tui.push_action(f"#{tool_calls_used}: {format_cube_moves(moves_str)}")

                    if result.error:
                        feedback = f"Error: {result.error}\n{budget_line()}"
                    elif game.is_solved():
                        terminal = "solved"
                        feedback = f"{game.render()}\nSolved!\n{budget_line()}"
                    else:
                        suffix = ""
                        if result.moves_executed < len(tokens):
                            suffix = f" (move limit reached; only the first {result.moves_executed} were applied)"
                        feedback = f"Applied {result.moves_executed} move{'s' if result.moves_executed != 1 else ''}{suffix}.\n{game.render()}\n{budget_line()}"

                    if terminal is None and moves_used >= max_moves:
                        terminal = "out_of_moves"
            else:
                feedback = (
                    f"Unknown tool: {tc.name}. Please use apply_moves.\n{budget_line()}"
                )

            tool_results.append(
                {"type": "tool_result", "tool_use_id": tc.id, "content": feedback}
            )

            if tool_calls_used >= max_calls and terminal is None:
                terminal = "out_of_calls"

        messages.append({"role": "user", "content": tool_results})

        if level_data is not None:
            _ld_action = ", ".join(
                f"apply_moves({tc.input.get('moves', '')})"
                for tc in resp.tool_calls
            ) if resp.tool_calls else f"[{resp.stop_reason}]"
            _ld_result = ""
            if tool_results:
                _c = tool_results[0].get("content", "")
                if isinstance(_c, str):
                    _ld_result = _c.split("\n")[0][:100]
            level_data["turns"].append({
                "n": len(level_data["turns"]) + 1,
                "action": _ld_action,
                "result_preview": _ld_result,
                "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens,
                "duration_ms": int((time.time() - turn_start) * 1000),
            })
            level_data["input_tokens"] += resp.input_tokens
            level_data["output_tokens"] += resp.output_tokens
            if flush_fn:
                flush_fn()

        if tui:
            if resp.tool_calls:
                _tc = ", ".join(
                    f"apply_moves({tc.input.get('moves', '')})"
                    for tc in resp.tool_calls
                )
                _action = (resp.text.strip() + "  " + _tc) if resp.text.strip() else _tc
            else:
                _action = resp.text.strip() or f"[{resp.stop_reason}]"
            _result = msg_preview(messages[-1]["content"])
            tui.update_output(_action, _result, budget_line())
            if tui_ctx:
                tui.update_progress(
                    tui_ctx["module"], tui_ctx["model"],
                    level_id, tui_ctx["level_idx"], tui_ctx["total"],
                    turn=tool_calls_used,
                )

    duration_ms = int((time.time() - start_time) * 1000)

    return {
        "level_id": level_id,
        "size": size,
        "tier": tier_short,
        "passed": terminal == "solved",
        "moves": moves_used,
        "tool_calls": tool_calls_used,
        "duration_ms": duration_ms,
        "terminal": terminal,
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def run_cube(
    models: list[str],
    output_dir: str,
    module_mode: "dict[str, str] | None" = None,
    thinking_override: str | None = None,
    tui: "TUI | None" = None,
    log_dir: str | None = None,
    _summaries_out: list | None = None,
) -> None:
    """Run cube tests and write JSON results.

    Args:
        models: model names to test; empty = all models in config.
        output_dir: directory to write result JSON files.
        module_mode: parsed --module_mode dict, e.g. {"mode": "3", "level": "2x01,3x03"}.
            mode: 2 or 3 — cube size (default: inferred per level).
            level: comma-separated IDs or "all" (default).
            "all" with mode:2 → 2x01..2x08; mode:3 → 3x01..3x08; no mode → 2x defaults.
        thinking_override: if "max", override all models' thinking setting.
        tui: TUI instance for live display; None = use print().
        log_dir: base directory for JSONL trajectory logs; None = no logging.
    """
    mm = module_mode or {}
    size_override = int(mm["mode"]) if "mode" in mm else None
    raw_level = mm.get("level", "")
    if raw_level in ("", "all"):
        if size_override == 3:
            levels = list(_DEFAULT_3X_LEVELS)
        else:
            levels = list(DEFAULT_LEVELS)  # 2x01..2x08
    else:
        levels = [l.strip() for l in raw_level.split(",") if l.strip()]
        if size_override:
            levels = [l for l in levels if l.startswith(f"{size_override}x")]

    all_models = filter_models(load_models(str(_CONFIG_PATH)), models)
    if thinking_override:
        for m in all_models:
            m.thinking = thinking_override

    puzzles_data = _load_puzzles()

    # Resolve levels to (level_id, tier_key, state_str, size)
    puzzle_list: list[tuple[str, str, str, int]] = []
    for level_id in levels:
        if level_id not in _LEVEL_MAP:
            logger.warning("Unknown level ID %r — skipped", level_id)
            continue
        tier_key, idx = _LEVEL_MAP[level_id]
        entry = puzzles_data[tier_key][idx]
        size = size_override if size_override else int(tier_key.split("/")[0])
        puzzle_list.append((level_id, tier_key, entry["state"], size))

    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    for model_cfg in all_models:
        client = LLMClient(model_cfg)
        level_results: list[dict] = []
        passed_count = 0

        if tui is None:
            print(f"\n[cube] model={model_cfg.llm_model}  levels={len(puzzle_list)}")

        run_ts = datetime.now()
        safe_model = sanitize_filename(model_cfg.llm_model)
        log_subdir = (
            Path(log_dir) / f"{run_ts.strftime('%Y%m%d_%H%M%S')}_cube_{safe_model}"
            if log_dir else None
        )
        tui_ctx = {"module": "cube", "model": model_cfg.llm_model, "total": len(puzzle_list)}

        summary_data: dict = {
            "module": "cube",
            "model": model_cfg.llm_model,
            "started_at": run_ts.strftime("%Y-%m-%dT%H:%M:%S"),
            "status": "running",
            "levels": [],
            "totals": {"passed": 0, "total": len(puzzle_list), "input_tokens": 0, "output_tokens": 0},
        }
        summary_path = Path(log_subdir) / "summary.json" if log_subdir else None
        if _summaries_out is not None:
            _summaries_out.append(summary_data)

        def _write_summary() -> None:
            if summary_path:
                summary_path.parent.mkdir(parents=True, exist_ok=True)
                summary_path.write_text(json.dumps(summary_data, ensure_ascii=False, indent=2), encoding="utf-8")

        for idx, (level_id, tier_key, state_str, size) in enumerate(puzzle_list, 1):
            if tui is None:
                print(f"  {level_id} ... ", end="", flush=True)
            if tui:
                tui.update_progress("cube", model_cfg.llm_model, level_id, idx, len(puzzle_list), wins=passed_count)
            level_data: dict = {
                "level_id": level_id,
                "tier": tier_key,
                "size": size,
                "started_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                "status": "running",
                "passed": None,
                "duration_ms": None,
                "input_tokens": 0,
                "output_tokens": 0,
                "turns": [],
            }
            summary_data["levels"].append(level_data)
            traj = (
                TrajectoryWriter(log_subdir / f"{level_id}.jsonl")
                if log_subdir else None
            )
            try:
                result = _run_puzzle(
                    client, level_id, tier_key, state_str, size,
                    tui=tui, traj=traj, tui_ctx={**tui_ctx, "level_idx": idx},
                    level_data=level_data, flush_fn=_write_summary,
                )
            finally:
                if traj:
                    traj.close()
            level_results.append(result)
            level_data.update({
                "status": "passed" if result["passed"] else "failed",
                "passed": result["passed"],
                "duration_ms": result["duration_ms"],
                "terminal": result["terminal"],
            })
            if result["passed"]:
                passed_count += 1
            summary_data["totals"]["passed"] = passed_count
            summary_data["totals"]["input_tokens"] += level_data["input_tokens"]
            summary_data["totals"]["output_tokens"] += level_data["output_tokens"]
            _write_summary()
            if tui is None:
                print(
                    f"{result['terminal']}  moves={result['moves']}  "
                    f"calls={result['tool_calls']}"
                )

        summary_data["status"] = "complete"
        if mm.get("level", "") in ("", "all"):
            append_history(summary_data, log_dir, module_mode)
        _write_summary()

        ts = datetime.now()
        output = {
            "module": "cube",
            "model": model_cfg.llm_model,
            "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%S"),
            "levels": level_results,
            "summary": {"passed": passed_count, "total": len(puzzle_list)},
        }

        filename = f"{ts.strftime('%Y%m%d_%H%M%S')}_{safe_model}.json"
        filepath = out_path / filename
        filepath.write_text(
            json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if tui is None:
            print(f"  -> {filepath}  passed={passed_count}/{len(puzzle_list)}")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="Cube LLM test runner")
    parser.add_argument(
        "--models", nargs="*", default=[], metavar="MODEL",
        help="model names from config (default: all)",
    )
    parser.add_argument(
        "--module_mode", default="", metavar="KEY:VALUE[:KEY:VALUE...]",
        help=(
            "Module-specific params as colon-separated key:value pairs. "
            "Keys for cube: mode (2|3), level (all or comma-separated IDs). "
            "Example: mode:3:level:3x01,3x03"
        ),
    )
    parser.add_argument(
        "--output", default=str(_ROOT_DIR / "results" / "cube"),
        help="output directory (default: results/cube/)",
    )
    parser.add_argument(
        "--thinking", action="store_true",
        help="override all models' thinking to max",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    run_cube(
        models=args.models or [],
        output_dir=args.output,
        module_mode=parse_module_mode(args.module_mode),
        thinking_override="max" if args.thinking else None,
    )


if __name__ == "__main__":
    main()
