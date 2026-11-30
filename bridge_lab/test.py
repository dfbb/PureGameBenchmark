"""Bridge-Lab test runner.

Exactly 2 LLM tool calls per level (1st submission + optional correction).
No game loop — just two rounds of interaction.

CLI:
    python bridge_lab/test.py [--module_mode KEY:VALUE] [--models all|MODEL ...]
                              [--output DIR] [--thinking]

API:
    from bridge_lab.test import run_bridge_lab
    run_bridge_lab(models, output_dir)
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
from common.tui import TUI, msg_preview, print_summary_ascii
from bridge_lab.anim import base_frame, build_frames
from bridge_lab.engine import analyze_bridge, AnalysisResult

logger = logging.getLogger(__name__)

_PROBLEMS_DIR = Path(__file__).parent / "problems"
_CONFIG_PATH = Path(__file__).parent.parent / "config.yaml"

DEFAULT_LEVELS = ["resilience", "long-span", "twin-leaf", "cargo-lift", "convoy", "three-docks"]

_TIER_MAP: dict[str, str] = {
    "resilience": "simple",
    "long-span": "simple",
    "twin-leaf": "medium",
    "cargo-lift": "medium",
    "convoy": "complex",
    "three-docks": "complex",
}

# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT_BASE = (
    "你在参加「造桥实验室」评测，不是代码助手。"
    "目标：提交一座合法桥梁，让车辆通过全部公开校核，并尽量降低材料成本。"
    "通过优先，成本其次；只有平台验算能判定结果。\n\n"
    "规则：\n"
    "- 全部数值是合成游戏设定，采用 SI 单位，不是工程设计标准。\n"
    "- 你只有 submit 一个工具，用来提交整份设计；没有试算工具、代码执行、文件、浏览或联网能力。"
    "不要声称运行过外部模拟。\n"
    "- 每关有两次生命。第 1 次提交立即验算：通过则本局结束；失败（包括几何非法或数值无法验算）"
    "会返回首个超限诊断，并允许一次完整修正。第 2 次提交是终局，即使再次失败或非法也结束。"
    "非法动作同样消耗一次机会。\n"
    "- 诊断只包含首个超限时刻或首个非法原因，不包含超限之后的假想结果、完整内力包络或参考解。"
    "校核是准静态线弹性超限代理，不模拟真实断裂、车辆落水或车辆动力学。\n"
    "- 冻结公开题面在首条用户消息中给出。不要提交或改写题面给定的节点、固定弦杆、支座或锚点；"
    "只提交新增节点、杆件，以及题面要求时的 mechanism。\n"
    "- explanation 用中文简要说明设计；它不是判分依据。不要输出其他多余字段。"
)

_SYSTEM_PROMPT_EXTREME = (
    "\n\n极限六关补充：\n"
    "- 必须完成所有公开工况、缺杆情形或运动阶段。同一关内结构不可改变。\n"
    "- 双叶题使用 assembly：left/right 各提交一份本地坐标的完整结构及 mechanism，"
    "stages 提交角度、先后顺序和动作。根 nodes/members 为空数组；各叶的几何、材料和限值以 "
    "advanced.leaves[].problem 为准。每片桥叶的受力独立，由自己的铰点和液压杆承重；"
    "对接只连通道路，不增加地面支座。\n"
    "- 车辆位置由平台按动作连续推进，不能在设计中指定或瞬移车辆。必须满足完整任务循环。"
    "非法结构或阶段表会给出原因；物理失败反馈停在首个失败姿态。"
)

SYSTEM_PROMPT = _SYSTEM_PROMPT_BASE + _SYSTEM_PROMPT_EXTREME

# ---------------------------------------------------------------------------
# Tool schema
# ---------------------------------------------------------------------------

_SUBMIT_DESCRIPTION = (
    "提交整份桥梁设计并立即验算。"
    "第 1 次失败会返回首个超限诊断，并允许且仅允许一次完整修正；"
    "通过或第 2 次提交后本局结束。"
)


def _node_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "x_m": {"type": "number"},
            "y_m": {"type": "number"},
        },
        "required": ["id", "x_m", "y_m"],
        "additionalProperties": False,
    }


def _member_schema(build_profiles: list) -> dict:
    return {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "a": {"type": "string"},
            "b": {"type": "string"},
            "profile": {"type": "string", "enum": build_profiles},
        },
        "required": ["id", "a", "b", "profile"],
        "additionalProperties": False,
    }


def _mechanism_schema(mech: dict) -> dict:
    return {
        "type": "object",
        "properties": {
            "actuator_node": {"type": "string"},
            "open_deg": {
                "type": "number",
                "minimum": mech.get("minAngle_deg", 0),
                "maximum": mech.get("maxAngle_deg", 80),
            },
        },
        "required": ["actuator_node", "open_deg"],
        "additionalProperties": False,
    }


def _leaf_design_schema(leaf_problem: dict) -> dict:
    build_profiles = leaf_problem.get("buildProfiles", [])
    mech = leaf_problem.get("mechanism")
    props: dict = {
        "nodes": {"type": "array", "items": _node_schema()},
        "members": {"type": "array", "items": _member_schema(build_profiles)},
    }
    required = ["nodes", "members"]
    if mech:
        props["mechanism"] = _mechanism_schema(mech)
        required.append("mechanism")
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


def _make_tools(problem: dict) -> list:
    """Build submit tool with full nested schema derived from the problem definition."""
    build_profiles = problem.get("buildProfiles", [])
    adv = problem.get("advanced", {})
    kind = adv.get("kind", "")

    if kind == "assembly":
        leaves = adv.get("leaves", [])
        max_stages = adv.get("maxStages", 10)
        stage_actions = ["ship", "cross", "transfer", "deliver", "reset"]
        design_schema: dict = {
            "type": "object",
            "properties": {
                "nodes": {"type": "array", "items": {}, "maxItems": 0},
                "members": {"type": "array", "items": {}, "maxItems": 0},
                "assembly": {
                    "type": "object",
                    "properties": {
                        "left": _leaf_design_schema(
                            leaves[0]["problem"] if len(leaves) > 0 else {}
                        ),
                        "right": _leaf_design_schema(
                            leaves[1]["problem"] if len(leaves) > 1 else {}
                        ),
                        "stages": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "angles_deg": {
                                        "type": "array",
                                        "items": {"type": "number", "minimum": 0, "maximum": 80},
                                        "minItems": 2,
                                        "maxItems": 2,
                                    },
                                    "order": {
                                        "type": "array",
                                        "items": {"type": "string", "enum": ["left", "right"]},
                                        "minItems": 2,
                                        "maxItems": 2,
                                    },
                                    "action": {"type": "string", "enum": stage_actions},
                                },
                                "required": ["angles_deg", "order", "action"],
                                "additionalProperties": False,
                            },
                            "minItems": 1,
                            "maxItems": max_stages,
                        },
                    },
                    "required": ["left", "right", "stages"],
                    "additionalProperties": False,
                },
            },
            "required": ["nodes", "members", "assembly"],
            "additionalProperties": False,
        }
    else:
        mech = problem.get("mechanism") or adv.get("mechanism")
        props: dict = {
            "nodes": {"type": "array", "items": _node_schema()},
            "members": {"type": "array", "items": _member_schema(build_profiles)},
        }
        required = ["nodes", "members"]
        if mech:
            props["mechanism"] = _mechanism_schema(mech)
            required.append("mechanism")
        design_schema = {
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        }

    return [
        {
            "name": "submit",
            "description": _SUBMIT_DESCRIPTION,
            "parameters": {
                "type": "object",
                "properties": {
                    "design": design_schema,
                    "explanation": {"type": "string"},
                },
                "required": ["design", "explanation"],
                "additionalProperties": False,
            },
        }
    ]

# ---------------------------------------------------------------------------
# Problem helpers
# ---------------------------------------------------------------------------

def extract_public(problem: dict) -> dict:
    """Strip internal-only fields before sending to the model."""
    return {k: v for k, v in problem.items() if k not in ("version", "generatorVersion")}


def format_feedback(result: AnalysisResult) -> str:
    if result.passed:
        return json.dumps({"passed": True, "cost": result.cost}, ensure_ascii=False)
    elif not result.valid:
        return json.dumps({"passed": False, "valid": False, "issues": result.issues}, ensure_ascii=False)
    else:
        ff = result.first_failure
        return json.dumps(
            {
                "passed": False,
                "firstFailure": {
                    "limit": ff["limit"] if ff else None,
                    "front_m": ff["front_m"] if ff else None,
                }
                if ff
                else None,
                "issues": result.issues,
            },
            ensure_ascii=False,
        )


def _initial_message(problem: dict) -> str:
    adv = problem.get("advanced", {})
    kind = adv.get("kind", "")
    title = problem.get("title", "")
    budget = problem.get("budget", "")
    brief = problem.get("brief", "")
    public = extract_public(problem)
    sections = [
        f"关卡：{title} · {kind}（预算 {budget}）",
        brief,
        "这是第 1 次提交（共 2 次），目前没有任何诊断。请用 submit 提交完整设计。",
        "冻结公开题面（唯一权威输入）：",
        json.dumps(public, ensure_ascii=False),
    ]
    return "\n\n".join(sections)

# ---------------------------------------------------------------------------
# Single-level runner
# ---------------------------------------------------------------------------

def _run_level(
    client: LLMClient,
    level_id: str,
    problem: dict,
    tui: "TUI | None" = None,
    traj: "TrajectoryWriter | None" = None,
    tui_ctx: dict | None = None,
    level_data: dict | None = None,
    flush_fn=None,
) -> dict:
    """Run one level (up to 2 LLM calls). Returns a level result dict."""
    start_time = time.time()
    rounds_used = 0       # LLM API calls made
    submits_used = 0      # analyze_bridge calls (model actually called submit)
    last_result: AnalysisResult | None = None
    tools = _make_tools(problem)

    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": _initial_message(problem)},
    ]

    if tui:
        # Canvas leaves room for the Win/Lose banner (right) and the other panels.
        cv_w, cv_h = max(40, tui.width - 6 - 36), max(8, tui.height - 23)
        tui.start_level(base_frame(problem, cv_w, cv_h), hold=0.5)
        if tui_ctx:
            tui.update_progress(
                tui_ctx["module"], tui_ctx["model"],
                level_id, tui_ctx["level_idx"], tui_ctx["total"],
            )

    for attempt in [1, 2]:
        _q = msg_preview(messages[-1]["content"], maxlen=400)
        _resp_buf = [""]

        def _on_tok(tok: str) -> None:
            _resp_buf[0] += tok
            if tui:
                tui.stream_response(_resp_buf[0].replace("\n", " "))

        _on_counts = (lambda i, o: tui.stream_token_counts(i, o)) if tui else None

        if tui:
            tui.begin_query(_q, f"关卡 {level_id}  第 {attempt}/2 次提交")

        try:
            turn_start = time.time()
            resp = client.chat(messages, tools, on_token=_on_tok, on_token_counts=_on_counts)
        except Exception as exc:
            logger.warning("LLM call failed for %s attempt %d: %s", level_id, attempt, exc)
            break

        if traj:
            traj.log_turn(messages, tools, resp)
        if tui:
            tui.update_tokens(resp.input_tokens, resp.output_tokens)
        rounds_used += 1

        if not resp.tool_calls:
            # Model didn't call any tool — treat as terminal error.
            break

        tc = resp.tool_calls[0]

        if tc.name != "submit":
            result_feedback = "工具调用无效：只能使用 submit。"
        else:
            design = tc.input.get("design", {}) if isinstance(tc.input, dict) else {}
            trace: list[dict] = []
            last_result = analyze_bridge(problem, design, trace=trace)
            submits_used += 1
            result_feedback = format_feedback(last_result)

        # Append assistant turn (tool_use block) + tool result.
        messages.append({
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.input}
            ],
        })

        passed_this_attempt = last_result.passed if last_result else False

        if tui:
            design = tc.input.get("design", {}) if isinstance(tc.input, dict) else {}
            n_nodes = len(design.get("nodes", [])) if isinstance(design, dict) else 0
            n_members = len(design.get("members", [])) if isinstance(design, dict) else 0
            if tc.name == "submit":
                # Play build-up + load sweep at their own pace, independent of the LLM.
                for frame in build_frames(
                    problem, design, trace, last_result, cv_w, cv_h,
                    f"#{submits_used}: 提交设计（{n_nodes}节点/{n_members}杆）",
                ):
                    tui.enqueue_frame(*frame)
            tui.update_output(
                f"submit() attempt={attempt}",
                result_feedback.split("\n")[0][:80],
                "PASSED" if passed_this_attempt else f"round {rounds_used}",
            )
            if tui_ctx:
                tui.update_progress(
                    tui_ctx["module"], tui_ctx["model"],
                    level_id, tui_ctx["level_idx"], tui_ctx["total"],
                    turn=rounds_used,
                )
        # On attempt 1 failure, include the last-chance reminder in the same user message
        # to maintain strict role alternation (user → assistant → user → …).
        user_content: list[dict] = [
            {"type": "tool_result", "tool_use_id": tc.id, "content": result_feedback}
        ]
        if attempt == 1 and not passed_this_attempt:
            user_content.append({
                "type": "text",
                "text": "首稿未通过。第 2 次提交是最后一次机会，请提交一份完整修正设计（未修改的节点和杆件也要完整重交）。",
            })
        messages.append({"role": "user", "content": user_content})

        if level_data is not None:
            _ld_design = tc.input.get("design", {}) if isinstance(tc.input, dict) else {}
            _ld_n = len(_ld_design.get("nodes", [])) if isinstance(_ld_design, dict) else 0
            _ld_m = len(_ld_design.get("members", [])) if isinstance(_ld_design, dict) else 0
            level_data["turns"].append({
                "n": attempt,
                "action": f"submit({_ld_n}nodes/{_ld_m}members)",
                "result_preview": result_feedback.split("\n")[0][:100],
                "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens,
                "duration_ms": int((time.time() - turn_start) * 1000),
            })
            level_data["input_tokens"] += resp.input_tokens
            level_data["output_tokens"] += resp.output_tokens
            if flush_fn:
                flush_fn()

        if passed_this_attempt:
            break
        if attempt == 2:
            break

    duration_ms = int((time.time() - start_time) * 1000)
    passed = last_result.passed if last_result else False
    if tui:
        tui.finish_level(passed)
    cost = last_result.cost if last_result else 0.0
    first_failure = last_result.first_failure if last_result else None

    return {
        "level_id": level_id,
        "tier": _TIER_MAP.get(level_id, "unknown"),
        "passed": passed,
        "attempts": rounds_used,       # LLM rounds used (1 or 2)
        "cost": cost,
        "tool_calls": submits_used,    # actual submit calls analyzed
        "duration_ms": duration_ms,
        "first_failure": first_failure,
    }

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def run_bridge_lab(
    models: list[str],
    output_dir: str,
    module_mode: "dict[str, str] | None" = None,
    thinking_override: str | None = None,
    tui: "TUI | None" = None,
    log_dir: str | None = None,
    _summaries_out: list | None = None,
) -> None:
    """Run bridge-lab tests and write JSON results.

    Args:
        models: model names to test; empty = all in config.
        output_dir: directory for result JSON files.
        module_mode: parsed --module_mode dict. Key: level (comma-separated
            level IDs or "all"). Empty/absent → all 6 defaults.
        thinking_override: if "max", override all models' thinking setting.
        tui: TUI instance for live display; None = use print().
        log_dir: base directory for JSONL trajectory logs; None = no logging.
    """
    mm = module_mode or {}
    raw_level = mm.get("level", "")
    if raw_level in ("", "all"):
        target_levels = list(DEFAULT_LEVELS)
    else:
        target_levels = [l.strip() for l in raw_level.split(",") if l.strip()]

    all_models = filter_models(load_models(str(_CONFIG_PATH)), models)
    if thinking_override:
        for m in all_models:
            m.thinking = thinking_override

    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    for model_cfg in all_models:
        client = LLMClient(model_cfg)
        level_results: list[dict] = []
        passed_count = 0

        if tui is None:
            print(f"\n[bridge_lab] model={model_cfg.llm_model}  levels={len(target_levels)}")

        run_ts = datetime.now()
        safe_model = sanitize_filename(model_cfg.llm_model)
        log_subdir = (
            Path(log_dir) / f"{run_ts.strftime('%Y%m%d_%H%M%S')}_bridge_lab_{safe_model}"
            if log_dir else None
        )
        tui_ctx = {"module": "bridge_lab", "model": model_cfg.llm_model, "total": len(target_levels)}

        summary_data: dict = {
            "module": "bridge_lab",
            "model": model_cfg.llm_model,
            "started_at": run_ts.strftime("%Y-%m-%dT%H:%M:%S"),
            "status": "running",
            "levels": [],
            "totals": {"passed": 0, "total": len(target_levels), "input_tokens": 0, "output_tokens": 0},
        }
        summary_path = Path(log_subdir) / "summary.json" if log_subdir else None
        if _summaries_out is not None:
            _summaries_out.append(summary_data)

        def _write_summary() -> None:
            if summary_path:
                summary_path.parent.mkdir(parents=True, exist_ok=True)
                summary_path.write_text(json.dumps(summary_data, ensure_ascii=False, indent=2), encoding="utf-8")

        for idx, level_id in enumerate(target_levels, 1):
            prob_file = _PROBLEMS_DIR / f"{level_id}.json"
            if not prob_file.exists():
                logger.warning("Problem file not found: %s — skipped", prob_file)
                continue
            problem = json.loads(prob_file.read_text(encoding="utf-8"))

            if tui is None:
                print(f"  {level_id} ... ", end="", flush=True)
            if tui:
                tui.update_progress("bridge_lab", model_cfg.llm_model, level_id, idx, len(target_levels), wins=passed_count)
            level_data: dict = {
                "level_id": level_id,
                "tier": _TIER_MAP.get(level_id, "unknown"),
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
                result = _run_level(
                    client, level_id, problem, tui=tui, traj=traj,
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
            })
            if result["passed"]:
                passed_count += 1
            summary_data["totals"]["passed"] = passed_count
            summary_data["totals"]["input_tokens"] += level_data["input_tokens"]
            summary_data["totals"]["output_tokens"] += level_data["output_tokens"]
            _write_summary()
            if tui is None:
                print(
                    f"{'passed' if result['passed'] else 'failed'}"
                    f"  attempts={result['attempts']}"
                    f"  calls={result['tool_calls']}"
                )

        summary_data["status"] = "complete"
        if mm.get("level", "") in ("", "all"):
            append_history(summary_data, log_dir, module_mode)
        _write_summary()

        ts = datetime.now()
        output = {
            "module": "bridge_lab",
            "model": model_cfg.llm_model,
            "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%S"),
            "levels": level_results,
            "summary": {"passed": passed_count, "total": len(level_results)},
        }
        filename = f"{ts.strftime('%Y%m%d_%H%M%S')}_{safe_model}.json"
        filepath = out_path / filename
        filepath.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
        if tui is None:
            print(f"  -> {filepath}  passed={passed_count}/{len(level_results)}")

# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Bridge-Lab LLM test runner")
    parser.add_argument(
        "--module_mode", default="", metavar="KEY:VALUE[:KEY:VALUE...]",
        help=(
            "Module-specific params as colon-separated key:value pairs. "
            "Key for bridge_lab: level (all or comma-separated level IDs). "
            "Example: level:resilience,long-span"
        ),
    )
    parser.add_argument(
        "--models", nargs="*", default=[], metavar="MODEL",
        help="model names from config (default: all)",
    )
    parser.add_argument(
        "--output", default=str(_ROOT_DIR / "results" / "bridge_lab"), metavar="DIR",
        help="output directory for result JSON files",
    )
    parser.add_argument(
        "--thinking", action="store_true",
        help="enable extended thinking (sets thinking=max for all models)",
    )
    args = parser.parse_args()

    models = args.models
    if models == ["all"]:
        models = []

    thinking_override = "max" if args.thinking else None

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    run_bridge_lab(
        models=models,
        output_dir=args.output,
        module_mode=parse_module_mode(args.module_mode),
        thinking_override=thinking_override,
    )


if __name__ == "__main__":
    main()
