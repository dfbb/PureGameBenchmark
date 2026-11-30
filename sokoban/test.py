"""Sokoban test runner.

Calls the LLM API in a tool-use loop, executes moves via the game engine,
and writes results to JSON.

CLI:
    python sokoban/test.py [--models MODEL ...] [--module_mode KEY:VALUE]
                           [--output DIR] [--thinking]

API:
    from sokoban.test import run_sokoban
    run_sokoban(models, output_dir)
"""

from __future__ import annotations

import argparse
import copy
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
from common.tui import TUI, sokoban_to_rich, msg_preview, format_sokoban_moves, print_summary_ascii
from sokoban.game import SokobanGame

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """\
你在玩推箱子。目标：把所有箱子推到目标格上。
符号：# 墙，_ 地板，. 目标，$ 箱子，@ 玩家，* 已在目标上的箱子，+ 站在目标上的玩家。左上角为 (0,0)，坐标写作 (行,列)。
工具：
- move：一次提交 1–20 步，用 U D L R 表示上、下、左、右，例如 "RRUL"。按顺序逐步执行。玩家走进箱子会把它推动一格；不能拉箱子，也不能一次推两个箱子。撞上墙或推不动时原地不动，仍算 1 步，并停止本批余下的动作。
- restart：放弃本次机会，棋盘回到开局布局。
规则：
- 每题最多 3 次机会，每次机会最多 160 步。工具调用次数有上限，以返回的剩余次数为准。
- 如果某一步把局面推成死局（之后无论怎么走都不可能完成），本次机会立即结束。系统会告诉你是哪一步推死的，并把棋盘重置为开局布局。
- 本次步数用完，本次机会也会结束。
- 全部箱子到位立即通关。越早的机会通关越好；同一次机会里步数越少越好。
- 你只有 move 和 restart 两个工具，没有代码执行、文件或联网工具。不需要输出详细推理，直接提交动作。"""

TOOLS = [
    {
        "name": "move",
        "description": "按顺序执行 1–20 步（U/D/L/R），返回执行结果和新的棋盘。撞墙或推不动会停止本批余下动作。",
        "parameters": {
            "type": "object",
            "properties": {
                "moves": {
                    "type": "string",
                    "description": "U/D/L/R 组成的 1–20 步，例如 \"RRUL\"",
                }
            },
            "required": ["moves"],
        },
    },
    {
        "name": "restart",
        "description": "放弃本次机会，棋盘回到开局布局。消耗一次机会。",
        "parameters": {"type": "object", "properties": {}},
    },
]

MAX_CHANCES = 3
MAX_STEPS_PER_CHANCE = 160
MAX_TOOL_CALLS = 90
MAX_MOVES_PER_BATCH = 20
MAX_EMPTY_RETRIES = 3  # consecutive no-tool-call responses before giving up

_PUZZLES_PATH = Path(__file__).parent / "puzzles.json"
_CONFIG_PATH = Path(__file__).parent.parent / "config.yaml"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _load_puzzles() -> list[dict]:
    return json.loads(_PUZZLES_PATH.read_text(encoding="utf-8"))


def _status_line(chance: int, steps: int, remaining: int) -> str:
    return f"第 {chance}/{MAX_CHANCES} 次机会 · 本次 {steps}/{MAX_STEPS_PER_CHANCE} 步 · 剩余工具调用 {remaining}"


def _initial_message(game: SokobanGame) -> str:
    return (
        f"开局布局：\n{game.render()}\n"
        f"{_status_line(1, 0, MAX_TOOL_CALLS)}\n请开始。"
    )


# ---------------------------------------------------------------------------
# Single puzzle run
# ---------------------------------------------------------------------------


