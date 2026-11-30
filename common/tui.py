"""Rich terminal UI for the CLI test runner.

Layout (full-screen):
  ┌─── Game ────────────────────────────────────────────────┐
  │  ASCII game state + last 3 human-readable actions       │
  ├─── Output ─────────────────────────────────────────────┤
  │  发: query line 1                                       │
  │      query line 2                                       │
  │  收: streaming response line 1                          │
  │      streaming response line 2                          │
  │  status                                                 │
  ├─── Progress ───────────────────────────────────────────┤
  └─────────────────────────────────────────────────────────┘
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Any

from rich.console import Group
from rich.console import Console
from rich.cells import cell_len
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

# ---------------------------------------------------------------------------
# Color helpers
# ---------------------------------------------------------------------------

# Rubik's cube face colours (standard colour scheme)
_CUBE_COLORS: dict[str, str] = {
    "U": "bright_white",
    "R": "red",
    "F": "green",
    "D": "yellow",
    "L": "orange1",
    "B": "blue",
}

_CELL = "██"  # two-char block so each cell is roughly square in a terminal


def msg_preview(content: Any, maxlen: int = 70) -> str:
    """One-line preview of a message content (str or content-block list)."""
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict):
                parts.append(b.get("text", "") or b.get("content", "") or "")
        content = " ".join(p for p in parts if p)
    text = str(content).replace("\n", " ").strip()
    if len(text) > maxlen:
        return text[: maxlen - 3] + "..."
    return text


# Sokoban symbol colours
_SOK_COLORS: dict[str, tuple[str, str]] = {
    # (style, replacement) — every cell is 2 terminal columns wide
    "#": ("bold white on grey50", "██"),
    "_": ("dim white", " ·"),
    ".": ("bold yellow", " ○"),
    "$": ("bold cyan", "■■"),
    "@": ("bold green", " @"),
    "*": ("bold bright_green", "■■"),
    "+": ("bold bright_yellow", " @"),
}


def sokoban_to_rich(render_str: str) -> Text:
    """Convert a SokobanGame.render() string to a coloured rich Text."""
    t = Text()
    for i, ch in enumerate(render_str):
        if ch == "\n":
            t.append("\n")
        elif ch in _SOK_COLORS:
            style, rep = _SOK_COLORS[ch]
            t.append(rep, style=style)
        else:
            t.append(ch * 2)
    return t


def cube_to_rich(render_str: str) -> Text:
    """Convert a CubeGame.render() string to a coloured cross-layout rich Text.

    Input format (one face per line):  "U UUU / UUU / UUU"
    Output: unfolded cross:
              [U]
         [L]  [F]  [R]  [B]
              [D]
    """
    # Parse faces
    faces: dict[str, list[list[str]]] = {}
    for line in render_str.strip().split("\n"):
        stripped = line.strip()
        if not stripped or " " not in stripped:
            continue
        name, rest = stripped.split(" ", 1)
        rows = rest.split(" / ")
        faces[name] = [list(row) for row in rows]

    n = len(faces.get("U", [[]])[0])  # size (2 or 3)
    indent = " " * (n * len(_CELL) + 1)  # offset for top/bottom faces

    t = Text()

    def append_row(row_cells: list[str]) -> None:
        for ch in row_cells:
            color = _CUBE_COLORS.get(ch, "white")
            t.append(_CELL, style=f"bold {color}")

    # Top face (U)
    for row in faces.get("U", []):
        t.append(indent)
        append_row(row)
        t.append("\n")

    t.append("\n")

    # Middle band: L F R B
    n_rows = len(faces.get("F", [[]]))
    for r in range(n_rows):
        for face in ("L", "F", "R", "B"):
            row = faces.get(face, [[]])[r] if r < len(faces.get(face, [])) else []
            append_row(row)
            t.append(" ")
        t.append("\n")

    t.append("\n")

    # Bottom face (D)
    for row in faces.get("D", []):
        t.append(indent)
        append_row(row)
        t.append("\n")

    return t


# ---------------------------------------------------------------------------
# Human-readable action formatting
# ---------------------------------------------------------------------------


def format_sokoban_moves(moves_str: str) -> str:
    """'RRUL' -> '右×2 上×1 左×1' (consecutive same-direction steps merged)."""
    dirs = {"U": "上", "D": "下", "L": "左", "R": "右"}
    runs: list[list] = []
    for c in moves_str.upper():
        if c not in dirs:
            continue
        if runs and runs[-1][0] == c:
            runs[-1][1] += 1
        else:
            runs.append([c, 1])
    parts = []
    for c, n in runs:
        parts.append(f"{dirs[c]}×{n}" if n > 1 else dirs[c])
    return " ".join(parts) if parts else moves_str


def format_cube_moves(moves_str: str) -> str:
    '''"R U R' U2" -> "右顺90° 顶顺90° 右逆90° 顶180°"'''
    names = {"U": "顶", "D": "底", "F": "前", "B": "后", "L": "左", "R": "右"}
    out = []
    for tok in moves_str.split():
        face = tok[0].upper()
        if face not in names:
            out.append(tok)
            continue
        suffix = tok[1:]
        if suffix == "2":
            desc = "180°"
        elif suffix in ("'", "’"):
            desc = "逆90°"
        else:
            desc = "顺90°"
        out.append(f"{names[face]}{desc}")
    return " ".join(out)


# ---------------------------------------------------------------------------
# Token / summary formatting
# ---------------------------------------------------------------------------


def _fmt_k(n: int) -> str:
    """Format a token count as e.g. '12.3k' or '999'."""
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def print_summary_ascii(summary: dict) -> None:
    """Print a run summary dict as a readable ASCII table to stdout."""
    module = summary.get("module", "?")
    model = summary.get("model", "?")
    started = summary.get("started_at", "?")
    status = summary.get("status", "?")
    levels = summary.get("levels", [])
    totals = summary.get("totals", {})

    id_w = max(8, max((len(lv.get("level_id", "")) for lv in levels), default=8))
    bar = "=" * (id_w + 46)

    print()
    print(bar)
    print(f"  {module.upper()}  |  model: {model}  |  {started}  |  {status}")
    print(bar)
    print(f"  {'#':>3}  {'Level':<{id_w}}  {'Pass':^4}  {'Turns':>5}  {'In':>7}  {'Out':>7}  {'Time':>7}")
    print("-" * (id_w + 46))
    for i, lv in enumerate(levels, 1):
        passed = lv.get("passed")
        sym = "OK" if passed else ("X" if passed is False else ".")
        level_id = lv.get("level_id", "?")
        turns = len(lv.get("turns", []))
        in_tok = _fmt_k(lv.get("input_tokens", 0))
        out_tok = _fmt_k(lv.get("output_tokens", 0))
        ms = lv.get("duration_ms")
        time_s = f"{ms / 1000:.1f}s" if ms else "-"
        print(f"  {i:>3}  {level_id:<{id_w}}  {sym:^4}  {turns:>5}  {in_tok:>7}  {out_tok:>7}  {time_s:>7}")
    print("-" * (id_w + 46))
    passed_n = totals.get("passed", 0)
    total_n = totals.get("total", 0)
    total_in = _fmt_k(totals.get("input_tokens", 0))
    total_out = _fmt_k(totals.get("output_tokens", 0))
    print(f"  TOTAL  {passed_n}/{total_n} passed  |  tokens: {total_in} in / {total_out} out")
    print(bar)


# ---------------------------------------------------------------------------
# Width-aware line fitting (CJK-aware via cell_len)
# ---------------------------------------------------------------------------


def _wrap2(text: str, cols: int) -> tuple[str, str]:
    """Split text into at most 2 display lines of <= cols columns each."""
    lines: list[list[str]] = [[]]
    used = 0
    for ch in text:
        wch = cell_len(ch)
        if used + wch > cols:
            if len(lines) >= 2:
                break
            lines.append([])
            used = 0
        lines[-1].append(ch)
        used += wch
    l1 = "".join(lines[0])
    l2 = "".join(lines[1]) if len(lines) > 1 else ""
    return l1, l2


def _fit_head(text: str, cols: int) -> tuple[str, str, bool]:
    """Keep the head of text (up to 2 lines); returns (line1, line2, truncated)."""
    budget = 2 * cols
    taken: list[str] = []
    used = 0
    for ch in text:
        wch = cell_len(ch)
        if used + wch > budget:
            break
        taken.append(ch)
        used += wch
    s = "".join(taken)
    l1, l2 = _wrap2(s, cols)
    return l1, l2, len(s) < len(text)


def _fit_tail(text: str, cols: int) -> tuple[str, str, bool]:
    """Keep the tail of text (up to 2 lines); returns (line1, line2, truncated)."""
    budget = 2 * cols
    acc: list[str] = []
    used = 0
    for ch in reversed(text):
        wch = cell_len(ch)
        if used + wch > budget:
            break
        acc.append(ch)
        used += wch
    s = "".join(reversed(acc))
    l1, l2 = _wrap2(s, cols)
    return l1, l2, s != text


# ---------------------------------------------------------------------------
# Win / Lose banner (block letters)
# ---------------------------------------------------------------------------

_FONT: dict[str, list[str]] = {
    "W": ["█   █", "█   █", "█ █ █", "██ ██", "█   █"],
    "I": ["█████", "  █  ", "  █  ", "  █  ", "█████"],
    "N": ["█   █", "██  █", "█ █ █", "█  ██", "█   █"],
    "L": ["█    ", "█    ", "█    ", "█    ", "█████"],
    "O": [" ███ ", "█   █", "█   █", "█   █", " ███ "],
    "S": [" ████", "█    ", " ███ ", "    █", "████ "],
    "E": ["█████", "█    ", "████ ", "█    ", "█████"],
}


def win_lose_banner(win: bool) -> Panel:
    word = "WIN" if win else "LOSE"
    rows = ["  ".join(_FONT[ch][i] for ch in word) for i in range(5)]
    color = "bold green" if win else "bold red"
    return Panel(Text("\n".join(rows), style=color), border_style=color, padding=(1, 2))


# ---------------------------------------------------------------------------
# TUI class
# ---------------------------------------------------------------------------


class TUI:
    def __init__(self) -> None:
        self._console = Console()
        self._game: Any = "(waiting for game state...)"
        self._query_raw = "(waiting...)"
        self._resp_raw = ""
        self._out_status: list[str] = []
        self._actions: list[str] = []  # last N human-readable actions
        self._progress: list[str] = ["", ""]
        self._turn: int = 0
        self._game_module: str = ""
        self._game_run: int = 0
        self._game_win: int = 0
        self._game_max: int = 0
        self._live: Live | None = None
        self._run_start: float | None = None
        self._level_start: float | None = None
        self._current_level: str = ""
        self._total_in_tokens: int = 0
        self._total_out_tokens: int = 0
        self._stream_in_tokens: int = 0   # absolute counts for current ongoing call
        self._stream_out_tokens: int = 0
        # Decoupled frame playback: game logic enqueues frames, a worker shows them.
        self._lock = threading.RLock()
        self._frames: queue.Queue = queue.Queue()
        self._banner: Panel | None = None
        self._stop = threading.Event()
        self._anim_thread: threading.Thread | None = None
        self._last_shown: float = 0.0
        self._last_hold: float = 0.0

    @property
    def width(self) -> int:
        return self._console.size.width

    @property
    def height(self) -> int:
        return self._console.size.height

    # -- render ----------------------------------------------------------

    def _render(self) -> Layout:
        with self._lock:
            game_body = self._game
            actions = list(self._actions[-3:])
            banner = self._banner
            game_title = self._game_title()
            output_lines = self._output_lines()
            tok_line = f"Tokens: {_fmt_k(self._total_in_tokens + self._stream_in_tokens)} in / {_fmt_k(self._total_out_tokens + self._stream_out_tokens)} out"
            progress_lines = list(self._progress) + [tok_line]
            progress_title = self._progress_title()

        layout = Layout()
        layout.split_column(
            Layout(name="game"),
            Layout(name="llm", size=9),
            Layout(name="progress", size=5),
        )
        if actions:
            footer = Text("\n".join(actions), style="bold cyan")
            game_body = Group(game_body, Text(""), footer)
        if banner is not None:
            grid = Table.grid(padding=(0, 3))
            grid.add_row(game_body, banner)
            game_body = grid
        layout["game"].update(Panel(game_body, title=game_title))
        layout["llm"].update(Panel(Text("\n".join(output_lines)), title="Output"))
        layout["progress"].update(Panel(Text("\n".join(progress_lines)), title=progress_title))
        return layout

    def _out_cols(self) -> int:
        # panel border (2) + "发: " prefix (4 display cols)
        return max(24, self._console.size.width - 6 - 4)

    def _output_lines(self) -> list[str]:
        cols = self._out_cols()
        q1, q2, qcut = _fit_head(self._query_raw, cols)
        r1, r2, rcut = _fit_tail(self._resp_raw, cols)
        if qcut:
            if q2:
                # Trim trailing char(s) if needed so the ellipsis fits within cols
                while q2 and cell_len(q2) + cell_len("…") > cols:
                    q2 = q2[:-1]
                q2 = q2 + "…"
            else:
                q2 = "…"
        lines = [
            "发: " + q1,
            "    " + q2,
        ]
        if rcut:
            r1 = "…" + r1
        lines += [
            "收: " + (r1 if self._resp_raw else ""),
            "    " + (r2 if self._resp_raw else ""),
        ]
        lines += self._out_status[:2]
        while len(lines) < 6:
            lines.append("")
        return lines[:6]

    def _game_title(self) -> str:
        if self._game_module:
            name = self._game_module.replace("_", " ").title()
            stats = f"run {self._game_run} : win {self._game_win} : max {self._game_max}"
            turn = f"  —  Turn {self._turn}" if self._turn else ""
            return f"Game: {name} ( {stats} ){turn}"
        return f"Game  —  Turn {self._turn}" if self._turn else "Game"

    def _progress_title(self) -> str:
        now = time.time()
        parts = ["Progress"]
        if self._level_start is not None:
            s = int(now - self._level_start)
            parts.append(f"本题 {s // 60}:{s % 60:02d}")
        if self._run_start is not None:
            s = int(now - self._run_start)
            parts.append(f"总计 {s // 60}:{s % 60:02d}")
        return "  —  ".join(parts)

    def __enter__(self) -> "TUI":
        self._live = Live(
            console=self._console,
            screen=True,
            refresh_per_second=8,
            get_renderable=self._render,
        )
        self._live.__enter__()
        self._stop.clear()
        self._anim_thread = threading.Thread(target=self._play_loop, daemon=True)
        self._anim_thread.start()
        return self

    def __exit__(self, *args) -> None:
        self._stop.set()
        if self._anim_thread is not None and self._anim_thread.is_alive():
            self._anim_thread.join(timeout=1.0)
        if self._live:
            self._live.__exit__(*args)
            self._live = None

    def _refresh(self) -> None:
        live = self._live
        if live and not self._stop.is_set():
            live.refresh()

    # -- update API -------------------------------------------------------

    def update_game(self, renderable: Any) -> None:
        """Accept str, rich Text, or any Rich renderable."""
        with self._lock:
            self._game = renderable
        self._refresh()

    # -- frame playback (decoupled from game logic) -------------------------

    def _play_loop(self) -> None:
        while not self._stop.is_set():
            try:
                renderable, action, hold = self._frames.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                with self._lock:
                    wait = self._last_shown + self._last_hold - time.time()
                if wait > 0 and self._stop.wait(wait):
                    return
                with self._lock:
                    self._game = renderable
                    if action:
                        self._actions = (self._actions + [action])[-3:]
                    self._last_shown = time.time()
                    self._last_hold = hold
                self._refresh()
            finally:
                self._frames.task_done()

    def start_level(self, renderable: Any, hold: float = 2.0) -> None:
        """Show the opening frame at once; clear banner and action log."""
        with self._lock:
            self._banner = None
            self._actions = []
            self._game = renderable
            self._last_shown = time.time()
            self._last_hold = hold
        self._refresh()

    def enqueue_frame(self, renderable: Any, action: str | None = None, hold: float = 2.0) -> None:
        """Queue a frame; each frame stays on screen for `hold` seconds before the next."""
        self._frames.put((renderable, action, hold))

    def finish_level(self, win: bool, hold: float = 5.0) -> None:
        """Wait until all queued frames are played, show Win/Lose, then hold."""
        while self._frames.unfinished_tasks and not self._stop.is_set():
            time.sleep(0.05)
        with self._lock:
            self._banner = win_lose_banner(win)
        self._refresh()
        self._stop.wait(hold)

    def push_action(self, desc: str) -> None:
        """Record a human-readable action; last 3 show under the game board."""
        with self._lock:
            self._actions.append(desc)
            if len(self._actions) > 3:
                self._actions = self._actions[-3:]
        self._refresh()

    def begin_query(self, query: str, *status_lines: str) -> None:
        """Show the outgoing query and reset the response area to waiting."""
        with self._lock:
            self._query_raw = query
            self._resp_raw = ""
            self._out_status = list(status_lines)
        self._refresh()

    def stream_response(self, text: str) -> None:
        """Update the streaming response area; display follows at auto-refresh rate."""
        with self._lock:
            self._resp_raw = text

    def update_output(self, query: str, response: str = "", *status_lines: str) -> None:
        """Set the whole output area at once (post-turn summary display)."""
        with self._lock:
            self._query_raw = query
            self._resp_raw = response
            self._out_status = list(status_lines)
        self._refresh()

    def update_progress(
        self,
        module: str,
        model: str,
        level: str,
        idx: int,
        total: int,
        turn: int = 0,
        wins: int | None = None,
    ) -> None:
        now = time.time()
        with self._lock:
            if self._run_start is None:
                self._run_start = now
            if level != self._current_level:
                self._level_start = now
                self._current_level = level
            self._game_module = module
            self._game_run = idx
            self._game_max = total
            if wins is not None:
                self._game_win = wins
            self._progress = [
                f"Module: {module}  Model: {model}",
                f"Level: {level} [{idx}/{total}]  Turn: {turn}",
            ]
            self._turn = turn
        self._refresh()

    def stream_token_counts(self, in_tokens: int, out_tokens: int) -> None:
        """Update real-time token counts; display follows at auto-refresh rate."""
        with self._lock:
            self._stream_in_tokens = in_tokens
            self._stream_out_tokens = out_tokens

    def update_tokens(self, in_tokens: int, out_tokens: int) -> None:
        """Accumulate token counts and refresh the progress panel."""
        with self._lock:
            self._stream_in_tokens = 0
            self._stream_out_tokens = 0
            self._total_in_tokens += in_tokens
            self._total_out_tokens += out_tokens
        self._refresh()
