"""Per-level JSONL trajectory writer.

Each test run writes one file per level:
  cli/logs/<timestamp>_<module>_<model>/<level_id>.jsonl

Each line is one LLM turn:
  {"turn": N, "request": {"messages": [...], "tools": [...]},
   "response": {"tool_calls": [...], "stop_reason": "...",
                "input_tokens": N, "output_tokens": N}}
"""
from __future__ import annotations

import json
from pathlib import Path

from cli.common.llm_client import ChatResponse


class TrajectoryWriter:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._f = path.open("w", encoding="utf-8")
        self._turn = 0

    def log_turn(self, messages: list[dict], tools: list[dict], resp: ChatResponse) -> None:
        self._turn += 1
        self._f.write(json.dumps({
            "turn": self._turn,
            "request": {"messages": messages, "tools": tools},
            "response": {
                "tool_calls": [
                    {"id": t.id, "name": t.name, "input": t.input}
                    for t in resp.tool_calls
                ],
                "text": resp.text,
                "stop_reason": resp.stop_reason,
                "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens,
            },
        }, ensure_ascii=False) + "\n")
        self._f.flush()

    def close(self) -> None:
        self._f.close()

    def __enter__(self) -> "TrajectoryWriter":
        return self

    def __exit__(self, *_) -> None:
        self.close()
