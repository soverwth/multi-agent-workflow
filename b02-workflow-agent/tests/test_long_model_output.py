"""Model budget switching and lossless, durable JSON continuation."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, ProxyHandler, build_opener

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent)]
from backend.llm import LLMConfig, OpenAICompatibleClient
from backend.llm_journal import ModelRequestJournal
from backend.errors import AgentExecutionError, ModelAPIError, ModelOutputError, ModelOutputTruncated
from backend.model_output import output_parameters
from backend.adapters import LocalAgentGateway
from backend.app import ApplicationService, RequestHandler
from test_llm import FakeResponse
from test_llm_stream import SSE, event

MODELS = [
    ("deepseek-chat", "max_tokens", 8192),
    ("qwen3.7-flash", "max_completion_tokens", 8192),
    ("qwen3.8-flash", "max_completion_tokens", 16384),
    ("gpt-5-mini", "max_completion_tokens", 16384),
]


def response(content, finish="stop"):
    return FakeResponse({"choices": [{"message": {"content": content}, "finish_reason": finish}]})


def sse(content, finish="stop"):
    # Keep each event bounded while exercising large Unicode payloads.
    chunks = [content[i:i+1000] for i in range(0, len(content), 1000)]
    return SSE(("".join(event(chunk) for chunk in chunks) + event("", finish) + "data: [DONE]\n\n").encode())


@pytest.mark.parametrize("model,parameter,budget", MODELS)
@pytest.mark.parametrize("stream", [False, True])
def test_long_json_continues_losslessly_for_each_model(model, parameter, budget, stream):
    source = json.dumps({"requirements": [{"description": "长文本\\引号\"与跨日提醒"*5000}]}, ensure_ascii=False)
    cuts = [source[:12001], source[12001:36003], source[36003:]]
    records, events = [], []
    client = OpenAICompatibleClient(LLMConfig(model=model, api_key="fixture", enabled=True), records.append)
    method = client.complete_json_stream if stream else client.complete_json
    responses = [sse(piece, "stop" if i == 2 else "length") if stream else response(piece, "stop" if i == 2 else "length")
                 for i, piece in enumerate(cuts)]
    with patch("backend.llm.urlopen", side_effect=responses) as send:
        result = method(system="Return JSON", user="{}", context={"max_tokens": 3000},
                        **({"on_event": events.append} if stream else {}))
    assert result == json.loads(source)
    assert send.call_count == 3
    payloads = [json.loads(call.args[0].data) for call in send.call_args_list]
    assert all(payload[parameter] == budget for payload in payloads)
    assert all(("max_tokens" in payload) != ("max_completion_tokens" in payload) for payload in payloads)
    assert payloads[1]["messages"][2]["content"] == cuts[0]
    assert payloads[2]["messages"][2]["content"] == "".join(cuts[:2])
    assert "response_format" not in payloads[1]
    if model.startswith("gpt-5"):
        assert all("temperature" not in payload for payload in payloads)
    if stream:
        assert sum(row["event"] == "success" for row in events) == 1


def test_model_switch_recomputes_profile_and_discards_previous_overrides():
    client = OpenAICompatibleClient(LLMConfig(model="qwen3.8-flash", api_key="fixture", enabled=True,
                                            max_output_tokens=32000, output_token_limit=65536))
    assert client.config.public()["effective_max_output_tokens"] == 32000
    for model, parameter, budget in MODELS:
        client.configure(model=model)
        assert client.config.max_output_tokens is None
        assert client.config.output_token_limit is None
        with patch("backend.llm.urlopen", return_value=response('{"ok":true}')) as send:
            assert client.complete_json(system="JSON", user="{}") == {"ok": True}
        payload = json.loads(send.call_args.args[0].data)
        assert payload[parameter] == budget
        assert client.config.public()["effective_output_token_parameter"] == parameter
    client.configure(base_url="https://gateway.invalid/v1", max_output_tokens=12000, output_token_limit=20000)
    assert client.config.public()["effective_max_output_tokens"] == 12000


def test_switch_during_continuation_keeps_inflight_model_consistent():
    client = OpenAICompatibleClient(LLMConfig(model="qwen3.8-flash", api_key="fixture", enabled=True))
    calls = []
    def dispatch(request, **kwargs):
        calls.append(json.loads(request.data))
        if len(calls) == 1:
            client.configure(model="deepseek-chat")
            return response('{"a":', "length")
        return response('1}')
    client.configure(model="qwen3.8-flash")
    with patch("backend.llm.urlopen", side_effect=dispatch):
        assert client.complete_json(system="JSON", user="{}") == {"a": 1}
    assert [call["model"] for call in calls] == ["qwen3.8-flash"] * 2
    assert client.config.model == "deepseek-chat"


def test_partial_journal_resumes_without_resending_prefix(tmp_path):
    path = tmp_path / "calls.db"
    context = {"run_id": "RUN-LONG", "node_id": "TEST", "objection_id": "O001", "guidance_version": 1}
    config = LLMConfig(model="qwen3.8-flash", api_key="fixture", enabled=True, max_continuations=1)
    client = OpenAICompatibleClient(config)
    client.request_journal = ModelRequestJournal(path)
    with patch("backend.llm.urlopen", side_effect=[response('{"a":', "length"), response('[1,', "length")]) as send:
        with pytest.raises(ModelOutputTruncated):
            client.complete_json(system="JSON", user="{}", context=context)
    assert send.call_count == 2
    restored = OpenAICompatibleClient(LLMConfig(model=config.model, api_key="fixture", enabled=True, max_continuations=3))
    restored.request_journal = ModelRequestJournal(path)
    with patch("backend.llm.urlopen", return_value=response('2]}')) as send:
        assert restored.complete_json(system="JSON", user="{}", context=context) == {"a": [1, 2]}
    send.assert_called_once()
    assert json.loads(send.call_args.args[0].data)["messages"][2]["content"] == '{"a":[1,'


def test_interrupted_stream_preserves_prefix_and_requires_confirmation(tmp_path):
    client = OpenAICompatibleClient(LLMConfig(api_key="fixture", enabled=True))
    client.request_journal = ModelRequestJournal(tmp_path / "calls.db")
    context = {"run_id": "RUN-UNCERTAIN", "objection_id": "O001", "guidance_version": 1}
    with patch("backend.llm.urlopen", return_value=SSE(event('{"a":').encode())):
        with pytest.raises(ModelAPIError, match="DONE"):
            client.complete_json_stream(system="JSON", user="{}", context=context)
    with patch("backend.llm.urlopen") as send:
        with pytest.raises(ModelAPIError, match="未确认|尚未确认"):
            client.complete_json_stream(system="JSON", user="{}", context=context)
    send.assert_not_called()
    client.request_journal.confirm_retry("RUN-UNCERTAIN", "O001", 1)
    with patch("backend.llm.urlopen", return_value=sse("1}")) as send:
        assert client.complete_json_stream(system="JSON", user="{}", context=context) == {"a": 1}
    send.assert_called_once()
    assert json.loads(send.call_args.args[0].data)["messages"][2]["content"] == '{"a":'


def test_interruption_during_continuation_recovers_each_confirmed_fragment(tmp_path):
    client = OpenAICompatibleClient(LLMConfig(api_key="fixture", enabled=True))
    client.request_journal = ModelRequestJournal(tmp_path / "calls.db")
    context = {"run_id": "RUN-MID-CHUNK", "objection_id": "O001", "guidance_version": 1}
    with patch("backend.llm.urlopen", side_effect=[sse('{"a":', "length"), SSE(event('[1,').encode())]):
        with pytest.raises(ModelAPIError, match="DONE"):
            client.complete_json_stream(system="JSON", user="{}", context=context)
    client.request_journal.confirm_retry("RUN-MID-CHUNK", "O001", 1)
    with patch("backend.llm.urlopen", return_value=sse("2]}")) as send:
        assert client.complete_json_stream(system="JSON", user="{}", context=context) == {"a": [1, 2]}
    send.assert_called_once()
    assert json.loads(send.call_args.args[0].data)["messages"][2]["content"] == '{"a":[1,'


@pytest.mark.parametrize("stream", [False, True])
def test_current_dashscope_deepseek_model_uses_provider_specific_parameters(stream):
    client = OpenAICompatibleClient(LLMConfig(
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1", model="deepseek-v4.1-flash-1017",
        api_key="fixture", enabled=True))
    method = client.complete_json_stream if stream else client.complete_json
    with patch("backend.llm.urlopen", return_value=sse('{"ok":true}') if stream else response('{"ok":true}')) as send:
        assert method(system="JSON", user="{}", context={"max_tokens": 3000}) == {"ok": True}
    payload = json.loads(send.call_args.args[0].data)
    assert payload["max_completion_tokens"] == 16384
    assert payload["enable_thinking"] is False
    assert "max_tokens" not in payload
    client.configure(base_url="https://api.deepseek.com")
    assert client.config.public()["effective_output_token_parameter"] == "max_tokens"


@pytest.mark.parametrize("suffix", ['{"a":1}', '1} garbage', '1,"a":2}', ''])
def test_invalid_continuation_never_enters_downstream(suffix):
    client = OpenAICompatibleClient(LLMConfig(api_key="fixture", enabled=True, max_continuations=1))
    with patch("backend.llm.urlopen", side_effect=[response('{"a":', "length"), response(suffix)]):
        with pytest.raises(ModelOutputError):
            client.complete_json(system="JSON", user="{}")


def test_merged_json_must_pass_schema():
    client = OpenAICompatibleClient(LLMConfig(api_key="fixture", enabled=True))
    with patch("backend.llm.urlopen", side_effect=[response('{"code":', "length"), response('5}')]):
        with pytest.raises(ModelOutputError, match="Schema"):
            client.complete_json(system="JSON", user="{}", context={"output_contract": "code"})














def test_configuration_http_persists_budget_and_switches_without_new_key(tmp_path):
    service = ApplicationService(tmp_path)
    class Handler(RequestHandler):
        pass
    Handler.service = service
    opener = build_opener(ProxyHandler({}))
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def configure(payload):
            request = Request(f"http://127.0.0.1:{server.server_port}/api/llm/config",
                              json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
            with opener.open(request, timeout=5) as response:
                return json.load(response)["llm"]
        try:
            first = configure({"model": "qwen3.8-flash", "api_key": "private-fixture", "enabled": True,
                               "max_output_tokens": 32000, "output_token_limit": 64000})
            assert first["effective_max_output_tokens"] == 32000
            switched = configure({"model": "deepseek-chat"})
            assert switched["key_configured"]
            assert switched["max_output_tokens"] is None
            assert switched["effective_max_output_tokens"] == 8192
            configure({"model": "qwen3.8-flash", "max_output_tokens": 24000})
            restored = ApplicationService(tmp_path).llm_client.config.public()
            assert restored["model"] == "qwen3.8-flash"
            assert restored["effective_max_output_tokens"] == 24000
            assert not restored["key_configured"]
            assert "private-fixture" not in (tmp_path / "data/llm-settings.json").read_text()
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("override", [
    {"max_output_tokens": -1}, {"max_output_tokens": True}, {"max_output_tokens": 1.5},
    {"max_continuations": 100}, {"output_token_parameter": "unknown"},
    {"model": "deepseek-chat", "max_output_tokens": 90000},
])
def test_invalid_budget_changes_are_atomic(override):
    client = OpenAICompatibleClient(LLMConfig(api_key="fixture"))
    before = client.config
    with pytest.raises(AgentExecutionError):
        client.configure(**override)
    assert client.config is before
