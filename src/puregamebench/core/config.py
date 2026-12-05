"""Config loading and model selection helpers for PureGameBenchmark."""
from __future__ import annotations

import copy
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import re

import yaml

from puregamebench.core.paths import resolve_paths

logger = logging.getLogger(__name__)

_ENV_VAR_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

EFFORT_LEVELS: tuple[str, ...] = ("minimal", "low", "medium", "high", "xhigh", "max")
THINKING_PROFILES: tuple[str, ...] = ("none", *EFFORT_LEVELS)


def normalize_thinking_profile(
    thinking: object = None,
    effort: object = None,
    *,
    source: str | Path = "config",
) -> str:
    """Resolve optional ``thinking`` + ``effort`` fields into a canonical thinking profile."""
    norm_effort: str | None = None
    if effort is not None:
        if isinstance(effort, bool) or not isinstance(effort, str):
            raise ValueError(
                f"Invalid effort in {source!r}: expected one of {EFFORT_LEVELS}, got {effort!r}"
            )
        norm_effort = effort.strip().lower()
        if norm_effort not in EFFORT_LEVELS:
            raise ValueError(
                f"Invalid effort in {source!r}: expected one of {EFFORT_LEVELS}, got {effort!r}"
            )

    if thinking is None:
        return norm_effort or "max"
    if isinstance(thinking, bool):
        if not thinking:
            if norm_effort is not None:
                raise ValueError(
                    f"Conflicting thinking=false and effort={norm_effort!r} in {source!r}."
                )
            return "none"
        return norm_effort or "max"
    if not isinstance(thinking, str):
        raise ValueError(
            f"Invalid thinking in {source!r}: expected one of {THINKING_PROFILES}, got {thinking!r}"
        )
    norm_thinking = thinking.strip().lower()
    if norm_thinking not in THINKING_PROFILES:
        raise ValueError(
            f"Invalid thinking in {source!r}: expected one of {THINKING_PROFILES}, got {thinking!r}"
        )
    if norm_effort is not None:
        if norm_thinking == "none":
            raise ValueError(
                f"Conflicting thinking='none' and effort={norm_effort!r} in {source!r}."
            )
        if norm_thinking != norm_effort:
            raise ValueError(
                f"Conflicting thinking={norm_thinking!r} and effort={norm_effort!r} in {source!r}."
            )
        return norm_effort
    return norm_thinking


def sanitize_filename(name: str) -> str:
    """Convert an arbitrary identifier (e.g. 'org/model:latest') into a safe path segment."""
    cleaned = _SAFE_FILENAME_RE.sub("_", str(name).strip()).strip("._")
    return cleaned or "unnamed"


@dataclass
class ModelConfig:
    """Configuration for a single LLM endpoint and reasoning profile."""

    llm_model: str
    llm_base_url: str
    llm_auth_token: str
    llm_type: str  # "openai_completion" | "anthropic_message" | "openai_response"
    thinking: str = "max"  # "none" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max"
    max_output_tokens: int | None = None
    max_context_tokens: int | None = None


def parse_module_mode(s: str | None) -> dict[str, str]:
    """Parse colon-separated key:value pairs into a dict."""
    if not s:
        return {}
    parts = s.split(":")
    if len(parts) % 2 != 0:
        raise ValueError(
            f"--module_mode must be colon-separated key:value pairs, got: {s!r}\n"
            "Example: mode:3:level:2x01,2x03"
        )
    return dict(zip(parts[0::2], parts[1::2]))


def _resolve_auth_token(raw: str | None) -> str:
    """Resolve an auth token from an environment variable if applicable.

    Supports ``${ENV_VAR}`` syntax (resolved via ``os.environ``; warns and
    returns ``""`` if unset) as well as bare environment variable names
    present in ``os.environ`` (otherwise returned as-is for literal keys).
    """
    if raw is None:
        return ""
    value = str(raw).strip()
    if not value:
        return ""
    m = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", value)
    if m:
        var_name = m.group(1)
        if var_name not in os.environ:
            logger.warning(
                "Environment variable %s referenced in config is not set.", var_name
            )
            return ""
        return os.environ[var_name]
    if _ENV_VAR_RE.fullmatch(value) and value in os.environ:
        return os.environ[value]
    return value


def _parse_optional_positive_int(
    raw: object, field_name: str, path: str | Path
) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        raise ValueError(
            f"Invalid {field_name} in {path!r}: expected positive integer, got {raw!r}"
        )
    return raw


def load_models(path: str | Path | None = None) -> list[ModelConfig]:
    """Read a YAML file of model entries and return a list of ModelConfig."""
    cfg_path = Path(path) if path is not None else resolve_paths().config_path
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    if data is None:
        return []
    if not isinstance(data, list):
        raise ValueError(
            f"Config file {cfg_path!r} must contain a YAML list of model entries."
        )
    models: list[ModelConfig] = []
    for entry in data:
        if not isinstance(entry, dict):
            raise ValueError(
                f"Invalid model entry in {cfg_path!r}: expected mapping, got {type(entry).__name__}"
            )
        models.append(
            ModelConfig(
                llm_model=entry["llm_model"],
                llm_base_url=entry["llm_base_url"],
                llm_auth_token=_resolve_auth_token(entry.get("llm_auth_token")),
                llm_type=entry["llm_type"],
                thinking=normalize_thinking_profile(
                    entry.get("thinking"), entry.get("effort"), source=cfg_path
                ),
                max_output_tokens=_parse_optional_positive_int(
                    entry.get("max_output_tokens"), "max_output_tokens", cfg_path
                ),
                max_context_tokens=_parse_optional_positive_int(
                    entry.get("max_context_tokens"), "max_context_tokens", cfg_path
                ),
            )
        )
    return models


def filter_models(
    all_models: list[ModelConfig], requested: list[str]
) -> list[ModelConfig]:
    """Return the subset of configs to run, respecting comma-separated llm_model entries."""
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
    return [cfg for cfg in all_models if "," not in cfg.llm_model]
