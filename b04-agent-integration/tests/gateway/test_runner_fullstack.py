"""DEL-01：runner 对完整前后端项目交付的提示词与入口校验。"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from b04.gateway_runner import ModelFileRunner


class FakeLLM:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def enabled(self):
        return True

    def complete_json(self, **kwargs):
        self.calls.append(kwargs)
        return copy.deepcopy(self.response)


def fullstack_request(**overrides):
    value = {
        "run_id": "RUN-FULL-STACK",
        "task_id": "DELIVERY-01",
        "attempt_id": 1,
        "plan_version": "PLAN-full-v1.0",
        "input_snapshot": "a" * 64,
        "role_id": "Orchestrator",
        "goal": "交付完整前后端项目",
        "inputs": ["设计规格"],
        "outputs": ["full-web-project"],
        "acceptance": ["前后端源码齐全", "真实接口可用"],
        "write_scope": ["backend/**", "frontend/**", "README.md"],
        "required_test_ids": ["TC-DELIVERY-01", "TC-FULL-STACK-01"],
        "delivery_type": "full-web-project",
        "timeout": 60,
        "retry_budget": 0,
    }
    value.update(overrides)
    return value


def fullstack_response():
    return {
        "files": {
            "backend/app.py": "print('api')\n",
            "frontend/index.html": "<html><head></head><body><script>fetch('/api/tasks')</script></body></html>",
            "README.md": "# 交付说明\n启动命令与数据目录见本文。密钥由环境变量提供。",
        },
        "checks": [
            {"test_id": "TC-DELIVERY-01", "target": "README.md", "contains": ["数据目录"]},
            {"test_id": "TC-FULL-STACK-01", "target": "frontend/index.html", "contains": ["fetch('/api/tasks')"]},
        ],
    }


def test_fullstack_prompt_does_not_force_inline_single_page():
    fake = FakeLLM(fullstack_response())
    result = ModelFileRunner(fake, deliverables_root=Path("unused"))(fullstack_request())
    assert result["status"] == "SUCCEEDED", result
    prompt = fake.calls[0]["system"]
    assert "完整前后端 Web 项目交付" in prompt
    assert "内联 CSS/JS" not in prompt
    assert "--host/--port/--db" in prompt
    assert "不得写任何 API Key" in prompt


def repair_request(tmp_path):
    files = fullstack_response()["files"]
    prior = tmp_path / "RUN-PARENT"
    for name, body in files.items():
        path = prior / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(body.encode())
    return fullstack_request(delivery_context={"requirements": []}, rework={
        "parent_run": prior.name, "role": "fix",
        "prior_outputs": {k: hashlib.sha256(v.encode()).hexdigest() for k,v in files.items()},
        "defects": [{"file":"backend/app.py", "targets":["DELIVERY-01"]}],
        "original_sources": {"backend/app.py":files["backend/app.py"]},
    })


def test_targeted_repair_preserves_other_files_and_parent(tmp_path):
    request = repair_request(tmp_path)
    fake = FakeLLM({"edits":[{"path":"backend/app.py","old":"'api'","new":"'fixed'"}],
                    "checks":fullstack_response()["checks"]})
    result = ModelFileRunner(fake, deliverables_root=tmp_path)(request)
    assert result["status"] == "SUCCEEDED", result
    assert len(fake.calls) == 1 and "edits" in fake.calls[0]["system"]
    for name, body in fullstack_response()["files"].items():
        assert (tmp_path / "RUN-PARENT" / name).read_bytes() == body.encode()
        expected = "print('fixed')\n" if name == "backend/app.py" else body
        assert (tmp_path / request["run_id"] / name).read_bytes() == expected.encode()


def test_targeted_repair_rejects_unrelated_edit_and_drift(tmp_path):
    request = repair_request(tmp_path)
    fake = FakeLLM({"edits":[{"path":"README.md","old":"数据目录","new":"变更"}],
                    "checks":fullstack_response()["checks"]})
    runner = ModelFileRunner(fake, deliverables_root=tmp_path)
    assert runner(request)["status"] == "FAILED"
    (tmp_path/"RUN-PARENT"/"README.md").write_text("changed")
    assert runner(request)["status"] == "FAILED"
    assert len(fake.calls) == 1
    assert not (tmp_path / request["run_id"] / "backend/app.py").exists()


def test_fullstack_requires_backend_and_frontend_entries(tmp_path):
    missing = ModelFileRunner(FakeLLM(fullstack_response()), deliverables_root=tmp_path)(
        fullstack_request(),
    )
    assert missing["status"] == "SUCCEEDED"

    partial = copy.deepcopy(fullstack_response())
    partial["files"].pop("backend/app.py")
    partial["checks"] = [item for item in partial["checks"] if item["test_id"] == "TC-DELIVERY-01"]
    failed = ModelFileRunner(FakeLLM(partial), deliverables_root=tmp_path)(
        fullstack_request(
            run_id="RUN-FULL-STACK-PARTIAL",
            required_test_ids=["TC-DELIVERY-01"],
        ),
    )
    assert failed["status"] == "FAILED"
    assert "缺少入口文件" in failed["error"]


def test_platform_preexisting_entry_satisfies_manifest(tmp_path):
    run_root = tmp_path / "RUN-FULL-STACK"
    (run_root / "backend").mkdir(parents=True)
    (run_root / "backend" / "app.py").write_text("print('platform scaffold')\n", encoding="utf-8")
    partial = copy.deepcopy(fullstack_response())
    partial["files"].pop("backend/app.py")
    result = ModelFileRunner(FakeLLM(partial), deliverables_root=tmp_path)(fullstack_request())
    assert result["status"] == "SUCCEEDED", result


def test_staged_delivery_invalidates_changed_inputs_and_checks_before_publish(tmp_path):
    request = fullstack_request(delivery_context={"requirements": []}, input_artifact_paths=["src/a.py"])
    root = tmp_path / request["run_id"]
    (root / "src").mkdir(parents=True)
    source = root / "src/a.py"
    source.write_text("x = 1")
    stages = []

    class Stages(FakeLLM):
        def complete_json(self, **kwargs):
            task = json.loads(kwargs["user"])["task"]
            stage = task["delivery_stage"]
            stages.append(stage)
            if stage == "frontend" and stages.count(stage) == 1:
                raise TimeoutError("大模型 API 超时")
            if stage == "verification":
                return {"files": {"README.md": "bad"}, "checks": self.response["checks"]}
            return {"files": {p: v for p, v in self.response["files"].items() if p.startswith(stage + "/")}}

    runner = ModelFileRunner(Stages(fullstack_response()), deliverables_root=tmp_path)
    assert "MODEL_API_TIMEOUT" in runner(request)["error"]
    source.write_text("x = 2")
    result = runner({**request, "attempt_id": 2})
    assert stages == ["backend", "frontend", "backend", "frontend", "verification"]
    assert "CHECKS_FAILED" in result["error"]
    assert not result["artifacts"]
    assert list(root.iterdir()) == [root / "src"]
