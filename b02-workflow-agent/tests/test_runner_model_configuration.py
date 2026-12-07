"""Runner consumes the runtime client, including changes after startup."""
import json
import os
import sys
import threading
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, ProxyHandler, build_opener
from http.server import ThreadingHTTPServer

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent), str(ROOT.parent / "b04-agent-integration/src")]
from backend.app import ApplicationService, RequestHandler
from backend.errors import WorkflowError
from backend.llm import LLMConfig, OpenAICompatibleClient
from test_llm import FakeResponse


def request():
    return {"task_id": "T04", "attempt_id": 1, "run_id": "TASK-RUN-CONFIG", "plan_version": "PLAN-v1",
            "input_snapshot": "snapshot", "goal": "写入任务范围内文件", "inputs": [], "outputs": ["result"],
            "acceptance": ["文件包含 ready"], "write_scope": ["src/result.txt"], "required_test_ids": ["TC-04"]}


def model_response():
    return FakeResponse({"choices": [{"message": {"content": json.dumps({
        "files": {"src/result.txt": "ready"},
        "checks": [{"test_id": "TC-04", "target": "src/result.txt", "contains": ["ready"]}],
    })}, "finish_reason": "stop"}]})


def test_runtime_enable_switch_disable_reaches_same_runner_without_environment_changes(tmp_path):
    with patch.dict(os.environ, {"SE_WORKFLOW_LLM_ENABLED": "false", "SE_WORKFLOW_LLM_API_KEY": "", "DEEPSEEK_API_KEY": ""}):
        service = ApplicationService(tmp_path, execution_mode="runner", deliverables_root=tmp_path / "deliverables")
        runner = service.task_api.orchestrator.executor.executor.runner_callable
        assert runner.llm_client is service.llm_client
        assert not service.task_api.runner_model_status()["ready"]
        before = service.task_api.store.list_runs()
        with pytest.raises(WorkflowError, match="MODEL_DISABLED"):
            service.task_api._check_runner_model()
        with pytest.raises(WorkflowError, match="MODEL_DISABLED"):
            service.task_api.create_run_from_spec({"spec": {}, "auto_run": True})
        assert before == service.task_api.store.list_runs()
        service.llm_client.configure(model="deepseek-v4.1-flash-1017", base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
                                     api_key="private-fixture", enabled=True)
        assert service.task_api.runner_model_status()["ready"]
        with patch("backend.llm.urlopen", return_value=model_response()) as send:
            result = runner(request())
        assert result["status"] == "SUCCEEDED", result
        payload = json.loads(send.call_args.args[0].data)
        assert payload["model"] == "deepseek-v4.1-flash-1017"
        assert payload["max_completion_tokens"] == 16384
        assert send.call_args.args[0].get_header("Authorization") == "Bearer private-fixture"
        assert result["model_configuration"]["configuration_source"] == "shared_runtime_client"
        assert result["model_configuration"]["process_id"] == os.getpid()
        assert "private-fixture" not in json.dumps(result)
        assert os.environ["SE_WORKFLOW_LLM_ENABLED"] == "false"
        service.llm_client.configure(model="qwen3.8-flash")
        assert service.task_api.runner_model_status()["model"] == "qwen3.8-flash"
        service.llm_client.configure(enabled=False)
        with patch("backend.llm.urlopen") as send:
            disabled = runner({**request(), "attempt_id": 2})
        send.assert_not_called()
        assert disabled["known_issues"][0]["code"] == "MODEL_DISABLED"
        assert not disabled["model_configuration"]["enabled"]


def test_http_model_status_is_runner_status(tmp_path):
    service = ApplicationService(tmp_path, execution_mode="runner")
    class Handler(RequestHandler):
        pass
    Handler.service = service
    op = build_opener(ProxyHandler({}))
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            req = Request(f"http://127.0.0.1:{server.server_port}/api/llm/config",
                          json.dumps({"model": "deepseek-v4.1-flash-1017", "api_key": "fixture", "enabled": True}).encode(),
                          headers={"Content-Type": "application/json"})
            with op.open(req, timeout=5) as response:
                data = json.load(response)
            assert data["llm"]["enabled"] == data["runner"]["enabled"] == data["runner"]["ready"] is True
            assert data["llm"]["model"] == data["runner"]["model"]
            assert data["runner"]["shared_client"]
        finally:
            server.shutdown()
            thread.join()