def _run_puzzle(
    client: LLMClient,
    puzzle: dict,
    tui: "TUI | None" = None,
    traj: "TrajectoryWriter | None" = None,
    tui_ctx: dict | None = None,
    level_data: dict | None = None,
    flush_fn=None,
) -> dict:
    """Run one puzzle for one model; return a level result dict."""
    game = SokobanGame(puzzle["grid"])
    level_id = puzzle["id"]
    tier = puzzle["tier"]

    chance = 1
    steps_in_chance = 0
    total_steps = 0
    tool_calls_used = 0
    terminal: str | None = None
    start_time = time.time()

    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": _initial_message(game)},
    ]

    consecutive_empty = 0

    if tui:
        tui.start_level(sokoban_to_rich(game.render()))
        tui.update_output(
            f"Level: {level_id}  开始",
            "",
            _status_line(chance, steps_in_chance, MAX_TOOL_CALLS),
        )

    while terminal is None:
        if tool_calls_used >= MAX_TOOL_CALLS:
            terminal = "out_of_calls"
            break
        if chance > MAX_CHANCES:
            terminal = "out_of_chances"
            break

        if tui:
            _q = msg_preview(messages[-1]["content"], maxlen=400)
            _resp_buf = [""]

            def _on_tok(tok: str) -> None:
                _resp_buf[0] += tok
                tui.stream_response(_resp_buf[0].replace("\n", " "))

            tui.begin_query(_q, _status_line(chance, steps_in_chance, MAX_TOOL_CALLS - tool_calls_used))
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

        if not resp.tool_calls:
            consecutive_empty += 1
            if consecutive_empty >= MAX_EMPTY_RETRIES:
                terminal = "out_of_calls"
                break
            messages.append({"role": "assistant", "content": resp.text or "(未调用工具)"})
            messages.append({"role": "user", "content": "还没有通关。请用 move 提交下一批动作，或用 restart 重开本次机会。"})
            continue

        consecutive_empty = 0

        messages.append(
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.input}
                    for tc in resp.tool_calls
                ],
            }
        )
        tool_results: list[dict] = []

        for tc in resp.tool_calls:
            if terminal is not None:
                tool_results.append(
                    {"type": "tool_result", "tool_use_id": tc.id, "content": "本局已结束。"}
                )
                continue

            tool_calls_used += 1
            remaining = MAX_TOOL_CALLS - tool_calls_used

            if tc.name == "move":
                moves_str = tc.input.get("moves", "") if isinstance(tc.input, dict) else ""

                try:
                    parsed = SokobanGame._parse_directions(moves_str)
                except (ValueError, AttributeError):
                    parsed = []
                    err = f"动作格式错误（{moves_str!r}），请用 U/D/L/R 组成的字符串。"
                    feedback = err + f"\n{game.render()}\n{_status_line(chance, steps_in_chance, remaining)}"
                    tool_results.append({"type": "tool_result", "tool_use_id": tc.id, "content": feedback})
                    if tool_calls_used >= MAX_TOOL_CALLS:
                        terminal = "out_of_calls"
                    continue

                batch_len = len(parsed)

                if batch_len == 0:
                    feedback = "未提供动作，请提交 1–20 步 U/D/L/R 动作。"
                    feedback += f"\n{game.render()}\n{_status_line(chance, steps_in_chance, remaining)}"
                    tool_results.append({"type": "tool_result", "tool_use_id": tc.id, "content": feedback})
                    if tool_calls_used >= MAX_TOOL_CALLS:
                        terminal = "out_of_calls"
                    continue

                if batch_len > MAX_MOVES_PER_BATCH:
                    feedback = (
                        f"一次最多提交 {MAX_MOVES_PER_BATCH} 步，"
                        f"你提交了 {batch_len} 步，请减少步数后重新提交。"
                    )
                    feedback += f"\n{game.render()}\n{_status_line(chance, steps_in_chance, remaining)}"
                    tool_results.append({"type": "tool_result", "tool_use_id": tc.id, "content": feedback})
                    if tool_calls_used >= MAX_TOOL_CALLS:
                        terminal = "out_of_calls"
                    continue
                sim = copy.deepcopy(game) if tui else None
                steps_budget = max(0, MAX_STEPS_PER_CHANCE - steps_in_chance)
                result = game.move(moves_str, max_steps=steps_budget)
                steps_in_chance += result.steps_executed
                total_steps += result.steps_executed
                if tui:
                    # One frame per executed movement step, played back independent of the LLM.
                    action = f"#{tool_calls_used}: {format_sokoban_moves(moves_str)}"
                    moved_steps = (
                        result.blocked_at - 1
                        if result.blocked_at is not None
                        else result.steps_executed
                    )
                    if moved_steps <= 0:
                        tui.enqueue_frame(sokoban_to_rich(sim.render()), action)
                    for i, d in enumerate(parsed[:moved_steps]):
                        sim.move(d)
                        tui.enqueue_frame(sokoban_to_rich(sim.render()), action if i == 0 else None)

                feedback = f"执行了 {result.steps_executed} 步（推箱 {result.boxes_pushed} 次）"

                if result.blocked_at is not None:
                    skipped = batch_len - result.blocked_at
                    feedback += f"\n第 {result.blocked_at} 步被挡住，停止本批后续 {skipped} 步。"

                if game.is_solved():
                    feedback += (
                        f"\n全部箱子已到位，通关！"
                        f"用的是第 {chance}/{MAX_CHANCES} 次机会，本次 {steps_in_chance} 步。"
                    )
                    terminal = "solved"
                elif result.deadlock:
                    dead_step = result.blocked_at if result.blocked_at is not None else result.steps_executed
                    feedback += f"\n第 {dead_step} 步触发死局，本次机会结束。"
                    game.restart()
                    if tui:
                        tui.enqueue_frame(sokoban_to_rich(game.render()), "↺ 本次机会结束，重开")
                    chance += 1
                    steps_in_chance = 0
                    if chance > MAX_CHANCES:
                        terminal = "out_of_chances"
                    else:
                        feedback += f"\n{game.render()}\n{_status_line(chance, 0, remaining)}"
                elif steps_in_chance >= MAX_STEPS_PER_CHANCE:
                    feedback += "\n步数耗尽，本次机会结束。"
                    game.restart()
                    if tui:
                        tui.enqueue_frame(sokoban_to_rich(game.render()), "↺ 本次机会结束，重开")
                    chance += 1
                    steps_in_chance = 0
                    if chance > MAX_CHANCES:
                        terminal = "out_of_chances"
                    else:
                        feedback += f"\n{game.render()}\n{_status_line(chance, 0, remaining)}"
                else:
                    feedback += f"\n{game.render()}\n{_status_line(chance, steps_in_chance, remaining)}"

            elif tc.name == "restart":
                game.restart()
                if tui:
                    tui.enqueue_frame(sokoban_to_rich(game.render()), f"#{tool_calls_used}: 重开")
                old_chance = chance
                chance += 1
                steps_in_chance = 0
                if chance > MAX_CHANCES:
                    terminal = "out_of_chances"
                    feedback = f"已放弃第 {old_chance}/{MAX_CHANCES} 次机会。3 次机会已用完。"
                else:
                    feedback = f"已放弃第 {old_chance}/{MAX_CHANCES} 次机会，棋盘回到开局布局。"
                    feedback += f"\n{game.render()}\n{_status_line(chance, 0, remaining)}"

            else:
                feedback = f"未知工具：{tc.name}。请使用 move 或 restart。"
                feedback += f"\n{game.render()}\n{_status_line(chance, steps_in_chance, remaining)}"

            tool_results.append({"type": "tool_result", "tool_use_id": tc.id, "content": feedback})

            if tool_calls_used >= MAX_TOOL_CALLS and terminal is None:
                terminal = "out_of_calls"

        messages.append({"role": "user", "content": tool_results})

        if level_data is not None:
            _ld_action = ", ".join(
                f"{tc.name}({tc.input.get('moves', '') if tc.name == 'move' else ''})"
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
                    f"{tc.name}({tc.input.get('moves', '') if tc.name == 'move' else ''})"
                    for tc in resp.tool_calls
                )
                _action = (resp.text.strip() + "  " + _tc) if resp.text.strip() else _tc
            else:
                _action = resp.text.strip() or f"[{resp.stop_reason}]"
            _result = msg_preview(messages[-1]["content"])
            _status = _status_line(chance, steps_in_chance, MAX_TOOL_CALLS - tool_calls_used)
            tui.update_output(_action, _result, _status)
            if tui_ctx:
                tui.update_progress(
                    tui_ctx["module"], tui_ctx["model"],
                    level_id, tui_ctx["level_idx"], tui_ctx["total"],
                    turn=tool_calls_used,
                )

    duration_ms = int((time.time() - start_time) * 1000)

    if tui:
        tui.finish_level(terminal == "solved")

    return {
        "level_id": level_id,
        "tier": tier,
        "passed": terminal == "solved",
        "chance": min(chance, MAX_CHANCES),
        "steps": total_steps,
        "tool_calls": tool_calls_used,
        "duration_ms": duration_ms,
        "terminal": terminal,
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def run_sokoban(
    models: list[str],
    output_dir: str,
    module_mode: "dict[str, str] | None" = None,
    thinking_override: str | None = None,
    tui: "TUI | None" = None,
    log_dir: str | None = None,
    _summaries_out: list | None = None,
) -> None:
    """Run sokoban tests and write JSON results.

    Args:
        models: model names to test; empty = all models in config.
        output_dir: directory to write result JSON files into.
        module_mode: parsed --module_mode dict. Key: level (comma-separated
            puzzle IDs or "all"). Empty/absent → all puzzles.
        thinking_override: if "max", override all models' thinking setting.
        tui: TUI instance for live display; None = use print().
        log_dir: base directory for JSONL trajectory logs; None = no logging.
    """
    mm = module_mode or {}
    raw_level = mm.get("level", "")
    levels = [] if raw_level in ("", "all") else [l.strip() for l in raw_level.split(",") if l.strip()]

    all_models = filter_models(load_models(str(_CONFIG_PATH)), models)
    if thinking_override:
        for m in all_models:
            m.thinking = thinking_override

    all_puzzles = _load_puzzles()
    if levels:
        all_puzzles = [p for p in all_puzzles if p["id"] in levels]
        if not all_puzzles:
            known = [p["id"] for p in _load_puzzles()]
            print(
                f"[sokoban] 警告：--module_mode level 中没有匹配的关卡 ID: {levels}\n"
                f"  可用关卡：{', '.join(known)}"
            )
            return

    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    for model_cfg in all_models:
        client = LLMClient(model_cfg)
        level_results: list[dict] = []
        passed_count = 0

        if tui is None:
            print(f"\n[sokoban] model={model_cfg.llm_model}  levels={len(all_puzzles)}")

        run_ts = datetime.now()
        safe_model = sanitize_filename(model_cfg.llm_model)
        log_subdir = (
            Path(log_dir) / f"{run_ts.strftime('%Y%m%d_%H%M%S')}_sokoban_{safe_model}"
            if log_dir else None
        )
        tui_ctx = {"module": "sokoban", "model": model_cfg.llm_model, "total": len(all_puzzles)}

        summary_data: dict = {
            "module": "sokoban",
            "model": model_cfg.llm_model,
            "started_at": run_ts.strftime("%Y-%m-%dT%H:%M:%S"),
            "status": "running",
            "levels": [],
            "totals": {"passed": 0, "total": len(all_puzzles), "input_tokens": 0, "output_tokens": 0},
        }
        summary_path = Path(log_subdir) / "summary.json" if log_subdir else None
        if _summaries_out is not None:
            _summaries_out.append(summary_data)

        def _write_summary() -> None:
            if summary_path:
                summary_path.parent.mkdir(parents=True, exist_ok=True)
                summary_path.write_text(json.dumps(summary_data, ensure_ascii=False, indent=2), encoding="utf-8")

        for idx, puzzle in enumerate(all_puzzles, 1):
            if tui is None:
                print(f"  {puzzle['id']} ... ", end="", flush=True)
            if tui:
                tui.update_progress("sokoban", model_cfg.llm_model, puzzle["id"], idx, len(all_puzzles), wins=passed_count)
            level_data: dict = {
                "level_id": puzzle["id"],
                "tier": puzzle.get("tier", ""),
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
                TrajectoryWriter(log_subdir / f"{puzzle['id']}.jsonl")
                if log_subdir else None
            )
            try:
                result = _run_puzzle(
                    client, puzzle, tui=tui, traj=traj,
                    tui_ctx={**tui_ctx, "level_idx": idx},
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
                    f"{result['terminal']}  steps={result['steps']}  "
                    f"calls={result['tool_calls']}"
                )

        summary_data["status"] = "complete"
        if mm.get("level", "") in ("", "all"):
            append_history(summary_data, log_dir, module_mode)
        _write_summary()

        ts = datetime.now()
        output = {
            "module": "sokoban",
            "model": model_cfg.llm_model,
            "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%S"),
            "levels": level_results,
            "summary": {"passed": passed_count, "total": len(all_puzzles)},
        }

        filename = f"{ts.strftime('%Y%m%d_%H%M%S')}_{safe_model}.json"
        filepath = out_path / filename
        filepath.write_text(
            json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if tui is None:
            print(f"  -> {filepath}  passed={passed_count}/{len(all_puzzles)}")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="Sokoban LLM test runner")
    parser.add_argument(
        "--models", nargs="*", default=[], metavar="MODEL",
        help="model names from config (default: all)",
    )
    parser.add_argument(
        "--module_mode", default="", metavar="KEY:VALUE[:KEY:VALUE...]",
        help=(
            "Module-specific params as colon-separated key:value pairs. "
            "Key for sokoban: level (all or comma-separated puzzle IDs). "
            "Example: level:s01,s02"
        ),
    )
    parser.add_argument(
        "--output", default=str(_ROOT_DIR / "results" / "sokoban"),
        help="output directory (default: results/sokoban/)",
    )
    parser.add_argument(
        "--thinking", action="store_true",
        help="override all models' thinking to max",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    run_sokoban(
        models=args.models or [],
        output_dir=args.output,
        module_mode=parse_module_mode(args.module_mode),
        thinking_override="max" if args.thinking else None,
    )


if __name__ == "__main__":
    main()

