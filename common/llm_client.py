"""LLM client wrapper supporting anthropic_message, openai_completion, openai_response.

Message format convention
--------------------------
Test runners build conversation history using Anthropic-style content blocks:
  - assistant turns: content = [{"type": "tool_use", "id", "name", "input"}, ...]
  - user tool results: content = [{"type": "tool_result", "tool_use_id", "content"}, ...]

The two conversion functions (_convert_messages_to_openai_chat and
_convert_messages_to_openai_response) translate these to the respective OpenAI
flat formats.  Messages that already carry a top-level "tool_calls" key are in
genuine OpenAI format and pass through unchanged.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import logging
from dataclasses import dataclass
from urllib.parse import urlparse

try:
    import anthropic
except ImportError:  # pragma: no cover - optional dependency at import time
    anthropic = None  # type: ignore[assignment]

try:
    import openai
except ImportError:  # pragma: no cover - optional dependency at import time
    openai = None  # type: ignore[assignment]

from common.config import ModelConfig

logger = logging.getLogger(__name__)


def _default_max_tokens(model: str) -> int:
    """Return the maximum output tokens for each provider's current model family.

    Config-level max_output_tokens always overrides this.
    Scope: latest models only (no legacy/early versions).

      anthropic / claude   → 131072   (128K ceiling)
      deepseek-*           → 393216   (all current DeepSeek models, incl. flash-4.1)
      kimi-* / moonshot-*  → 131072   (kimi-k3.1-pro max_completion_tokens default)
      glm-5*               → 131072   (GLM-5.3+ ceiling 128K)
      gpt-6*               → 131072   (GPT-6.2 astra/sol ceiling 128K)
      gemini-4-*           → 65536    (Gemini 4 argon/carbon/neon/hydrogen synchronous cap)
      fallback             → 32768
    """
    m = model.lower()
    if m.startswith("claude") or m.startswith("anthropic"):
        return 131072
    if "deepseek" in m:
        return 393216
    if m.startswith("kimi") or m.startswith("moonshot"):
        return 131072
    if m.startswith("glm-5"):
        return 131072
    if m.startswith("gpt-6"):
        return 131072
    if m.startswith("gemini-4"):
        return 65536
    return 32768


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict  # always a parsed dict, never a raw JSON string


@dataclass
class ChatResponse:
    tool_calls: list[ToolCall]
    stop_reason: str  # "tool_use" | "end_turn" | "max_tokens"
    input_tokens: int
    output_tokens: int
    text: str = ""  # model's plain-text reply (may be empty for pure tool-use turns)


def _openai_base_url(url: str) -> str:
    """Normalise a base URL for the OpenAI SDK.

    Appends ``/v1`` only when the URL has no explicit path (e.g.
    ``https://api.deepseek.com/`` -> ``https://api.deepseek.com/v1``),
    preserving custom versioned paths such as ``/v4`` or ``/v1beta/openai``.
    """
    cleaned = url.rstrip("/")
    parsed = urlparse(cleaned)
    if not parsed.path or parsed.path == "/":
        return cleaned + "/v1"
    return cleaned


def _parse_tool_arguments(raw: object) -> dict:
    """Safely parse tool call arguments into a dict."""
    if isinstance(raw, dict):
        return raw
    if not raw or not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError as exc:
        logger.warning("Failed to parse tool call arguments JSON: %s", exc)
        return {}


def _to_anthropic_tools(tools: list[dict]) -> list[dict]:
    return [
        {"name": t["name"], "description": t.get("description", ""), "input_schema": t["parameters"]}
        for t in tools
    ]


def _to_openai_tools(tools: list[dict]) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t["parameters"],
            },
        }
        for t in tools
    ]


def _to_openai_response_tools(tools: list[dict]) -> list[dict]:
    """Flat tool format required by the OpenAI Responses API."""
    return [
        {
            "type": "function",
            "name": t["name"],
            "description": t.get("description", ""),
            "parameters": t["parameters"],
        }
        for t in tools
    ]


def _convert_messages_to_openai_chat(messages: list[dict]) -> list[dict]:
    """Convert Anthropic-style messages to OpenAI chat completions format.

    The test runners build messages with Anthropic content blocks:
    - assistant: [{"type": "tool_use", "id", "name", "input"}]
    - user tool results: [{"type": "tool_result", "tool_use_id", "content"}]

    The OpenAI chat completions API instead expects:
    - assistant: {"content": ..., "tool_calls": [{"id", "type": "function", "function": {...}}]}
    - tool results: {"role": "tool", "tool_call_id": ..., "content": ...}
    """
    converted: list[dict] = []
    for m in messages:
        # Already in OpenAI format (top-level tool_calls) — pass through unchanged.
        if "tool_calls" in m:
            converted.append(m)
            continue
        role = m["role"]
        content = m.get("content")

        if isinstance(content, str) or content is None:
            converted.append({"role": role, "content": content})
            continue

        if not isinstance(content, list):
            converted.append({"role": role, "content": str(content)})
            continue

        if role == "user":
            tool_results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]
            if tool_results:
                for tr in tool_results:
                    converted.append(
                        {
                            "role": "tool",
                            "tool_call_id": tr["tool_use_id"],
                            "content": tr["content"],
                        }
                    )
                text_parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
                if text_parts:
                    converted.append({"role": "user", "content": "".join(text_parts)})
            else:
                text = "".join(
                    b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
                )
                converted.append({"role": "user", "content": text})
        elif role == "assistant":
            tool_uses = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
            text_parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
            if tool_uses:
                converted.append(
                    {
                        "role": "assistant",
                        "content": "".join(text_parts) or None,
                        "tool_calls": [
                            {
                                "id": tu["id"],
                                "type": "function",
                                "function": {
                                    "name": tu["name"],
                                    "arguments": json.dumps(tu["input"], ensure_ascii=False),
                                },
                            }
                            for tu in tool_uses
                        ],
                    }
                )
            else:
                converted.append({"role": "assistant", "content": "".join(text_parts) or None})
        else:
            converted.append({"role": role, "content": str(content) if content else ""})

    return converted


def _convert_messages_to_openai_response(messages: list[dict]) -> list[dict]:
    """Convert Anthropic-style messages to OpenAI Responses API format.

    The Responses API uses function_call / function_call_output items
    instead of chat completions tool_calls / tool role messages.
    """
    converted: list[dict] = []
    for m in messages:
        # Already in OpenAI format (top-level tool_calls) — pass through unchanged.
        if "tool_calls" in m:
            converted.append(m)
            continue
        role = m["role"]
        content = m.get("content")

        if isinstance(content, str) or content is None:
            converted.append({"role": role, "content": content or ""})
            continue

        if not isinstance(content, list):
            converted.append({"role": role, "content": str(content)})
            continue

        if role == "user":
            tool_results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]
            if tool_results:
                for tr in tool_results:
                    converted.append(
                        {
                            "type": "function_call_output",
                            "call_id": tr["tool_use_id"],
                            "output": tr["content"],
                        }
                    )
                text_parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
                if text_parts:
                    converted.append({"role": "user", "content": "".join(text_parts)})
            else:
                text = "".join(
                    b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
                )
                converted.append({"role": "user", "content": text})
        elif role == "assistant":
            text_parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
            tool_uses = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
            if text_parts:
                converted.append({"role": "assistant", "content": "".join(text_parts)})
            for tu in tool_uses:
                converted.append(
                    {
                        "type": "function_call",
                        "call_id": tu["id"],
                        "name": tu["name"],
                        "arguments": json.dumps(tu["input"], ensure_ascii=False),
                    }
                )
        else:
            converted.append({"role": role, "content": str(content) if content else ""})

    return converted


class LLMClient:
    def __init__(self, config: ModelConfig) -> None:
        self.config = config
        if config.llm_type == "anthropic_message":
            if anthropic is None:
                raise ImportError("anthropic package is required for llm_type='anthropic_message'")
            self._client = anthropic.Anthropic(
                base_url=config.llm_base_url,
                api_key=config.llm_auth_token,
            )
        else:
            if openai is None:
                raise ImportError(f"openai package is required for llm_type={config.llm_type!r}")
            self._client = openai.OpenAI(
                base_url=_openai_base_url(config.llm_base_url),
                api_key=config.llm_auth_token,
            )

    def chat(
        self,
        messages: list[dict],
        tools: list[dict],
        max_tokens: int | None = None,
        on_token: "Callable[[str], None] | None" = None,
        on_token_counts: "Callable[[int, int], None] | None" = None,
    ) -> ChatResponse:
        # Priority: config-level override → caller arg → model-specific default.
        effective = self.config.max_output_tokens or max_tokens or _default_max_tokens(self.config.llm_model)
        if self.config.llm_type == "anthropic_message":
            return self._chat_anthropic(messages, tools, effective, on_token=on_token, on_token_counts=on_token_counts)
        elif self.config.llm_type == "openai_completion":
            return self._chat_openai_completion(messages, tools, effective, on_token=on_token, on_token_counts=on_token_counts)
        elif self.config.llm_type == "openai_response":
            return self._chat_openai_response(messages, tools, effective, on_token=on_token, on_token_counts=on_token_counts)
        else:
            raise ValueError(f"Unknown llm_type: {self.config.llm_type}")

    # ------------------------------------------------------------------
    # Anthropic branch
    # ------------------------------------------------------------------

    def _chat_anthropic(
        self,
        messages: list[dict],
        tools: list[dict],
        max_tokens: int,
        on_token: "Callable[[str], None] | None" = None,
        on_token_counts: "Callable[[int, int], None] | None" = None,
    ) -> ChatResponse:
        # Extract system messages; anthropic SDK takes them as a single separate param.
        system_parts: list[str] = []
        filtered = []
        for m in messages:
            if m["role"] == "system":
                if isinstance(m.get("content"), str) and m["content"]:
                    system_parts.append(m["content"])
            else:
                filtered.append(m)
        system = "\n\n".join(system_parts)

        kwargs: dict = dict(
            model=self.config.llm_model,
            messages=filtered,
            tools=_to_anthropic_tools(tools),
            max_tokens=max_tokens,
        )
        if system:
            kwargs["system"] = system

        if self.config.thinking == "max":
            kwargs["thinking"] = {"type": "adaptive"}
            kwargs["betas"] = ["interleaved-thinking-2025-05-14"]

        # Anthropic requires streaming for all requests on modern models (Opus 5.5+).
        # Always stream; use a no-op callback when the caller has no token handler.
        effective_on_token = on_token if on_token is not None else (lambda _: None)
        return self._stream_anthropic(kwargs, effective_on_token, on_token_counts=on_token_counts)

    def _stream_anthropic(
        self, kwargs: dict, on_token: "Callable[[str], None]",
        on_token_counts: "Callable[[int, int], None] | None" = None,
    ) -> ChatResponse:
        """Stream an Anthropic response, forwarding text and thinking tokens.

        Uses messages.create(stream=True) to get a raw event stream and
        reassembles tool_use blocks from content_block deltas.
        """
        use_beta = "betas" in kwargs
        bad_req_err = getattr(anthropic, "BadRequestError", Exception)
        try:
            if use_beta:
                raw = self._client.beta.messages.create(**kwargs, stream=True)
            else:
                raw = self._client.messages.create(**kwargs, stream=True)
        except bad_req_err as exc:
            if not use_beta:
                raise
            logger.warning("Thinking not supported for %s, retrying without: %s", self.config.llm_model, exc)
            kwargs.pop("thinking", None)
            kwargs.pop("betas", None)
            raw = self._client.messages.create(**kwargs, stream=True)

        full_text = ""
        tool_blocks: dict[int, dict] = {}  # index → {id, name, input_json}
        stop_reason = "end_turn"
        input_tokens = 0
        output_tokens = 0
        cur_idx: int | None = None

        for event in raw:
            etype = getattr(event, "type", "")
            if etype == "message_start":
                usage = getattr(getattr(event, "message", None), "usage", None)
                if usage:
                    input_tokens = getattr(usage, "input_tokens", 0) or 0
                    if on_token_counts:
                        on_token_counts(input_tokens, output_tokens)
            elif etype == "content_block_start":
                idx = getattr(event, "index", None)
                if idx is not None:
                    cur_idx = idx
                block = getattr(event, "content_block", None)
                if block and getattr(block, "type", None) == "tool_use" and cur_idx is not None:
                    tool_blocks[cur_idx] = {
                        "id": getattr(block, "id", ""),
                        "name": getattr(block, "name", ""),
                        "input_json": "",
                    }
            elif etype == "content_block_delta":
                delta = getattr(event, "delta", None)
                dtype = getattr(delta, "type", None) if delta else None
                if dtype == "text_delta":
                    tok = getattr(delta, "text", "") or ""
                    if tok:
                        full_text += tok
                        on_token(tok)
                elif dtype == "thinking_delta":
                    tok = getattr(delta, "thinking", "") or ""
                    if tok:
                        on_token(tok)
                elif dtype == "input_json_delta":
                    ev_idx = getattr(event, "index", None)
                    target_idx = ev_idx if ev_idx is not None else cur_idx
                    if target_idx is not None and target_idx in tool_blocks:
                        tool_blocks[target_idx]["input_json"] += getattr(delta, "partial_json", "") or ""
            elif etype == "message_delta":
                delta = getattr(event, "delta", None)
                if delta:
                    sr = getattr(delta, "stop_reason", None)
                    if sr:
                        stop_reason = sr
                usage = getattr(event, "usage", None)
                if usage:
                    output_tokens = getattr(usage, "output_tokens", 0) or 0
                    if on_token_counts:
                        on_token_counts(input_tokens, output_tokens)

        tool_calls: list[ToolCall] = []
        for idx in sorted(tool_blocks):
            tb = tool_blocks[idx]
            try:
                input_data = json.loads(tb["input_json"]) if tb["input_json"] else {}
            except json.JSONDecodeError:
                input_data = {}
            tool_calls.append(ToolCall(id=tb["id"], name=tb["name"], input=input_data))

        return ChatResponse(
            tool_calls=tool_calls,
            stop_reason=stop_reason or "end_turn",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            text=full_text,
        )

    # ------------------------------------------------------------------
    # OpenAI chat completions branch
    # ------------------------------------------------------------------

    def _chat_openai_completion(
        self, messages: list[dict], tools: list[dict], max_tokens: int | None,
        on_token: "Callable[[str], None] | None" = None,
        on_token_counts: "Callable[[int, int], None] | None" = None,
    ) -> ChatResponse:
        kwargs: dict = dict(
            model=self.config.llm_model,
            messages=_convert_messages_to_openai_chat(messages),
            tools=_to_openai_tools(tools),
        )
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if self.config.thinking == "max":
            kwargs["reasoning_effort"] = "max"

        if on_token is not None:
            return self._stream_openai_completion(kwargs, on_token, on_token_counts=on_token_counts)

        response = self._client.chat.completions.create(**kwargs)
        choice = response.choices[0]
        finish_map = {"tool_calls": "tool_use", "stop": "end_turn", "length": "max_tokens"}
        stop_reason = finish_map.get(choice.finish_reason, choice.finish_reason)

        tool_calls: list[ToolCall] = []
        if choice.message.tool_calls:
            for tc in choice.message.tool_calls:
                tool_calls.append(
                    ToolCall(
                        id=tc.id,
                        name=tc.function.name,
                        input=_parse_tool_arguments(tc.function.arguments),
                    )
                )
        usage = getattr(response, "usage", None)
        return ChatResponse(
            tool_calls=tool_calls,
            stop_reason=stop_reason,
            input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            output_tokens=getattr(usage, "completion_tokens", 0) or 0,
            text=choice.message.content or "",
        )

    def _stream_openai_completion(
        self, kwargs: dict, on_token: "Callable[[str], None]",
        on_token_counts: "Callable[[int, int], None] | None" = None,
    ) -> ChatResponse:
        full_text = ""
        raw_tcs: dict[int, dict] = {}  # index → {id, name, arguments}
        finish_reason = "end_turn"
        input_tokens = 0
        output_tokens = 0

        bad_req_err = getattr(openai, "BadRequestError", Exception)
        try:
            response = self._client.chat.completions.create(
                **kwargs,
                stream=True,
                stream_options={"include_usage": True},
            )
        except bad_req_err as exc:
            logger.debug("stream_options unsupported by endpoint, retrying without: %s", exc)
            response = self._client.chat.completions.create(**kwargs, stream=True)
        for chunk in response:
            if not chunk.choices:
                if hasattr(chunk, "usage") and chunk.usage:
                    input_tokens = getattr(chunk.usage, "prompt_tokens", 0) or 0
                    output_tokens = getattr(chunk.usage, "completion_tokens", 0) or 0
                    if on_token_counts:
                        on_token_counts(input_tokens, output_tokens)
                continue
            choice = chunk.choices[0]
            delta = choice.delta
            if delta.content:
                full_text += delta.content
                on_token(delta.content)
            # DeepSeek-R1 / reasoning models emit thinking via reasoning_content
            # before delta.content arrives; forward it so the TUI doesn't freeze.
            reasoning = getattr(delta, "reasoning_content", None)
            if reasoning:
                on_token(reasoning)
            if delta.tool_calls:
                for tc_d in delta.tool_calls:
                    idx = tc_d.index
                    if idx not in raw_tcs:
                        raw_tcs[idx] = {"id": "", "name": "", "arguments": ""}
                    if tc_d.id:
                        raw_tcs[idx]["id"] += tc_d.id
                    if tc_d.function:
                        if tc_d.function.name:
                            raw_tcs[idx]["name"] += tc_d.function.name
                        if tc_d.function.arguments:
                            raw_tcs[idx]["arguments"] += tc_d.function.arguments
            if choice.finish_reason:
                finish_map = {"tool_calls": "tool_use", "stop": "end_turn", "length": "max_tokens"}
                finish_reason = finish_map.get(choice.finish_reason, choice.finish_reason)
            if hasattr(chunk, "usage") and chunk.usage:
                input_tokens = getattr(chunk.usage, "prompt_tokens", 0) or 0
                output_tokens = getattr(chunk.usage, "completion_tokens", 0) or 0
                if on_token_counts:
                    on_token_counts(input_tokens, output_tokens)

        tool_calls: list[ToolCall] = []
        for idx in sorted(raw_tcs):
            tc = raw_tcs[idx]
            try:
                input_data = json.loads(tc["arguments"]) if tc["arguments"] else {}
            except json.JSONDecodeError:
                input_data = {}
            tool_calls.append(ToolCall(id=tc["id"], name=tc["name"], input=input_data))

        return ChatResponse(
            tool_calls=tool_calls,
            stop_reason=finish_reason,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            text=full_text,
        )

    # ------------------------------------------------------------------
    # OpenAI responses branch
    # ------------------------------------------------------------------

    def _chat_openai_response(
        self, messages: list[dict], tools: list[dict], max_tokens: int | None,
        on_token: "Callable[[str], None] | None" = None,
        on_token_counts: "Callable[[int, int], None] | None" = None,
    ) -> ChatResponse:
        kwargs: dict = dict(
            model=self.config.llm_model,
            input=_convert_messages_to_openai_response(messages),
            tools=_to_openai_response_tools(tools),
        )
        if tools:
            kwargs["tool_choice"] = "required"
        if max_tokens is not None:
            kwargs["max_output_tokens"] = max_tokens
        if self.config.thinking == "max":
            kwargs["reasoning"] = {"effort": "max"}

        if on_token is not None:
            return self._stream_openai_response(kwargs, on_token, on_token_counts=on_token_counts)

        response = self._client.responses.create(**kwargs)
        status_map = {"completed": "end_turn"}
        stop_reason = status_map.get(response.status, response.status)

        tool_calls: list[ToolCall] = []
        for item in getattr(response, "output", []) or []:
            if getattr(item, "type", None) == "function_call":
                tool_calls.append(
                    ToolCall(
                        id=item.call_id,
                        name=item.name,
                        input=_parse_tool_arguments(item.arguments),
                    )
                )
        text = ""
        for item in getattr(response, "output", []) or []:
            if getattr(item, "type", None) == "message":
                for c in (getattr(item, "content", None) or []):
                    if getattr(c, "type", None) == "output_text":
                        text += getattr(c, "text", "")
        usage = getattr(response, "usage", None)
        return ChatResponse(
            tool_calls=tool_calls,
            stop_reason=stop_reason,
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
            text=text,
        )

    def _stream_openai_response(
        self, kwargs: dict, on_token: "Callable[[str], None]",
        on_token_counts: "Callable[[int, int], None] | None" = None,
    ) -> ChatResponse:
        full_text = ""
        raw_tcs: dict[str, dict] = {}  # key (call_id or item_id) → {id, name, arguments}
        item_to_key: dict[str, str] = {}  # item_id → raw_tcs key
        stop_reason = "end_turn"
        input_tokens = 0
        output_tokens = 0

        response = self._client.responses.create(**kwargs, stream=True)
        for event in response:
            etype = getattr(event, "type", "")
            if etype == "response.output_item.added":
                item = getattr(event, "item", None)
                if item and getattr(item, "type", "") == "function_call":
                    cid = getattr(item, "call_id", "") or ""
                    iid = getattr(item, "id", "") or ""
                    key = cid or iid
                    if key:
                        raw_tcs[key] = {
                            "id": cid or key,
                            "name": getattr(item, "name", "") or "",
                            "arguments": getattr(item, "arguments", "") or "",
                        }
                        if iid:
                            item_to_key[iid] = key
            elif etype == "response.output_text.delta":
                tok = getattr(event, "delta", "") or ""
                if tok:
                    full_text += tok
                    on_token(tok)
            elif etype == "response.reasoning_summary_text.delta":
                # OpenAI reasoning models (o1/o3) emit thinking summaries here
                tok = getattr(event, "delta", "") or ""
                if tok:
                    on_token(tok)
            elif etype in (
                "response.function_call_arguments.delta",
                "response.function_call.arguments.delta",
            ):
                iid = getattr(event, "item_id", "") or ""
                cid = getattr(event, "call_id", "") or ""
                key = item_to_key.get(iid) or cid or iid
                delta = getattr(event, "delta", "") or ""
                if key and delta:
                    if key not in raw_tcs:
                        raw_tcs[key] = {"id": cid or key, "name": "", "arguments": ""}
                    raw_tcs[key]["arguments"] += delta
            elif etype in (
                "response.function_call_arguments.done",
                "response.function_call.arguments.done",
            ):
                iid = getattr(event, "item_id", "") or ""
                cid = getattr(event, "call_id", "") or ""
                key = item_to_key.get(iid) or cid or iid
                args = getattr(event, "arguments", "") or ""
                if key and args:
                    if key not in raw_tcs:
                        raw_tcs[key] = {"id": cid or key, "name": getattr(event, "name", "") or "", "arguments": args}
                    elif not raw_tcs[key]["arguments"]:
                        raw_tcs[key]["arguments"] = args
            elif etype == "response.output_item.done":
                item = getattr(event, "item", None)
                if item and getattr(item, "type", "") == "function_call":
                    cid = getattr(item, "call_id", "") or ""
                    iid = getattr(item, "id", "") or ""
                    key = item_to_key.get(iid) or cid or iid
                    if key:
                        entry = raw_tcs.setdefault(
                            key,
                            {"id": cid or key, "name": "", "arguments": ""},
                        )
                        if cid:
                            entry["id"] = cid
                        if getattr(item, "name", ""):
                            entry["name"] = item.name
                        if not entry["arguments"] and getattr(item, "arguments", ""):
                            entry["arguments"] = item.arguments
            elif etype == "response.completed":
                resp_obj = getattr(event, "response", None)
                if resp_obj:
                    usage = getattr(resp_obj, "usage", None)
                    if usage:
                        input_tokens = getattr(usage, "input_tokens", 0) or 0
                        output_tokens = getattr(usage, "output_tokens", 0) or 0
                        if on_token_counts:
                            on_token_counts(input_tokens, output_tokens)
                    status = getattr(resp_obj, "status", "")
                    stop_reason = {"completed": "end_turn"}.get(status, status) or "end_turn"

        tool_calls: list[ToolCall] = []
        for tc in raw_tcs.values():
            tool_calls.append(
                ToolCall(
                    id=tc["id"],
                    name=tc["name"],
                    input=_parse_tool_arguments(tc["arguments"]),
                )
            )

        return ChatResponse(
            tool_calls=tool_calls,
            stop_reason=stop_reason,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            text=full_text,
        )
