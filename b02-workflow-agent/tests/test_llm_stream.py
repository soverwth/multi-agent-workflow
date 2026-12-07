from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.llm import LLMConfig, OpenAICompatibleClient
from backend.errors import AgentExecutionError, ModelOutputError


class SSE(io.BytesIO):
    headers = {"Content-Type": "text/event-stream; charset=utf-8"}


def event(content=None, finish=None):
    return "data: " + json.dumps({"choices": [{"index": 0, "delta": {"content": content}, "finish_reason": finish}]}, ensure_ascii=False) + "\r\n\r\n"


class StreamTests(unittest.TestCase):
    def test_markdown_json_is_parsed_after_stream_assembly(self):
        fence = chr(96) * 3
        content = '生成结果\n' + fence + 'json\n{"path":"app.js","content":"const value = 1;"}\n' + fence + '\n结束'
        stream = event(content[:30]) + event(content[30:]) + event("", "stop") + "data: [DONE]\n\n"
        client = OpenAICompatibleClient(LLMConfig(model="qwen3.8-flash", api_key="s", enabled=True), lambda _: None)
        with patch("backend.llm.urlopen", return_value=SSE(stream.encode())):
            result = client.complete_json_stream(system="json", user="code")
        self.assertEqual({"path": "app.js", "content": "const value = 1;"}, result)

    def test_incremental_unicode_content_usage_and_done(self):
        source = json.dumps({"path": "app.js", "content": 'const title = "提醒";'}, ensure_ascii=False)
        stream = ": heartbeat\r\n\r\n" + event(source[:27]) + event(source[27:]) + event("", "stop")
        stream += 'data: {"choices":[],\r\ndata: "usage":{"prompt_tokens":5,"completion_tokens":7}}\r\n\r\ndata: [DONE]\r\n\r\n'
        records, events = [], []
        client = OpenAICompatibleClient(LLMConfig(model="qwen3.8-flash", api_key="secret", enabled=True), records.append)
        with patch("backend.llm.urlopen", return_value=SSE(stream.encode())) as send:
            result = client.complete_json_stream(system="json", user="code", context={"max_tokens": 900}, on_event=events.append)
        self.assertEqual(json.loads(source), result)
        send.assert_called_once()
        request = json.loads(send.call_args.args[0].data)
        self.assertTrue(request["stream"])
        self.assertIs(request["enable_thinking"], False)
        self.assertEqual(25, send.call_args.kwargs["timeout"])
        self.assertEqual("done", events[-2]["event"])
        self.assertEqual(2, events[-1]["chunks"])
        self.assertEqual({"input_tokens": 5, "output_tokens": 7}, records[0]["usage"])

    def test_incomplete_or_invalid_stream_never_commits(self):
        failures = [
            (event('{"a":1}', "stop"), "DONE"),
            (event('{"a":', "length") + "data: [DONE]\n\n", "length"),
            ("data: invalid\n\n", "data"),
            (event('{"a":', "stop") + "data: [DONE]\n\n", "JSON"),
            (event('{"a":1}') + "data: [DONE]\n\n", "结束原因"),
        ]
        for stream, reason in failures:
            with self.subTest(reason=reason):
                client = OpenAICompatibleClient(LLMConfig(model="qwen3.8-flash", api_key="s", enabled=True, max_continuations=0), lambda _: None)
                with patch("backend.llm.urlopen", return_value=SSE(stream.encode())) as send, self.assertRaisesRegex(AgentExecutionError, reason):
                    client.complete_json_stream(system="json", user="code")
                send.assert_called_once()

    def test_timeout_has_no_internal_retry(self):
        client = OpenAICompatibleClient(LLMConfig(model="qwen3.8-flash", api_key="s", enabled=True), lambda _: None)
        with patch("backend.llm.urlopen", side_effect=TimeoutError("idle")) as send, self.assertRaisesRegex(AgentExecutionError, "connection_or_headers"):
            client.complete_json_stream(system="json", user="code")
        send.assert_called_once()
