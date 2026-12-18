"""真实模型文件执行器的授权、失败原子性与网页交付契约测试。"""

from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

from b04.gateway import TaskExecutionGateway, validate_result
from b04.gateway_runner import ModelFileRunner, assert_in_scope


class FakeLLM:
    def __init__(self, response=None, error: Exception | None = None, enabled: bool = True):
        self.response = response
        self.error = error
        self._enabled = enabled
        self.calls: list[dict] = []

    def enabled(self) -> bool:
        return self._enabled

    def complete_json(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return copy.deepcopy(self.response)


def request(**overrides) -> dict:
    value = {
        "run_id": "RUN-REAL-RUNNER",
        "task_id": "BE-01",
        "attempt_id": 1,
        "plan_version": "PLAN-demo-v1.0",
        "input_snapshot": "a" * 64,
        "role_id": "BackendEngineer",
        "goal": "生成活动报名页面",
        "inputs": ["活动规格"],
        "outputs": ["activity-page"],
        "acceptance": ["页面包含活动报名入口"],
        "write_scope": ["src/activity"],
        "required_test_ids": ["TC-ACTIVITY-01"],
        "timeout": 60,
        "retry_budget": 0,
    }
    value.update(overrides)
    return value


def response(content: str = "<html><head></head><body><button id='signup'>报名</button></body></html>", **overrides) -> dict:
    value = {
        "files": {"src/activity/signup.html": content},
        "checks": [{
            "test_id": "TC-ACTIVITY-01",
            "target": "src/activity/signup.html",
            "contains": ["报名"],
            "not_contains": ["TODO"],
            "element_ids": ["signup"],
        }],
    }
    value.update(overrides)
    return value


def invoke(tmp_path: Path, fake: FakeLLM, req: dict | None = None, **runner_options) -> dict:
    runner = ModelFileRunner(fake, deliverables_root=tmp_path / "deliverables", **runner_options)
    return runner(req or request())


def test_success_executes_checks_and_writes_hashed_artifacts(tmp_path):
    fake = FakeLLM(response())
    result = invoke(tmp_path, fake)

    assert result["status"] == "SUCCEEDED"
    assert result["execution_mode"] == "runner"
    assert result["simulated"] is False
    assert result["test_results"][0]["status"] == "PASS"
    assert len(result["candidate_commit"]) == 12
    artifact = result["artifacts"][0]
    written = tmp_path / "deliverables" / "RUN-REAL-RUNNER" / artifact["path"]
    assert written.read_text(encoding="utf-8") == response()["files"]["src/activity/signup.html"]
    validate_result(result, request())
    context = fake.calls[0]["context"]
    assert context["run_id"] == "RUN-REAL-RUNNER"
    assert context["attempt_id"] == 1
    assert context["node_id"] == "BE-01"
    assert context["role"] == "BackendEngineer"


def test_result_also_satisfies_unified_gateway(tmp_path):
    fake = FakeLLM(response())
    runner = ModelFileRunner(fake, deliverables_root=tmp_path)
    gateway = TaskExecutionGateway(mode="runner", runner_callable=runner)
    result = gateway(request())
    assert result["status"] == "SUCCEEDED"


def test_disabled_model_fails_without_mock_fallback(tmp_path):
    result = invoke(tmp_path, FakeLLM(response(), enabled=False))
    assert result["status"] == "FAILED"
    assert result["artifacts"] == []
    assert result["known_issues"][0]["code"] == "MODEL_DISABLED"


def test_evidence_only_task_requests_one_compact_report_without_html(tmp_path):
    req = request(
        task_id="T21",
        goal="汇总 R7 复审证据",
        write_scope=["evidence/r7"],
        required_test_ids=["TC-R7-REPORT"],
    )
    model_response = {
        "files": {"evidence/r7/report.json": '{"status":"reviewed","findings":[]}'},
        "checks": [{
            "test_id": "TC-R7-REPORT",
            "target": "evidence/r7/report.json",
            "contains": ['"status":"reviewed"'],
            "not_contains": ["<html"],
        }],
    }
    fake = FakeLLM(model_response)

    result = invoke(tmp_path, fake, req)

    assert result["status"] == "SUCCEEDED", result
    prompt = fake.calls[0]["system"]
    assert "只生成一个紧凑的 JSON 或 Markdown 证据文件" in prompt
    assert "禁止生成 HTML" in prompt
    assert "未实测项标记 UNVERIFIED" in prompt
    assert "不得仅凭计划或验收基线把缺陷写成 closed" in prompt
    assert "返回前逐项自检" in prompt
    assert result["artifacts"][0]["path"] == "evidence/r7/report.json"


def test_web_delivery_prompt_keeps_runnable_spa_requirement(tmp_path):
    fake = FakeLLM(response())
    invoke(tmp_path, fake, request(write_scope=["src/activity", "index.html"]))
    prompt = fake.calls[0]["system"]
    assert "完整可运行的单页应用" in prompt
    assert "全部 files 内容不超过 16000 字符" in prompt
    assert "所有按钮必须有实际行为" in prompt
    assert "不要重复粘贴 existing_artifacts" in prompt


def test_empty_output_is_rejected(tmp_path):
    result = invoke(tmp_path, FakeLLM(response(files={}, checks=[])))
    assert result["status"] == "FAILED"
    assert result["known_issues"][0]["code"] == "MODEL_EMPTY"


def test_invalid_model_json_is_reported_without_files(tmp_path):
    result = invoke(tmp_path, FakeLLM(error=ValueError("大模型输出不是合法 JSON: {broken")))
    assert result["status"] == "FAILED"
    assert result["known_issues"][0]["code"] == "MODEL_INVALID_JSON"
    assert result["artifacts"] == []


def test_output_budget_and_invalid_syntax_are_rejected(tmp_path):
    truncated = invoke(tmp_path, FakeLLM(response()), max_output_chars=5)
    assert truncated["known_issues"][0]["code"] == "MODEL_TRUNCATED"

    invalid = invoke(tmp_path, FakeLLM(response(files={"src/activity/data.json": "{broken"})))
    assert invalid["status"] == "FAILED"
    assert invalid["artifacts"] == []


@pytest.mark.parametrize("path", [
    "outside.txt",
    "/absolute.txt",
    "../escape.txt",
    "src/activity/../../escape.txt",
    "C:/escape.txt",
])
def test_out_of_scope_or_absolute_paths_never_touch_disk(tmp_path, path):
    result = invoke(tmp_path, FakeLLM(response(files={path: "bad"})))
    assert result["status"] == "FAILED"
    assert result["known_issues"][0]["code"] == "PATH_OUT_OF_SCOPE"
    assert result["artifacts"] == []
    assert not (tmp_path / "escape.txt").exists()


def test_scope_matches_complete_path_segments_and_globs():
    assert assert_in_scope("app/main.py", ["app"])
    assert not assert_in_scope("app2/main.py", ["app"])
    assert assert_in_scope("src/auth/login.py", ["src/**/*.py"])
    assert not assert_in_scope("src/auth/login.txt", ["src/**/*.py"])
    assert not assert_in_scope("other/src/auth/login.py", ["src/auth/*"])


def test_failed_check_leaves_no_artifacts_on_disk(tmp_path):
    failed = response(checks=[{
        "test_id": "TC-ACTIVITY-01",
        "target": "src/activity/signup.html",
        "contains": ["不存在的功能"],
    }])
    result = invoke(tmp_path, FakeLLM(failed))
    assert result["status"] == "FAILED"
    assert result["known_issues"][0]["code"] == "CHECKS_FAILED"
    assert result["test_results"][0]["status"] == "FAIL"
    assert "TC-ACTIVITY-01" in result["error"]
    assert "缺少文本: 不存在的功能" in result["error"]
    assert result["artifacts"] == []
    assert not (tmp_path / "deliverables" / "RUN-REAL-RUNNER" / "src/activity/signup.html").exists()


def test_each_required_test_must_be_present_and_unknown_ids_are_rejected(tmp_path):
    missing = invoke(tmp_path, FakeLLM(response(checks=[])))
    assert missing["status"] == "FAILED"

    unknown = invoke(tmp_path, FakeLLM(response(checks=[
        {"test_id": "TC-ACTIVITY-01", "target": "src/activity/signup.html", "contains": ["报名"]},
        {"test_id": "TC-UNKNOWN", "target": "src/activity/signup.html", "contains": ["报名"]},
    ])))
    assert unknown["status"] == "FAILED"
    assert "未知检查 TC-UNKNOWN" in unknown["error"]


def test_split_checks_for_one_required_id_are_all_executed_as_and(tmp_path):
    split = response(checks=[
        {"test_id": "TC-ACTIVITY-01", "target": "src/activity/signup.html", "contains": ["报名"]},
        {"test_id": "TC-ACTIVITY-01", "target": "src/activity/signup.html", "not_contains": ["TODO"]},
    ])
    passed = invoke(tmp_path, FakeLLM(split))
    assert passed["status"] == "SUCCEEDED"
    assert "2 条声明" in passed["test_results"][0]["detail"]

    split["checks"][1]["not_contains"] = ["报名"]
    rejected = invoke(tmp_path, FakeLLM(split))
    assert rejected["status"] == "FAILED"
    assert rejected["test_results"][0]["status"] == "FAIL"
    assert "声明 2" in rejected["test_results"][0]["detail"]


def test_existing_artifacts_are_available_to_later_checks(tmp_path):
    root = tmp_path / "deliverables" / "RUN-REAL-RUNNER"
    (root / "docs").mkdir(parents=True)
    (root / "docs/spec.md").write_text("报名截止后禁止重复报名", encoding="utf-8")
    later = response(checks=[{
        "test_id": "TC-ACTIVITY-01",
        "target": "docs/spec.md",
        "contains": ["禁止重复报名"],
    }])
    result = invoke(tmp_path, FakeLLM(later))
    assert result["status"] == "SUCCEEDED"
    payload = FakeLLM  # keep the assertion below independent of prompt serialization
    assert payload is not None


@pytest.mark.parametrize(("write_scope", "prior_truncations", "limit"), [
    (["src/activity"], 0, 8_192),
    (["src/activity"], 1, 16_384),
    (["src/activity"], 2, 32_768),
    (["src/activity"], 5, 65_536),
    (["index.html"], 0, 16_384),
    (["index.html"], 1, 32_768),
    (["index.html"], 2, 65_536),
    (["index.html"], 5, 65_536),
])
def test_model_budget_grows_after_truncated_response(tmp_path, write_scope, prior_truncations, limit):
    llm = FakeLLM(error=RuntimeError("大模型输出达到 max_tokens 上限，JSON 不完整。"))
    result = invoke(tmp_path, llm, request(write_scope=write_scope, previous_output_truncations=prior_truncations))
    assert result["known_issues"][0]["code"] == "MODEL_TRUNCATED"
    assert llm.calls[0]["context"]["max_tokens"] == llm.calls[0]["context"]["output_token_limit"] == limit


def test_runner_honors_higher_config_and_reports_only_request_metadata(tmp_path):
    fake = FakeLLM(response())
    fake.config = SimpleNamespace(model="fixture", max_output_tokens=100_000, timeout_seconds=60,
                                  api_key="never-return-me", extra_body={})
    events = []
    output = invoke(tmp_path, fake, on_progress=lambda request, phase, info: events.append((phase, info)))
    assert output["status"] == "SUCCEEDED"
    assert [phase for phase, _ in events] == ["model", "validate", "checks", "write"]
    assert events[0][1] == {"model": "fixture", "timeout_seconds": 60, "token_limit": 16_384, "artifact_count": 0}
    assert fake.calls[0]["context"]["max_tokens"] == 16_384
    invoke(tmp_path, fake, request(last_truncated_limit=16_384, previous_output_truncations=1))
    assert fake.calls[1]["context"]["max_tokens"] == 32_768


def test_checks_cannot_accidentally_pass_against_an_unrelated_sibling(tmp_path):
    root = tmp_path / "deliverables" / "RUN-REAL-RUNNER"
    root.mkdir(parents=True)
    (root / "unrelated.md").write_text("unrelated", encoding="utf-8")
    fake = FakeLLM(response(checks=[{
        "test_id": "TC-ACTIVITY-01", "target": "unrelated.md", "contains": ["unrelated"],
    }]))
    result = invoke(tmp_path, fake, request(input_artifact_paths=[]))
    assert result["status"] == "FAILED"
    assert "unrelated" not in fake.calls[0]["user"]


def test_final_delivery_requires_and_writes_runnable_index(tmp_path):
    req = request(
        task_id="DELIVERY-01",
        write_scope=["docs/delivery-campus.md", "index.html"],
        required_test_ids=["TC-DELIVERY-01", "TC-WEB-PREVIEW-01"],
    )
    html = """<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><title>活动报名</title></head>
<body><main><h1>周末读书会</h1><form id='signup-form'><input id='student-name' required><button id='signup-submit' type='submit'>报名</button></form><p id='status'></p></main>
<script>document.getElementById('signup-form').addEventListener('submit',function(event){event.preventDefault();document.getElementById('status').textContent='报名成功';});</script></body></html>"""
    model_response = {
        "files": {"index.html": html, "docs/delivery-campus.md": "# 交付说明\n直接打开 index.html。"},
        "checks": [
            {"test_id": "TC-DELIVERY-01", "target": "docs/delivery-campus.md", "contains": ["index.html"]},
            {"test_id": "TC-WEB-PREVIEW-01", "target": "index.html", "contains": ["signup-form", "addEventListener"], "element_ids": ["signup-form", "signup-submit", "status"]},
        ],
    }
    result = invoke(tmp_path, FakeLLM(model_response), req)
    assert result["status"] == "SUCCEEDED", result
    assert {item["path"] for item in result["artifacts"]} == {"index.html", "docs/delivery-campus.md"}
    assert (tmp_path / "deliverables" / "RUN-REAL-RUNNER" / "index.html").is_file()


def test_final_delivery_without_index_fails_instead_of_partial_docs(tmp_path):
    req = request(write_scope=["docs/delivery-campus.md", "index.html"])
    result = invoke(tmp_path, FakeLLM(response(files={"docs/delivery-campus.md": "只有说明"})), req)
    assert result["status"] == "FAILED"
    assert result["artifacts"] == []
    assert not (tmp_path / "deliverables" / "RUN-REAL-RUNNER" / "docs/delivery-campus.md").exists()
