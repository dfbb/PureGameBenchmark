"""Ported legacy regression tests from tests/test_common.py targeting puregamebench.core/display."""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from puregamebench.core.config import (
    ModelConfig,
    _resolve_auth_token,
    filter_models,
    load_models,
    parse_module_mode,
    sanitize_filename,
)
from puregamebench.core.llm_client import (
    LLMClient,
    _openai_base_url,
    _parse_tool_arguments,
)
from puregamebench.display.tui import _truncate_head, _truncate_tail


def test_parse_module_mode_empty_and_valid() -> None:
    assert parse_module_mode("") == {}
    assert parse_module_mode(None) == {}
    assert parse_module_mode("mode:3:level:3x01,3x02") == {
        "mode": "3",
        "level": "3x01,3x02",
    }
    with pytest.raises(ValueError):
        parse_module_mode("odd_token")


def test_resolve_auth_token_edge_cases() -> None:
    assert _resolve_auth_token(None) == ""
    assert _resolve_auth_token("   ") == ""
    assert _resolve_auth_token("sk-literal-123") == "sk-literal-123"

    os.environ["_PGB_TEST_TOKEN"] = "secret-xyz"
    try:
        assert _resolve_auth_token("${_PGB_TEST_TOKEN}") == "secret-xyz"
        assert _resolve_auth_token("_PGB_TEST_TOKEN") == "secret-xyz"
        assert _resolve_auth_token("${_PGB_UNSET_VAR_999}") == ""
    finally:
        os.environ.pop("_PGB_TEST_TOKEN", None)


def test_load_models_empty_and_non_list_invalid(tmp_path: Path) -> None:
    empty_path = tmp_path / "empty.yaml"
    empty_path.write_text("", encoding="utf-8")
    assert load_models(empty_path) == []

    bad_path = tmp_path / "bad.yaml"
    bad_path.write_text("key: value\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_models(bad_path)


def test_sanitize_filename_edge_cases() -> None:
    assert sanitize_filename("org/model:latest") == "org_model_latest"
    assert sanitize_filename("../../../etc/passwd") == "etc_passwd"
    assert sanitize_filename("   ") == "unnamed"


def test_filter_models_comma_separated() -> None:
    cfgs = [
        ModelConfig("a,b", "https://x", "k", "openai_completion"),
        ModelConfig("c", "https://x", "k", "openai_completion"),
    ]
    assert [m.llm_model for m in filter_models(cfgs, [])] == ["c"]
    assert [m.llm_model for m in filter_models(cfgs, ["b"])] == ["b"]
    with pytest.raises(SystemExit):
        filter_models(cfgs, ["nonexistent"])


def test_openai_base_url_and_parse_tool_arguments() -> None:
    assert _openai_base_url("https://api.deepseek.com/") == "https://api.deepseek.com/v1"
    assert _openai_base_url("https://api.openai.com") == "https://api.openai.com/v1"
    assert _openai_base_url("https://api.openai.com/v1/") == "https://api.openai.com/v1"
    assert (
        _openai_base_url("https://open.bigmodel.cn/api/paas/v4/")
        == "https://open.bigmodel.cn/api/paas/v4"
    )
    assert (
        _openai_base_url("https://generativelanguage.googleapis.com/v1beta/openai")
        == "https://generativelanguage.googleapis.com/v1beta/openai"
    )
    assert _parse_tool_arguments('{"moves": "R U"}') == {"moves": "R U"}
    assert _parse_tool_arguments("{broken") == {}
    assert _parse_tool_arguments(None) == {}


def test_stream_openai_completion_requests_usage_and_parses_tool_calls() -> None:
    client = object.__new__(LLMClient)
    client.config = ModelConfig(
        "gpt-4o", "https://api.openai.com/v1", "k", "openai_completion"
    )
    mock_sdk = MagicMock()
    chunks = [
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(
                        content="thinking ",
                        tool_calls=[
                            SimpleNamespace(
                                index=0,
                                id="tc_1",
                                function=SimpleNamespace(name="move", arguments='{"moves":'),
                            )
                        ],
                    ),
                    finish_reason=None,
                )
            ],
            usage=None,
        ),
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(
                        content="",
                        tool_calls=[
                            SimpleNamespace(
                                index=0,
                                id=None,
                                function=SimpleNamespace(name=None, arguments='"RR"}'),
                            )
                        ],
                    ),
                    finish_reason="tool_calls",
                )
            ],
            usage=None,
        ),
        SimpleNamespace(
            choices=[],
            usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30),
        ),
    ]
    mock_sdk.chat.completions.create.return_value = iter(chunks)
    client._client = mock_sdk

    seen_tokens: list[str] = []
    seen_counts: list[tuple[int, int]] = []
    resp = client._chat_openai_completion(
        [{"role": "user", "content": "hi"}],
        [{"name": "move", "parameters": {"type": "object"}}],
        max_tokens=100,
        on_token=seen_tokens.append,
        on_token_counts=lambda i, o: seen_counts.append((i, o)),
    )
    call_kwargs = mock_sdk.chat.completions.create.call_args.kwargs
    assert call_kwargs.get("stream_options") == {"include_usage": True}
    assert resp.input_tokens == 120
    assert resp.output_tokens == 30
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].input == {"moves": "RR"}
    assert seen_counts == [(120, 30)]


