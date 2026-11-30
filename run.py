# Usage:
# python run.py --module sokoban|cube|bridge_lab|all
#               [--models all|MODEL_NAME ...]
#               [--module_mode KEY:VALUE[:KEY:VALUE...]]
#               [--module_help]
#               [--output DIR]
#               [--thinking]

import argparse
import sys
from pathlib import Path

# 允许 `python run.py` 和 `python -m run` 两种调用方式
_ROOT_DIR = Path(__file__).resolve().parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from sokoban.test import run_sokoban
from cube.test import run_cube, DEFAULT_LEVELS as CUBE_DEFAULT_LEVELS, _DEFAULT_3X_LEVELS as CUBE_3X_LEVELS
from bridge_lab.test import run_bridge_lab, DEFAULT_LEVELS as BRIDGE_DEFAULT_LEVELS
from common.config import parse_module_mode
from common.tui import TUI, print_summary_ascii

# Per-module --module_mode help text shown by --module_help
_MODULE_MODE_HELP = {
    "sokoban": """\
Module: sokoban
  --module_mode KEY:VALUE[:KEY:VALUE...]

  Keys:
    level   Comma-separated puzzle IDs, or "all" (default: all puzzles)
            Available: v2-s1-01, v2-s1-02, v2-s2-01, v2-s2-02,
                       v2-s3-01, v2-s3-02, v2-s4-01, v2-s4-02,
                       v2-s5-01, v2-s5-02, v2-s6-01, v2-s6-02

  Examples:
    --module_mode level:v2-s1-01,v2-s2-01
    --module_mode level:all
""",
    "cube": f"""\
Module: cube
  --module_mode KEY:VALUE[:KEY:VALUE...]

  Keys:
    mode    Cube size: 2 (default) or 3
    level   Comma-separated level IDs, or "all"
            Default 2×2 levels: {", ".join(CUBE_DEFAULT_LEVELS)}
            Available 3×3 levels: {", ".join(CUBE_3X_LEVELS)}

  Examples:
    --module_mode level:2x01,2x03
    --module_mode mode:3:level:3x01,3x03
    --module_mode mode:3:level:all
""",
    "bridge_lab": f"""\
Module: bridge_lab
  --module_mode KEY:VALUE[:KEY:VALUE...]

  Keys:
    level   Comma-separated level IDs, or "all" (default: all 6 levels)
            Available: {", ".join(BRIDGE_DEFAULT_LEVELS)}

  Examples:
    --module_mode level:resilience,long-span
    --module_mode level:all
""",
    "all": """\
Module: all — runs sokoban, cube, bridge_lab in sequence.
  --module_mode is forwarded to each module; keys not recognised by a
  module are silently ignored.
""",
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Unified CLI test runner")
    parser.add_argument(
        "--module",
        required=True,
        choices=["sokoban", "cube", "bridge_lab", "all"],
        help="Which module to run",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=["all"],
        metavar="MODEL",
        help="Model names to test, or 'all' (default)",
    )
    parser.add_argument(
        "--module_mode",
        default="",
        metavar="KEY:VALUE[:KEY:VALUE...]",
        help="Module-specific params (see --module_help for per-module keys)",
    )
    parser.add_argument(
        "--module_help",
        action="store_true",
        help="Print --module_mode parameter docs for the selected module and exit",
    )
    parser.add_argument(
        "--output",
        default=str(_ROOT_DIR / "results"),
        metavar="DIR",
        help="Output directory (default: results/)",
    )
    parser.add_argument(
        "--thinking",
        action="store_true",
        help="Enable extended thinking (passes thinking_override='max')",
    )
    parser.add_argument(
        "--no-tui",
        action="store_true",
        help="Disable TUI and use plain print() output instead",
    )
    args = parser.parse_args()

    if args.module_help:
        print(_MODULE_MODE_HELP.get(args.module, f"No --module_mode docs for module: {args.module}"))
        sys.exit(0)

    models: list[str] = [] if args.models == ["all"] else args.models
    mm = parse_module_mode(args.module_mode)
    thinking_override = "max" if args.thinking else None
    base_output = args.output.rstrip("/")

    modules = (
        ["sokoban", "cube", "bridge_lab"] if args.module == "all" else [args.module]
    )

    log_dir = str(_ROOT_DIR / "logs")
    use_tui = not args.no_tui

    collected_summaries: list = []
    runners = {
        "sokoban": lambda tui: run_sokoban(
            models=models,
            output_dir=f"{base_output}/sokoban/",
            module_mode=mm,
            thinking_override=thinking_override,
            tui=tui,
            log_dir=log_dir,
            _summaries_out=collected_summaries,
        ),
        "cube": lambda tui: run_cube(
            models=models,
            output_dir=f"{base_output}/cube/",
            module_mode=mm,
            thinking_override=thinking_override,
            tui=tui,
            log_dir=log_dir,
            _summaries_out=collected_summaries,
        ),
        "bridge_lab": lambda tui: run_bridge_lab(
            models=models,
            output_dir=f"{base_output}/bridge_lab/",
            module_mode=mm,
            thinking_override=thinking_override,
            tui=tui,
            log_dir=log_dir,
            _summaries_out=collected_summaries,
        ),
    }

    try:
        if use_tui:
            with TUI() as tui:
                for module in modules:
                    runners[module](tui)
        else:
            for module in modules:
                print(f"[run.py] Running module: {module}", flush=True)
                runners[module](None)
                print(f"[run.py] Done: {module}", flush=True)
    except KeyboardInterrupt:
        print("\n[中断] 已输出汇总：", flush=True)
        for s in collected_summaries:
            print_summary_ascii(s)
        sys.exit(130)

    for s in collected_summaries:
        print_summary_ascii(s)


if __name__ == "__main__":
    main()
