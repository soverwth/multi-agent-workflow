from __future__ import annotations

import io
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent))

from workflow_runtime.canonical import canonical_hash
from backend.adapters import LocalAgentGateway, RequirementGateway
from backend.errors import AgentExecutionError
from backend.llm import LLMConfig, OpenAICompatibleClient


class FakeResponse:
    def __init__(self, payload: dict):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


class LlmAdapterTests(unittest.TestCase):
    def test_openai_compatible_json_response_is_parsed(self):
        client = OpenAICompatibleClient(LLMConfig(base_url="https://example.test", model="demo", api_key="secret", enabled=True))
        payload = {"choices": [{"message": {"content": '{"requirements": []}'}}]}
        with patch("backend.llm.urlopen", return_value=FakeResponse(payload)):
            self.assertEqual({"requirements": []}, client.complete_json(system="system", user="user"))

    def test_length_finish_reason_reports_truncation_before_json_parse(self):
        client = OpenAICompatibleClient(LLMConfig(
            base_url="https://example.test", model="demo", api_key="secret", enabled=True
        ))
        payload = {"choices": [{
            "message": {"content": '{"requirements": ['}, "finish_reason": "length",
        }]}
        with patch("backend.llm.urlopen", return_value=FakeResponse(payload)):
            with self.assertRaisesRegex(AgentExecutionError, "max_tokens.*JSON 不完整"):
                client.complete_json(system="system", user="user")

    def test_public_config_never_exposes_api_key(self):
        client = OpenAICompatibleClient(LLMConfig(api_key="secret", enabled=True))
        public = client.config.public()
        self.assertTrue(public["key_configured"])
        self.assertNotIn("secret", json.dumps(public))

    def test_end_to_end_deadline_releases_caller_even_when_socket_stays_open(self):
        """socket 级超时对"持续缓慢返回"的服务端无效；必须有端到端总时长上限。"""
        client = OpenAICompatibleClient(LLMConfig(
            base_url="https://example.test", model="demo", api_key="secret", enabled=True, timeout_seconds=5.0,
        ))
        release = threading.Event()

        def hang(*_args, **_kwargs):
            release.wait(30)  # 模拟服务端一直不结束；由测试在断言后释放
            return FakeResponse({"choices": [{"message": {"content": "{}"}}]})

        started = time.perf_counter()
        with patch("backend.llm.urlopen", side_effect=hang):
            with self.assertRaisesRegex(AgentExecutionError, "超过 5 秒未完成"):
                client.complete_json(system="system", user="user", context={"run_id": "R"})
        elapsed = time.perf_counter() - started
        release.set()
        self.assertLess(elapsed, 20, "调用方必须在 deadline 后立即释放，而不是等 socket 结束")

    def test_max_output_tokens_is_a_floor_and_extra_body_is_merged(self):
        """强制思考的模型需要更大的 max_tokens 下限；厂商特有参数原样进请求体。"""
        client = OpenAICompatibleClient(LLMConfig(
            base_url="https://example.test", model="demo", api_key="secret", enabled=True,
            max_output_tokens=16384, extra_body={"thinking": {"type": "enabled"}},
        ))
        captured: dict = {}

        def capture(request, **_kwargs):
            captured["payload"] = json.loads(request.data.decode("utf-8"))
            return FakeResponse({"choices": [{"message": {"content": "{}"}}], "usage": {
                "prompt_tokens": 10, "completion_tokens": 145,
                "completion_tokens_details": {"reasoning_tokens": 133},
            }})

        with patch("backend.llm.urlopen", side_effect=capture):
            client.complete_json(system="system", user="user", context={"run_id": "R", "max_tokens": 3000})
        # 节点预算 3000 低于下限 16384 → 取 16384，给 reasoning 留出空间。
        self.assertEqual(16384, captured["payload"]["max_tokens"])
        self.assertEqual({"type": "enabled"}, captured["payload"]["thinking"])
        self.assertEqual("json_object", captured["payload"]["response_format"]["type"])
        # 调用方预算高于下限时尊重调用方。
        with patch("backend.llm.urlopen", side_effect=capture):
            client.complete_json(system="system", user="user", context={"run_id": "R", "max_tokens": 20000})
        self.assertEqual(20000, captured["payload"]["max_tokens"])
        with patch("backend.llm.urlopen", side_effect=capture):
            client.complete_json(system="system", user="user", context={"max_tokens": 3000, "output_token_limit": 8192})
        self.assertEqual(8192, captured["payload"]["max_tokens"])

    def test_usage_records_reasoning_tokens_from_provider_shape(self):
        client = OpenAICompatibleClient(LLMConfig(base_url="https://example.test", model="demo", api_key="secret", enabled=True))
        payload = {"choices": [{"message": {"content": "{}"}}], "usage": {
            "prompt_tokens": 39, "completion_tokens": 145,
            "completion_tokens_details": {"reasoning_tokens": 133},
        }}
        with patch("backend.llm.urlopen", return_value=FakeResponse(payload)):
            self.assertEqual({"input_tokens": 39, "output_tokens": 145, "reasoning_tokens": 133}, client._usage(payload))

    def test_configure_rejects_non_object_extra_body(self):
        client = OpenAICompatibleClient(LLMConfig(enabled=False))
        with self.assertRaisesRegex(AgentExecutionError, "extra_body"):
            client.configure(extra_body="[1,2]")
        self.assertEqual({"thinking": {"type": "enabled"}}, client.configure(extra_body='{"thinking":{"type":"enabled"}}').extra_body)

    def test_framing_extracts_text_from_structured_model_questions(self):
        client = OpenAICompatibleClient(LLMConfig(api_key="secret", enabled=True))
        gateway = LocalAgentGateway(client)
        with patch.object(client, "complete_json", return_value={"open_questions": [
            " 如何计分？ ",
            {"id": "rotation", "question": " 贴墙时怎样旋转？ ", "suggested_default": "尝试偏移一格"},
            {"why_it_matters": "缺少问题正文"},
            None,
        ]}):
            framed = gateway.frame("方块小游戏", "离线运行", run_id="RUN-GAME")
        self.assertEqual(["如何计分？", "贴墙时怎样旋转？"], framed["open_questions"])

    def test_framing_allows_no_questions_when_requirements_are_clear(self):
        client = OpenAICompatibleClient(LLMConfig(api_key="secret", enabled=True))
        gateway = LocalAgentGateway(client)
        response = {"open_questions": [], "needs_more_context": False}
        with patch.object(client, "complete_json", return_value=response):
            framed = gateway.frame("离线方块小游戏", "规则已说明", run_id="RUN-GAME")
            self.assertEqual([], framed["open_questions"])
            self.assertFalse(framed["needs_more_context"])
            response["needs_more_context"] = True
            with self.assertRaisesRegex(AgentExecutionError, "未给出澄清问题"):
                gateway.frame("离线方块小游戏", "规则待确认", run_id="RUN-GAME")

    def test_critique_and_proposal_review_use_original_scope_and_recorded_decisions(self):
        client = OpenAICompatibleClient(LLMConfig(api_key="secret", enabled=True))
        gateway = LocalAgentGateway(client)
        board = {
            "run_id": "RUN-GAME",
            "idea": "离线方块小游戏",
            "constraints": "终局点击按钮重开",
            "decisions": [{"decision_id": "D001", "kind": "scope_adopted", "content": "支持同局暂停"}],
        }
        with patch.object(client, "complete_json", return_value={
            "objections": [], "stance": "Agree", "reason": "键盘流程明确",
        }) as complete:
            gateway.critique(board, 2, "normal", ["P 键切换暂停"])
            gateway.review_proposal(board, ["P 键切换暂停"])
        self.assertEqual(8, complete.call_count)
        for call in complete.call_args_list:
            payload = json.loads(call.kwargs["user"])
            for field in ("idea", "constraints", "decisions"):
                self.assertEqual(board[field], payload[field])
            self.assertEqual(["P 键切换暂停"], payload["user_context"])

    def test_proposal_retries_malformed_json_as_compact_markdown(self):
        client = OpenAICompatibleClient(LLMConfig(api_key="secret", enabled=True))
        gateway = LocalAgentGateway(client)
        proposal = (
            "## 背景\n提供可重复游玩的离线落块游戏。\n## 目标\n用户通过键盘完成移动、旋转和消行。\n"
            "## 首版\n包含分数、等级、终局和重新开始。\n## 验证\n交付前验证碰撞、暂停恢复、离线打包和真实启动。"
        )
        board = {"run_id": "RUN-GAME", "idea": "离线方块小游戏", "constraints": "双击 EXE 可启动"}
        with patch.object(client, "complete_json", side_effect=[
            AgentExecutionError("大模型输出不是合法 JSON: 缺少右括号"), {"proposal": proposal},
        ]) as complete:
            drafted = gateway.draft_proposal(board)
        self.assertEqual(2, complete.call_count)
        retry = complete.call_args.kwargs
        self.assertIn("Markdown 字符串", retry["system"])
        self.assertEqual(board["constraints"], json.loads(retry["user"])["constraints"])
        self.assertTrue(drafted.startswith(proposal))
        self.assertEqual("llm", board["generation_sources"]["proposal_draft"])

    def test_proposal_retries_wrong_json_shape_and_stops_after_second_bad_response(self):
        client = OpenAICompatibleClient(LLMConfig(api_key="secret", enabled=True))
        gateway = LocalAgentGateway(client)
        board = {"run_id": "RUN-GAME", "idea": "离线方块小游戏"}
        body = (
            "背景与目标为交付可运行的离线方块小游戏。MVP 提供键盘移动、旋转、落块和消行计分，"
            "保留暂停与重开。风险是叠块与边界碰撞处理，验证计划覆盖顶线结束、计分、暂停和离线启动。"
        )
        wrong_shape = {"proposal": {"summary": body}}
        with patch.object(client, "complete_json", side_effect=[wrong_shape, {"proposal": body}]) as complete:
            self.assertTrue(gateway.draft_proposal(board).startswith(body))
        self.assertEqual(2, complete.call_count)
        self.assertIn("proposal", json.loads(complete.call_args.kwargs["user"])["output_budget_recovery"])

        with patch.object(client, "complete_json", return_value={"proposal": "过短"}) as complete:
            with self.assertRaisesRegex(AgentExecutionError, "Proposal"):
                gateway.draft_proposal(board)
        self.assertEqual(2, complete.call_count)

    def test_local_fallback_changes_requirements_by_idea(self):
        gateway = RequirementGateway(OpenAICompatibleClient(LLMConfig(enabled=False)))
        common = {"constraints": "", "problem": "", "proposal_draft": "", "claims": [], "objections": [], "open_questions": [], "decisions": []}
        chat = gateway.prepare_draft({**common, "idea": "我想制作一个聊天社交系统"})
        lost = gateway.prepare_draft({**common, "idea": "我想制作一个校园失物招领系统"})
        self.assertNotEqual(
            [item["description"] for item in chat["requirements"]],
            [item["description"] for item in lost["requirements"]],
        )
        self.assertNotEqual(len(chat["requirements"]), len(lost["requirements"]))
        self.assertEqual("local-heuristic", chat["generation_source"])
        self.assertEqual("local-heuristic", lost["generation_source"])

    def test_local_fallback_preserves_explicit_checks_and_platform_is_not_the_domain(self):
        gateway = RequirementGateway(OpenAICompatibleClient(LLMConfig(enabled=False)))
        cases = (
            ("微信小程序中的原创翻牌小游戏。", "验收：翻牌匹配后增加1分。", "开始与重开游戏", "翻牌匹配后增加1分"),
            ("微信小程序会议室预约工具。", "验收：提交重复预约时提示冲突。", "查找时段并预约", "提交重复预约时提示冲突"),
            ("单人待办清单。输入标题新增待办。", "", "用户指定的业务行为", "输入标题新增待办"),
        )
        for idea, constraints, title, check in cases:
            with self.subTest(idea=idea):
                draft = gateway.prepare_draft({"idea": idea, "constraints": constraints, "decisions": []})
                self.assertIn(title, [item["title"] for item in draft["requirements"]])
                self.assertIn(check, [value for item in draft["requirements"] for value in item["acceptance"]])

    def test_local_fallback_keeps_accepted_feedback_without_turning_questions_into_checks(self):
        gateway = RequirementGateway(OpenAICompatibleClient(LLMConfig(enabled=False)))
        draft = gateway.prepare_draft({
            "idea": "即时通讯工具",
            "decisions": [],
            "feedback_writebacks": [
                {"content": "发送纯空格时提示“请输入内容并重试”，保留输入草稿。"},
                {"content": "如果没有账号，会显示注册入口吗？"},
            ],
        })
        checks = [check for item in draft["requirements"] for check in item["acceptance"]]
        self.assertIn("发送纯空格时提示“请输入内容并重试”，保留输入草稿", checks)
        self.assertFalse(any("注册入口吗" in check for check in checks))

    def test_normalize_requirements_keeps_string_constraints_whole(self):
        raw = [{
            "req_id": "REQ-01",
            "description": "用户可以登录。",
            "acceptance": ["登录成功后生成会话"],
            "constraints": "必须复用统一登录\n不得公开手机号",
        }, {
            "req_id": "REQ-02",
            "description": "用户可以发布信息。",
            "acceptance": ["发布成功后立即可见"],
            "constraints": ["仅校内实名用户"],
        }]
        normalized = RequirementGateway._normalize_requirements(raw)
        self.assertEqual(["必须复用统一登录", "不得公开手机号"], normalized[0]["constraints"])
        self.assertEqual(["仅校内实名用户"], normalized[1]["constraints"])

    def test_normalize_requirements_accepts_list_constraints(self):
        raw = [{
            "req_id": "REQ-01",
            "description": "用户可以登录。",
            "acceptance": ["登录成功后生成会话"],
            "constraints": ["仅校内实名用户", "控制成本"],
        }, {
            "req_id": "REQ-02",
            "description": "用户可以发布信息。",
            "acceptance": ["发布成功后立即可见"],
            "constraints": [],
        }]
        normalized = RequirementGateway._normalize_requirements(raw)
        self.assertEqual(["仅校内实名用户", "控制成本"], normalized[0]["constraints"])
        self.assertEqual([], normalized[1]["constraints"])

    def test_complete_json_records_stable_model_call_artifact(self):
        records = []
        client = OpenAICompatibleClient(
            LLMConfig(base_url="https://example.test", model="demo", api_key="secret", enabled=True),
            model_call_recorder=records.append,
        )
        payload = {
            "choices": [{"message": {"content": '{"requirements": []}'}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 5},
        }
        context = {"run_id": "RUN-LLM-1", "node_id": "PROPOSAL_REVIEW", "role": "产品经理"}
        with patch("backend.llm.urlopen", return_value=FakeResponse(payload)):
            first = client.complete_json(system="system", user="user", context=context)
            second = client.complete_json(system="system", user="user", context=context)
        self.assertEqual(first, second)
        self.assertEqual(2, len(records))
        self.assertEqual(records[0]["input_hash"], records[1]["input_hash"])
        self.assertEqual(records[0]["output_hash"], records[1]["output_hash"])
        self.assertEqual(canonical_hash({"system": "system", "user": "user"}), records[0]["input_hash"])
        self.assertEqual(canonical_hash(first), records[0]["output_hash"])
        self.assertEqual({"input_tokens": 12, "output_tokens": 5, "reasoning_tokens": 0}, records[0]["usage"])
        self.assertGreaterEqual(records[0]["latency_ms"], 0)
        self.assertEqual("success", records[0]["status"])
        self.assertEqual("RUN-LLM-1", records[0]["run_id"])

    def test_failed_call_is_recorded_and_original_exception_reraised(self):
        records = []
        client = OpenAICompatibleClient(
            LLMConfig(enabled=False),
            model_call_recorder=records.append,
        )
        with self.assertRaisesRegex(AgentExecutionError, "未启用或缺少 API Key"):
            client.complete_json(system="system", user="user", context={"run_id": "RUN-LLM-2"})
        self.assertEqual(1, len(records))
        self.assertEqual("failed", records[0]["status"])
        self.assertEqual("AgentExecutionError", records[0]["error_code"])
        self.assertIsNone(records[0]["output_hash"])
        self.assertRegex(records[0]["input_hash"], r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
