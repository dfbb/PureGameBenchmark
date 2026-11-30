"""Config loading for LLM model definitions."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re

import yaml


@dataclass
class ModelConfig:
    llm_model: str
    llm_base_url: str
    llm_auth_token: str
    llm_type: str  # "openai_completion" | "anthropic_message" | "openai_response"
    thinking: str = "none"  # "none" | "max"
    max_output_tokens: int | None = None  # None = use llm_client default per provider


def parse_module_mode(s: str | None) -> dict[str, str]:
    """Parse colon-separated key:value pairs into a dict.

    Examples::

        parse_module_mode("mode:3:level:2x01,2x03")
        # -> {"mode": "3", "level": "2x01,2x03"}

        parse_module_mode("level:all")  # -> {"level": "all"}
        parse_module_mode(None)         # -> {}

    Rules:
    - Tokens must be an even number (strict pairs).
    - Values may contain commas (comma separation is handled by callers).
    - ``level:all`` or absent/empty ``level`` → caller treats as "all defaults".
    """
    if not s:
        return {}
    parts = s.split(":")
    if len(parts) % 2 != 0:
        raise ValueError(
            f"--module_mode must be colon-separated key:value pairs, got: {s!r}\n"
            "Example: mode:3:level:2x01,2x03"
        )
    return dict(zip(parts[0::2], parts[1::2]))


def _resolve_auth_token(raw: str) -> str:
    """Resolve an auth token from an environment variable if applicable.

    Supports ``${ENV_VAR}`` syntax (resolved via ``os.environ``; returns ``""``
    if unset) as well as bare environment variable names present in
    ``os.environ`` (otherwise returned as-is for literal keys).
    """
    value = str(raw).strip()
    m = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", value)
    if m:
        return os.environ.get(m.group(1), "")
    return os.environ.get(value, value)


def load_models(path: str = "cli/config.yaml") -> list[ModelConfig]:
    """Read a YAML file of model entries and return a list of ModelConfig."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    models: list[ModelConfig] = []
    for entry in data:
        models.append(
            ModelConfig(
                llm_model=entry["llm_model"],
                llm_base_url=entry["llm_base_url"],
                llm_auth_token=_resolve_auth_token(entry["llm_auth_token"]),
                llm_type=entry["llm_type"],
                thinking=entry.get("thinking", "none"),
                max_output_tokens=entry.get("max_output_tokens", None),
            )
        )
    return models


def filter_models(all_models: list[ModelConfig], requested: list[str]) -> list[ModelConfig]:
    """Return the subset of configs to run, respecting comma-separated llm_model entries.

    - requested non-empty: for each name, find the first entry whose llm_model
      (comma-split) contains it, return a copy with llm_model set to that name.
      Unrecognised names exit with an error (edit config.yaml to add the model).
    - requested empty (run all): only return single-model entries; comma-separated
      entries are skipped because there is no model name to use.
    """
    import copy

    if requested:
        result: list[ModelConfig] = []
        for name in requested:
            for cfg in all_models:
                names = [n.strip() for n in cfg.llm_model.split(",")]
                if name in names:
                    new_cfg = copy.copy(cfg)
                    new_cfg.llm_model = name
                    result.append(new_cfg)
                    break
            else:
                raise SystemExit(
                    f"Error: model not found: {name!r}. "
                    "Please edit config.yaml to add the new model."
                )
        return result
    else:
        return [cfg for cfg in all_models if "," not in cfg.llm_model]
