"""Compatibility uses the same contracts for all providers and all agent roles."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent))
from jsonschema import Draft202012Validator
from workflow_runtime.agent_output import (
    AGENT_OUTPUT_SCHEMAS, OutputCompatibilityError, adapt_output, parse_output, platform_operation_ids,
)
from backend.adapters import LocalAgentGateway, RequirementGateway
from backend.llm import LLMConfig, OpenAICompatibleClient


class OutputTests(unittest.TestCase):
    def test_all_agent_contracts_accept_json_fences_and_mixed_responses(self):
        samples = {
            "intake": {"open_questions": []},
            "diverge": {"claim": "价值", "reason": "理由", "evidence": "输入", "impact": "范围"},
            "roundtable": {"reply": "补充证据"},
            "guidance": {"suggestions": [{"objection_id": "O001", "plain_summary": "原因", "proposal": "方案", "check": "验收"}]},
            "critique": {"objections": [], "resolved_ids": [], "resolution_reasons": {}, "stance": {}},
            "proposal": {"proposal": "背景、目标和验收"},
            "review": {"stance": "Agree", "reason": "符合输入"},
            "objection_review": {"objection_id": "O001", "approved": False, "reason": "缺证据"},
            "requirements": {"requirements": [{"description": "新增", "acceptance": ["可保存"]}, {"description": "删除", "acceptance": ["可删除"]}]},
            "design": {"contract": {"operations": []}},
            "entity": {"entity": {"entity": "Task", "fields": []}},
            "semantic_review": {"status": "PASSED", "stance": "Agree", "reason": "一致", "risks": []},
            "test_plan": {"interface": {"name": "verify"}},
            "code": {"code": "function verify(input) { return input; }"},
            "code_file": {"path": "app.js", "content": "const title = '提醒';"},
            "file_runner": {"files": {"index.html": "<html></html>"}, "checks": []},
            "field_repair": {"value": "字段说明"},
        }
        self.assertEqual(set(samples), set(AGENT_OUTPUT_SCHEMAS))
        fence = chr(96) * 3
        for name, sample in samples.items():
            Draft202012Validator.check_schema(AGENT_OUTPUT_SCHEMAS[name])
            expected = adapt_output(sample, context={"output_contract": name})
            raw = json.dumps(sample, ensure_ascii=False)
            for provider, value in (
                ("qwen-json", raw), ("deepseek-markdown", fence + "json\n" + raw + "\n" + fence),
                ("openai-mixed", "生成如下\n" + fence + "json\n" + raw + "\n" + fence + "\n已完成"),
                ("encoded-json", json.dumps(raw)), ("wrapped", json.dumps({"result": sample})),
            ):
                with self.subTest(agent=name, provider=provider):
                    self.assertEqual(expected, adapt_output(value, context={"output_contract": name}))

    def test_markdown_fields_and_code_keep_schema_and_literal_source(self):
        self.assertEqual({"stance": "Agree", "reason": "通过"}, adapt_output(
            "## 立场\nAgree\n## 理由\n通过", context={"output_contract": "review"}))
        self.assertEqual({"stance": "Agree", "reason": "通过"}, adapt_output(
            "## stance\nAgree\n## reason\n通过", context={"output_contract": "review"}))
        self.assertIs(False, adapt_output("approved: false\nreason: 缺证据",
            context={"node_id": "OBJECTION_REVISION_REVIEW", "objection_id": "O001"})["approved"])
        fence = chr(96) * 3
        code = 'const payload = {"id": "模型文本"};'
        self.assertEqual({"path": "app.js", "content": code}, adapt_output(
            fence + "javascript\n" + code + "\n" + fence,
            context={"output_contract": "code_file"}, request={"file": "app.js"}))

    def test_invalid_ambiguous_or_truncated_data_is_rejected(self):
        with self.assertRaises(OutputCompatibilityError):
            adapt_output({"立场": "Agree", "stance": "Disagree", "reason": "冲突"},
                         context={"output_contract": "review"})
        for value in ('{"x":1,"x":2}', '{"x":NaN}', '{"outer":{"valid":true}', '说明 {"a":1} 然后 {"b":2}'):
            with self.subTest(value=value), self.assertRaises(OutputCompatibilityError):
                parse_output(value)
        with self.assertRaisesRegex(OutputCompatibilityError, "approved"):
            adapt_output({"objection_id": "O001", "approved": "false", "reason": "原因"},
                         context={"output_contract": "objection_review"})

    def test_platform_ids_and_references_are_not_model_allocated(self):
        checks = adapt_output({"files": {"app.js": "code"}, "checks": [{"target": "app.js"}]},
                              context={"output_contract": "file_runner"}, request={"required_test_ids": ["T-01"]})
        self.assertEqual("T-01", checks["checks"][0]["test_id"])
        result = adapt_output({"requirements": [
            {"req_id": "same", "description": "新增", "acceptance": ["可见"]},
            {"req_id": "same", "description": "删除", "acceptance": ["不可见"]},
        ]}, context={"output_contract": "requirements"})
        self.assertEqual(["REQ-01", "REQ-02"], [r["req_id"] for r in result["requirements"]])
        context = {"node_id": "OBJECTION_VERIFICATION_PLANNING", "planning_batch": 2}
        request = {"required_cases": [{"id": "TC-03"}, {"id": "TC-04"}]}
        result = adapt_output({"cases": [{"objective": "a", "steps": ["操作"], "input": {}, "expected": True}, {"id": "provider-id", "objective": "b", "steps": ["操作"], "input": {}, "expected": False}]}, context=context, request=request)
        self.assertEqual(["TC-03", "TC-04"], [c["id"] for c in result["cases"]])
        with self.assertRaises(OutputCompatibilityError):
            adapt_output({"cases": [{"id": "TC-01"}, {"id": "TC-02"}]}, context=context, request=request)
        contract = {"operations": [{"op_id": "invented", "method": "POST", "path": "/tasks",
                     "request_fields": [{"bound_ref": "invented.request.title"}]}],
                    "field_bounds": {"invented.request.title": {"operation_ref": "invented"}}}
        result = platform_operation_ids(contract)
        assigned = result["operations"][0]["op_id"]
        self.assertNotEqual("invented", assigned)
        self.assertEqual(assigned, result["field_bounds"][assigned + ".request.title"]["operation_ref"])
        self.assertEqual(result, platform_operation_ids(result, {assigned}))
        other = json.loads(json.dumps(contract).replace("invented", "different"))
        self.assertEqual(assigned, platform_operation_ids(other)["operations"][0]["op_id"])
        omitted = {"operations": [{"method": "GET", "path": "/tasks"}]}
        self.assertTrue(platform_operation_ids(omitted)["operations"][0]["op_id"].startswith("OP-"))

    def test_gateway_uses_common_adapter_even_with_custom_model_client(self):
        client = OpenAICompatibleClient(LLMConfig(api_key="offline", enabled=True))
        gateway = LocalAgentGateway(client)
        with patch.object(client, "complete_json", return_value="reply: 已核对输入"):
            reply = gateway.roundtable_reply({"run_id": "RUN-TEST", "idea": "任务"}, "产品经理",
                                            action="follow_up", content="如何验收", claim=None)
        self.assertEqual("已核对输入", reply["reply"])
        with patch.object(client, "complete_json", return_value="stance: Agree\nreason: 输入已覆盖"):
            result = gateway.review_proposal({"run_id": "RUN-TEST"})
        self.assertEqual(4, len(result))
        self.assertEqual(["Agree"] * 4, [item["stance"] for item in result])
