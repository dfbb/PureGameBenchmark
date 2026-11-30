"""Append finished full-level (level=all) run summaries to <log_dir>/historyrecord.md."""
from __future__ import annotations

import contextlib
import io
from pathlib import Path

from cli.common.tui import print_summary_ascii


def append_history(summary: dict, log_dir: str | None, module_mode: dict | None) -> None:
    """Append one summary as a markdown section; no-op without log_dir."""
    if not log_dir:
        return
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        print_summary_ascii(summary)
    mode = ":".join(f"{k}:{v}" for k, v in (module_mode or {}).items()) or "-"
    text = (
        f"## {summary['module']} | {summary['model']} | {summary['started_at']}\n\n"
        f"- module_mode: `{mode}`\n\n"
        f"```\n{buf.getvalue().strip()}\n```\n\n"
    )
    path = Path(log_dir) / "historyrecord.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(text)