def test_stream_openai_response_standard_event_name_and_item_id() -> None:
    client = object.__new__(LLMClient)
    client.config = ModelConfig("o3", "https://api.openai.com/v1", "k", "openai_response")
    mock_sdk = MagicMock()
    events = [
        SimpleNamespace(
            type="response.output_item.added",
            item=SimpleNamespace(
                type="function_call",
                id="fc_item_1",
                call_id="call_abc",
                name="apply_moves",
                arguments="",
            ),
        ),
        SimpleNamespace(
            type="response.function_call_arguments.delta",
            item_id="fc_item_1",
            delta='{"moves": "R U"}',
        ),
        SimpleNamespace(
            type="response.completed",
            response=SimpleNamespace(
                status="completed",
                usage=SimpleNamespace(input_tokens=50, output_tokens=12),
            ),
        ),
    ]
    mock_sdk.responses.create.return_value = iter(events)
    client._client = mock_sdk

    resp = client._chat_openai_response(
        [{"role": "user", "content": "solve"}],
        [{"name": "apply_moves", "parameters": {"type": "object"}}],
        max_tokens=100,
        on_token=lambda _: None,
    )
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].id == "call_abc"
    assert resp.tool_calls[0].name == "apply_moves"
    assert resp.tool_calls[0].input == {"moves": "R U"}
    assert resp.input_tokens == 50
    assert resp.output_tokens == 12


def test_non_streaming_openai_handles_none_usage_and_bad_json() -> None:
    client = object.__new__(LLMClient)
    client.config = ModelConfig(
        "gpt-4o", "https://api.openai.com/v1", "k", "openai_completion"
    )
    mock_sdk = MagicMock()
    mock_sdk.chat.completions.create.return_value = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(
                    content=None,
                    tool_calls=[
                        SimpleNamespace(
                            id="1",
                            function=SimpleNamespace(name="move", arguments="{bad"),
                        )
                    ],
                ),
            )
        ],
        usage=None,
    )
    client._client = mock_sdk
    resp = client._chat_openai_completion(
        [{"role": "user", "content": "hi"}],
        [{"name": "move", "parameters": {"type": "object"}}],
        max_tokens=100,
    )
    assert resp.input_tokens == 0
    assert resp.output_tokens == 0
    assert resp.tool_calls[0].input == {}


def test_anthropic_multiple_system_messages_concatenated() -> None:
    client = object.__new__(LLMClient)
    client.config = ModelConfig(
        "claude-sonnet", "https://api.anthropic.com", "k", "anthropic_message"
    )
    assert client.config.thinking == "max"
    mock_sdk = MagicMock()
    mock_sdk.beta.messages.create.return_value = iter([])
    client._client = mock_sdk

    client._chat_anthropic(
        [
            {"role": "system", "content": "sys-1"},
            {"role": "system", "content": "sys-2"},
            {"role": "user", "content": "hi"},
        ],
        [],
        max_tokens=100,
    )
    sent_kwargs = mock_sdk.beta.messages.create.call_args.kwargs
    assert sent_kwargs["system"] == "sys-1\n\nsys-2"
    assert sent_kwargs["output_config"] == {"effort": "max"}


def test_tui_truncation_shows_ellipsis() -> None:
    head = _truncate_head("A" * 500, 120)
    tail = _truncate_tail("A" * 500, 120)
    assert len(head) == 120 and head.endswith("…")
    assert len(tail) == 120 and tail.startswith("…")
