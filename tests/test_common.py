"""Unit tests for common.config, common.llm_client, and common.tui."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

_ROOT_DIR = Path(__file__).resolve().parent.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from common.config import (
    ModelConfig,
    _resolve_auth_token,
    filter_models,
    load_models,
    parse_module_mode,
    sanitize_filename,
)
from common.llm_client import (
    LLMClient,
    _convert_messages_to_openai_chat,
    _convert_messages_to_openai_response,
    _openai_base_url,
    _parse_tool_arguments,
)
from common.tui import TUI, cube_to_rich, sokoban_to_rich


class TestConfig(unittest.TestCase):
    def test_parse_module_mode(self):
        self.assertEqual(parse_module_mode(""), {})
        self.assertEqual(parse_module_mode(None), {})
        self.assertEqual(parse_module_mode("mode:3:level:3x01,3x02"), {"mode": "3", "level": "3x01,3x02"})
        with self.assertRaises(ValueError):
            parse_module_mode("odd_token")

    def test_resolve_auth_token_edge_cases(self):
        self.assertEqual(_resolve_auth_token(None), "")
        self.assertEqual(_resolve_auth_token("   "), "")
        self.assertEqual(_resolve_auth_token("sk-literal-123"), "sk-literal-123")

        os.environ["_PGB_TEST_TOKEN"] = "secret-xyz"
        try:
            self.assertEqual(_resolve_auth_token("${_PGB_TEST_TOKEN}"), "secret-xyz")
            self.assertEqual(_resolve_auth_token("_PGB_TEST_TOKEN"), "secret-xyz")
            self.assertEqual(_resolve_auth_token("${_PGB_UNSET_VAR_999}"), "")
        finally:
            os.environ.pop("_PGB_TEST_TOKEN", None)

    def test_load_models_empty_and_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty_path = Path(tmp) / "empty.yaml"
            empty_path.write_text("", encoding="utf-8")
            self.assertEqual(load_models(empty_path), [])

            bad_path = Path(tmp) / "bad.yaml"
            bad_path.write_text("key: value\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_models(bad_path)

    def test_sanitize_filename(self):
        self.assertEqual(sanitize_filename("org/model:latest"), "org_model_latest")
        self.assertEqual(sanitize_filename("../../../etc/passwd"), "etc_passwd")
        self.assertEqual(sanitize_filename("   "), "unnamed")

    def test_filter_models(self):
        cfgs = [
            ModelConfig("a,b", "https://x", "k", "openai_completion"),
            ModelConfig("c", "https://x", "k", "openai_completion"),
        ]
        self.assertEqual([m.llm_model for m in filter_models(cfgs, [])], ["c"])
        self.assertEqual([m.llm_model for m in filter_models(cfgs, ["b"])], ["b"])
        with self.assertRaises(SystemExit):
            filter_models(cfgs, ["nonexistent"])


class TestLLMClient(unittest.TestCase):
    def test_openai_base_url_preserves_custom_paths(self):
        self.assertEqual(_openai_base_url("https://api.deepseek.com/"), "https://api.deepseek.com/v1")
        self.assertEqual(_openai_base_url("https://api.openai.com"), "https://api.openai.com/v1")
        self.assertEqual(_openai_base_url("https://api.openai.com/v1/"), "https://api.openai.com/v1")
        self.assertEqual(_openai_base_url("https://open.bigmodel.cn/api/paas/v4/"), "https://open.bigmodel.cn/api/paas/v4")
        self.assertEqual(_openai_base_url("https://generativelanguage.googleapis.com/v1beta/openai"), "https://generativelanguage.googleapis.com/v1beta/openai")

    def test_parse_tool_arguments_handles_malformed_json(self):
        self.assertEqual(_parse_tool_arguments('{"moves": "R U"}'), {"moves": "R U"})
        self.assertEqual(_parse_tool_arguments("{broken"), {})
        self.assertEqual(_parse_tool_arguments(None), {})

    def test_stream_openai_completion_requests_usage_and_parses_tool_calls(self):
        client = object.__new__(LLMClient)
        client.config = ModelConfig("gpt-4o", "https://api.openai.com/v1", "k", "openai_completion")
        mock_sdk = MagicMock()
        chunks = [
            SimpleNamespace(
                choices=[SimpleNamespace(
                    delta=SimpleNamespace(
                        content="thinking ",
                        tool_calls=[SimpleNamespace(index=0, id="tc_1", function=SimpleNamespace(name="move", arguments='{"moves":'))],
                    ),
                    finish_reason=None,
                )],
                usage=None,
            ),
            SimpleNamespace(
                choices=[SimpleNamespace(
                    delta=SimpleNamespace(
                        content="",
                        tool_calls=[SimpleNamespace(index=0, id=None, function=SimpleNamespace(name=None, arguments='"RR"}'))],
                    ),
                    finish_reason="tool_calls",
                )],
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
        self.assertEqual(call_kwargs.get("stream_options"), {"include_usage": True})
        self.assertEqual(resp.input_tokens, 120)
        self.assertEqual(resp.output_tokens, 30)
        self.assertEqual(len(resp.tool_calls), 1)
        self.assertEqual(resp.tool_calls[0].input, {"moves": "RR"})
        self.assertEqual(seen_counts, [(120, 30)])

    def test_stream_openai_response_standard_event_name_and_item_id(self):
        client = object.__new__(LLMClient)
        client.config = ModelConfig("o3", "https://api.openai.com/v1", "k", "openai_response")
        mock_sdk = MagicMock()
        events = [
            SimpleNamespace(
                type="response.output_item.added",
                item=SimpleNamespace(type="function_call", id="fc_item_1", call_id="call_abc", name="apply_moves", arguments=""),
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
        self.assertEqual(len(resp.tool_calls), 1)
        self.assertEqual(resp.tool_calls[0].id, "call_abc")
        self.assertEqual(resp.tool_calls[0].name, "apply_moves")
        self.assertEqual(resp.tool_calls[0].input, {"moves": "R U"})
        self.assertEqual(resp.input_tokens, 50)
        self.assertEqual(resp.output_tokens, 12)

    def test_non_streaming_openai_handles_none_usage_and_bad_json(self):
        client = object.__new__(LLMClient)
        client.config = ModelConfig("gpt-4o", "https://api.openai.com/v1", "k", "openai_completion")
        mock_sdk = MagicMock()
        mock_sdk.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(
                    content=None,
                    tool_calls=[SimpleNamespace(id="1", function=SimpleNamespace(name="move", arguments="{bad"))],
                ),
            )],
            usage=None,
        )
        client._client = mock_sdk
        resp = client._chat_openai_completion(
            [{"role": "user", "content": "hi"}],
            [{"name": "move", "parameters": {"type": "object"}}],
            max_tokens=100,
        )
        self.assertEqual(resp.input_tokens, 0)
        self.assertEqual(resp.output_tokens, 0)
        self.assertEqual(resp.tool_calls[0].input, {})

    def test_anthropic_multiple_system_messages_concatenated(self):
        client = object.__new__(LLMClient)
        client.config = ModelConfig("claude-sonnet", "https://api.anthropic.com", "k", "anthropic_message")
        mock_sdk = MagicMock()
        mock_sdk.messages.create.return_value = iter([])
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
        sent_kwargs = mock_sdk.messages.create.call_args.kwargs
        self.assertEqual(sent_kwargs["system"], "sys-1\n\nsys-2")


class TestTUI(unittest.TestCase):
    def test_output_lines_shows_ellipsis_when_truncated(self):
        tui = TUI()
        tui._query_raw = "A" * 500
        lines = tui._output_lines()
        self.assertTrue(lines[1].endswith("…"), f"Expected ellipsis on truncated line 2, got: {lines[1]!r}")

    def test_cube_to_rich_ignores_malformed_lines(self):
        txt = cube_to_rich("MALFORMED\nU UU / UU\nR RR / RR\nF FF / FF\nD DD / DD\nL LL / LL\nB BB / BB")
        self.assertGreater(len(txt.plain), 0)

    def test_sokoban_to_rich(self):
        txt = sokoban_to_rich("###\n#@#\n###")
        self.assertIn("@", txt.plain)


if __name__ == "__main__":
    unittest.main()
