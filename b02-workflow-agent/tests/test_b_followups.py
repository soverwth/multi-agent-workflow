"""B 对 A 的新增修改要求：动态澄清、模型可插拔、意见写回、R1 终态、语义评审、可视化证据。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
for candidate in (ROOT, REPO / "b03"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from backend.adapters import ROLES, LocalAgentGateway, RequirementGateway  # noqa: E402
from backend.controller import DiscussionController  # noqa: E402
from backend.errors import AgentExecutionError, InvalidTransition  # noqa: E402
from backend.phase_bridge import apply_semantic_review, r1_to_design_spec  # noqa: E402
from backend.specification_review import design_document  # noqa: E402
from backend.store import BlackboardStore  # noqa: E402
from b03_implementation.baseline_history import BaselineHistory  # noqa: E402
from b03_implementation.conversation import ConversationStore  # noqa: E402


class FakeLLM:
    def __init__(self):
        self.calls = []

    def enabled(self):
        return True

    def complete_json(self, *, system, user, context=None):
        import json

        payload = json.loads(user)
        role = (context or {}).get("role")
        self.calls.append({"system": system, "user": user, "context": context})
        if "软件工程需求分析 Agent" in system:
            return {
                "requirements": [
                    {
                        "req_id": "REQ-01",
                        "title": "发布失物信息",
                        "description": "用户可以发布并查询物品信息。",
                        "priority": "Must",
                        "actor": "发布者",
                        "preconditions": ["发布者已登录"],
                        "main_flow": ["填写物品标题并提交", "保存并返回物品编号"],
                        "exception_flows": ["标题缺失时提示修改"],
                        "acceptance": ["标题不超过 80 字且必填", "发布后可以按编号查询"],
                        "constraints": ["仅使用测试账号"] if payload.get("user_context") else [],
                    },
                    {
                        "req_id": "REQ-02",
                        "description": "用户可以提交认领申请并保护联系方式。",
                        "priority": "Must",
                        "acceptance": ["未授权用户不能查看联系方式", "申请状态变化可追踪"],
                    },
                ],
                "scope": {"goals": ["让用户查询失物"], "target_users": ["校内用户"], "out_of_scope": ["跨校信息交换"]},
                "open_questions": ["待明确物品照片数上限"],
            }
        if "需求分析 Agent" in system:
            answers = payload.get("answers") or []
            return {
                "problem": "围绕校园失物招领形成可评审 MVP",
                "assumptions": ["使用频率待验证"],
                "open_questions": [f"第 {len(answers) + 1} 轮：请确认隐私边界与失败处理要求。"],
                "needs_more_context": len(answers) < 1,
            }
        if "独立发散" in system:
            return {
                "claim": f"{role} 的独立范围建议",
                "reason": "只依据输入和本角色职责形成观点。",
                "evidence": "当前只有用户输入，没有外部事实证据。",
                "assumptions": ["首期范围仍需验证"],
                "impact": "影响 Proposal 的范围和验证计划。",
            }
        if (context or {}).get("node_id") == "OBJECTION_GUIDANCE":
            return {"suggestions": [{
                "objection_id": item["objection_id"],
                "plain_summary": "要看看用户能否顺利走完核心流程。",
                "proposal": "先用测试账号走一遍最小流程，保留实际使用频率作为待验证假设。",
                "check": "上线前核对试用日志与访谈记录。",
            } for item in payload["objections"]]}
        if (context or {}).get("node_id") == "DISCUSSION_SCOPE":
            return {"scope": "先用测试账号走通发布、查询和认领。", "decisions": [{
                "objection_ids": [item["objection_id"] for item in payload["objections"]],
                "disposition": "defer",
                "change": "首版仅开放测试账号。真实使用覆盖率单独验证。",
                "check": "正式开放前核对真实试用日志和访谈记录。",
            }]}
        if "结构化批判" in system:
            round_number = int(payload.get("round") or 1)
            resolving = round_number > 1
            owned_ids = [
                item["objection_id"] for item in payload.get("objections", [])
                if item.get("status") == "open" and item.get("guidance") and item["raised_by"] == role
            ] if resolving else []
            return {
                "objections": [] if resolving or role != "质疑者" else [{
                    "target_id": "C001",
                    "category": "fact",
                    "content": "目标用户与使用频率缺少事实证据。",
                    "severity": "medium",
                    "evidence": "当前没有用户调研记录。",
                    "status": "open",
                }],
                "resolved_ids": owned_ids,
                "resolution_reasons": dict.fromkeys(owned_ids, "原型范围限定为测试账号，使用频率留待上线前核实。"),
                "stance": {
                    "stance": "Agree" if resolving else "Conditional",
                    "reason": "上一轮异议已回应。" if resolving else "需要补充验证条件。",
                },
            }
        if "Proposal 起草 Agent" in system:
            return {"proposal": "背景与目标：形成可验证的校园失物招领最小流程。MVP：发布、查询和认领。风险：隐私、越权与错误状态。验证计划：以验收条件、角色评审和失败用例核对结果，保留未验证假设。"}
        if "独立审阅 Proposal" in system:
            return {"stance": "Agree", "reason": f"{role} 已阅读方案、异议和决定，确认满足本角色审阅要求。"}
        if "设计契约细化" in system:
            operations = []
            data_model = []
            for requirement in payload["requirements"]:
                req_id = requirement["req_id"]
                request_fields = [{
                    "name": "title", "type": "string", "required": True,
                    "bounds": {"min_length": 1, "max_length": 80}, "source": "acceptance",
                }]
                response_fields = [
                    {"name": "id", "type": "string"},
                    {"name": "title", "type": "string"},
                    {"name": "status", "type": "string"},
                ]
                operations.append({
                    "op_id": f"OP-{req_id}", "name": f"manage{req_id.replace('-', '')}",
                    "method": "POST", "path": f"/api/items/{req_id.lower()}",
                    "authenticated": True, "req_refs": [req_id],
                    "request_fields": request_fields, "response_fields": response_fields,
                    "required": ["title"], "status": 201, "data": "object",
                })
                data_model.append({
                    "entity": f"Item{req_id.replace('-', '')}", "req_refs": [req_id],
                    "fields": [
                        {"name": "id", "type": "string", "pk": True},
                        {"name": "title", "type": "string", "pk": False},
                        {"name": "status", "type": "string", "pk": False},
                    ],
                    "relations": [], "indexes": ["id", "status"],
                })
            return {
                "contract": {
                    "operations": operations,
                    "errors": {"ITEM_INVALID": 400, "ITEM_NOT_FOUND": 404},
                    "field_bounds": {"title": {
                        "type": "string", "min_length": 1, "max_length": 80,
                        "required": True, "source": "acceptance",
                    }},
                    "response_envelope": {
                        "data": "object|null",
                        "error": {"code": "string", "message": "string"}, "meta": {},
                    },
                    "data_model": data_model,
                    "nonfunctional": ["所有写接口需鉴权", "状态变化保留审计记录"],
                },
                "summary": "补齐具体字段、状态与错误契约。",
            }
        if "设计语义评审" in system:
            return {
                "status": "PASSED",
                "stance": "Agree",
                "reason": f"{role} 已复核语义一致性。",
                "summary": "需求、设计条目与接口契约一致。",
                "risks": [],
            }
        raise AssertionError(f"未预期的模型调用：{system[:40]}")


class BFollowUpTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=ROOT)
        data_dir = Path(self.temporary.name) / "data"
        data_dir.mkdir(parents=True)
        self.llm = FakeLLM()
        self.conversation = ConversationStore(data_dir / "conversation.db")
        self.history = BaselineHistory(data_dir / "baseline-history.db")
        self.controller = DiscussionController(
            BlackboardStore(data_dir),
            agents=LocalAgentGateway(self.llm),
            on_event=None,
            conversation=self.conversation,
            baseline_history=self.history,
        )

    def tearDown(self):
        self.temporary.cleanup()

    def completed_run(self, mode="full", idea="构建校园失物招领平台"):
        run = self.controller.create_run(idea, "隐私与失败路径必须可验证", mode=mode)
        return self.controller.run_until_control_point(run["run_id"])

    def test_dynamic_clarification_uses_previous_answer(self):
        run = self.controller.create_run("构建校园失物招领平台")
        first = self.controller.clarify(run["run_id"])
        second = self.controller.clarify(run["run_id"], "首期只允许校内实名用户使用。")
        self.assertIn("第 1 轮", first["blackboard"]["open_questions"][0])
        self.assertIn("第 2 轮", second["blackboard"]["open_questions"][0])
        self.assertEqual(2, len(second["blackboard"]["clarification_history"]))
        self.assertTrue(all(item["generation_source"] == "llm" for item in second["blackboard"]["clarification_history"]))

    def test_pluggable_model_source_is_recorded(self):
        run = self.controller.create_run("构建校园失物招领平台")
        run = self.controller.step(run["run_id"])
        self.assertEqual("llm", run["blackboard"]["generation_sources"]["request_framing"])
        self.assertTrue(any(call["context"].get("role") == "产品经理" for call in self.llm.calls))

    def test_user_feedback_has_response_and_concrete_writeback(self):
        run = self.controller.create_run("构建校园失物招领平台")
        self.controller.add_message(run["run_id"], "隐私范围应覆盖公开列表字段。")
        run = self.controller.step(run["run_id"])
        decision = run["blackboard"]["decisions"][-1]
        self.assertIn("已收到用户意见", decision["response"])
        self.assertTrue(decision["applied_to"].startswith("BL-"))
        self.assertEqual(
            decision["applied_to"],
            self.conversation.list(run["run_id"])[0]["applied_to"],
        )
        run = self.controller.run_until_control_point(run["run_id"])
        spec = r1_to_design_spec(run, self.history)
        self.assertEqual(spec["baseline"]["baseline_id"], decision["applied_to"])

    def test_architect_proposes_before_roles_review_and_requirements_receive_user_feedback(self):
        self.controller.requirements = RequirementGateway(self.llm)
        run_id = self.controller.create_run("构建校园失物招领平台")["run_id"]
        feedback = "首期演示仅使用测试账号。"
        self.controller.add_message(run_id, feedback)
        run = self.controller.run_until_control_point(run_id)
        self.assertEqual("COMPLETED", run["status"])
        objection = run["blackboard"]["objections"][0]
        self.assertIn("试用日志", objection["guidance"]["check"])
        self.assertEqual("responded", objection["status"])
        self.assertIn("真实试用日志", objection["verification_needed"])
        self.assertIn("质疑者复核", objection["response"])
        events = [event["type"] for event in run["events"]]
        self.assertLess(events.index("OBJECTION_GUIDANCE_PREPARED"), events.index("CRITIQUE_LOOP"))
        self.assertNotIn("WAITING_HUMAN", [event["after"]["status"] for event in run["events"]])
        requirement_call = next(call for call in self.llm.calls if "软件工程需求分析 Agent" in call["system"])
        self.assertIn(feedback, json.loads(requirement_call["user"])["user_context"])
        r1 = run["blackboard"]["r1"]
        self.assertIn("待明确物品照片数上限", r1["scope"]["open_questions"])
        self.assertIn(objection["verification_needed"], r1["scope"]["open_questions"])
        self.assertIn("填写物品标题并提交", r1["requirements"][0]["main_flow"])
        proposal_review = next(call for call in self.llm.calls if "独立审阅 Proposal" in call["system"])
        self.assertIn("标题缺失时提示修改", json.loads(proposal_review["user"])["requirements_draft"]["requirements"][0]["exception_flows"])
        spec = r1_to_design_spec(run, self.history)
        self.assertEqual(r1["sha256"], spec["baseline"]["r1_sha256"])
        self.assertIn("仅使用测试账号", spec["requirements"][0]["constraints"])

    def test_reconsider_uses_existing_discussion_and_rejects_stale_request(self):
        run_id = self.controller.create_run("构建设备预约工具", max_rounds=1)["run_id"]
        stopped = self.controller.run_until_control_point(run_id)
        self.assertEqual("STOPPED", stopped["status"])
        self.assertIsNone(stopped["blackboard"]["r1"])
        event_id = stopped["events"][-1]["event_id"]
        completed = self.controller.recover(run_id, event_id)
        self.assertEqual("COMPLETED", completed["status"])
        self.assertEqual(stopped["events"], completed["events"][:len(stopped["events"])])
        self.assertEqual(2, completed["max_rounds"])
        self.assertTrue(self.controller.replay(run_id)["passed"])
        with self.assertRaisesRegex(InvalidTransition, "状态已更新"):
            self.controller.recover(run_id, event_id)

    def test_unavailable_scope_stops_early_and_can_review_a_shared_scope_with_new_context(self):
        """整合失败时不能空转到轮数上限；补充信息后可以复审共享方案并完成。"""
        original = self.llm.complete_json
        legacy = True
        initial = "首版必须保留发布与搜索。"
        revised = "首版仅使用测试账号，正式接入与真实使用验证延后。"

        def response(**kwargs):
            context = kwargs["context"]
            user = json.loads(kwargs["user"])
            if context.get("node_id") == "DISCUSSION_SCOPE" and legacy:
                return {"scope": "", "decisions": []}
            result = original(**kwargs)
            if context.get("node_id") != "CRITIQUE":
                return result
            if user["round"] == 1 and context["role"] == "产品经理":
                result["objections"] = [{
                    "target_id": "C002", "category": "fact", "severity": "high", "status": "open",
                    "content": "试点覆盖率尚无数据，启动时应控制真实用户范围。",
                    "evidence": "没有试点来源。",
                }]
            if user["round"] > 1:
                result["objections"] = [{"same_issue_as": "O001"}]
                if context["role"] == "产品经理" and revised not in user["user_context"]:
                    result["stance"] = {"stance": "Disagree", "reason": "首版用户范围尚未确定。"}
            return result

        run_id = self.controller.create_run("构建校园失物招领平台", max_rounds=5)["run_id"]
        self.controller.add_message(run_id, initial)
        with patch.object(self.llm, "complete_json", side_effect=response):
            stopped = self.controller.run_until_control_point(run_id)
            # 整合失败 → 第 2 轮立即停下（而非空转到 max_rounds=5），并说明原因。
            self.assertEqual(("STOPPED", 2), (stopped["status"], stopped["round"]))
            self.assertEqual("DISCUSSION_SCOPE_STOPPED", stopped["events"][-1]["type"])
            self.assertEqual(1, len([e for e in stopped["events"] if e["type"] == "DISCUSSION_SCOPE_UNAVAILABLE"]))
            # 确定性失败：不补信息不能复审；重复已有信息也不算新信息。
            with self.assertRaisesRegex(InvalidTransition, "新的首版范围"):
                self.controller.recover(run_id, stopped["events"][-1]["event_id"])
            self.controller.add_message(run_id, initial)
            with self.assertRaisesRegex(InvalidTransition, "新的首版范围"):
                self.controller.recover(run_id, stopped["events"][-1]["event_id"])

            # 补充真正新的范围后复审：模型已能整合，但产品经理尚未看到修订后的范围。
            legacy = False
            self.controller.add_message(run_id, "首版范围先按演示口径收窄。")
            reviewed = self.controller.recover(run_id, stopped["events"][-1]["event_id"])
            self.assertEqual(("STOPPED", 3), (reviewed["status"], reviewed["round"]))
            self.assertEqual("DISCUSSION_REVIEW_STOPPED", reviewed["events"][-1]["type"])
            self.assertEqual(["open", "open"], [item["status"] for item in reviewed["blackboard"]["objections"]])
            self.assertIsNone(reviewed["blackboard"]["r1"])
            self.assertEqual(stopped["events"], reviewed["events"][:len(stopped["events"])])

            # 复审后仍有异议：不补信息不能再次复审；补充修订后完成。
            with self.assertRaisesRegex(InvalidTransition, "新的首版范围"):
                self.controller.recover(run_id, reviewed["events"][-1]["event_id"])
            self.controller.add_message(run_id, revised)
            completed = self.controller.recover(run_id, reviewed["events"][-1]["event_id"])

        self.assertEqual((run_id, "COMPLETED", 4), (completed["run_id"], completed["status"], completed["round"]))
        items = completed["blackboard"]["objections"]
        self.assertEqual(["responded", "responded"], [item["status"] for item in items])
        self.assertEqual(items[0]["resolution_ref"], items[1]["resolution_ref"])
        self.assertIn(items[0]["verification_needed"], completed["blackboard"]["r1"]["scope"]["open_questions"])
        self.assertTrue(self.controller.replay(run_id)["passed"])

    def test_bad_critique_schema_retries_only_the_failed_role(self):
        original = self.llm.complete_json
        attempts = []

        def response(**kwargs):
            context = kwargs.get("context") or {}
            if context.get("node_id") == "CRITIQUE":
                payload = json.loads(kwargs["user"])
                attempts.append((context["role"], bool(payload.get("schema_error"))))
                if payload["round"] == 1 and context["role"] == "用户研究员" and not payload.get("schema_error"):
                    return {"objections": {}}
            return original(**kwargs)

        with patch.object(self.llm, "complete_json", side_effect=response):
            run = self.completed_run()
        self.assertEqual("COMPLETED", run["status"])
        self.assertEqual([("用户研究员", True)], [attempt for attempt in attempts if attempt[1]])

    def test_critique_accepts_a_flat_stance_without_optional_closures(self):
        original = self.llm.complete_json
        calls = []

        def response(**kwargs):
            context = kwargs["context"]
            payload = json.loads(kwargs["user"])
            if context.get("node_id") == "CRITIQUE" and context["role"] == "用户研究员" and payload["round"] == 1:
                calls.append(payload.get("schema_error"))
                return {"objections": [], "stance": "Conditional", "reason": "需要核验预约限制。"}
            return original(**kwargs)

        with patch.object(self.llm, "complete_json", side_effect=response):
            run = self.completed_run()
        self.assertEqual("COMPLETED", run["status"])
        self.assertEqual([None], calls)

    def test_blocked_critique_reuses_valid_roles_and_continues(self):
        original = self.llm.complete_json
        attempts = []
        invalid = True

        def response(**kwargs):
            context = kwargs["context"]
            if context.get("node_id") == "CRITIQUE":
                payload = json.loads(kwargs["user"])
                attempts.append((payload["round"], context["role"]))
                if invalid and context["role"] == "用户研究员":
                    return {"stance": {"stance": "Agree", "reason": "可继续。"}}
            return original(**kwargs)

        run_id = self.controller.create_run("构建设备预约工具")["run_id"]
        with patch.object(self.llm, "complete_json", side_effect=response):
            blocked = self.controller.run_until_control_point(run_id)
            self.assertEqual(("BLOCKED", "CRITIQUE"), (blocked["status"], blocked["stage"]))
            self.assertIn("objections", blocked["failure"]["message"])
            checkpoint = self.controller.get(run_id)["blackboard"]["critique_checkpoint"]
            self.assertEqual(set(ROLES) - {"用户研究员"}, set(checkpoint["roles"]))
            self.assertIsNone(blocked["blackboard"]["r1"])

            invalid = False
            attempts.clear()
            recovered = self.controller.recover(run_id, blocked["events"][-1]["event_id"])

        self.assertEqual((run_id, "COMPLETED"), (recovered["run_id"], recovered["status"]))
        self.assertEqual([(1, "用户研究员")], [attempt for attempt in attempts if attempt[0] == 1])
        self.assertNotIn("critique_checkpoint", recovered["blackboard"])
        self.assertIsNotNone(recovered["blackboard"]["r1"])
        self.assertEqual(blocked["events"], recovered["events"][:len(blocked["events"])])
        self.assertTrue(self.controller.replay(run_id)["passed"])

    def test_scope_consolidation_failure_is_visible_as_an_event(self):
        """整合失败不能静默：立即停下、留下可见原因，补充信息后可恢复并完成。"""
        original = self.llm.complete_json
        outcomes = iter(("invalid_ids", "llm_error"))

        def response(**kwargs):
            context = kwargs["context"]
            if context.get("node_id") == "DISCUSSION_SCOPE":
                outcome = next(outcomes, "ok")
                if outcome == "invalid_ids":
                    return {"scope": "首版范围。", "decisions": [{
                        "objection_ids": ["O999"], "disposition": "adopt", "change": "做法", "check": "验证",
                    }]}
                if outcome == "llm_error":
                    raise AgentExecutionError("大模型 API 连接失败")
            return original(**kwargs)

        run_id = self.controller.create_run("构建校园失物招领平台", max_rounds=4)["run_id"]
        with patch.object(self.llm, "complete_json", side_effect=response):
            # 第 1 轮批判前尚无开放异议，不触发整合；第 2 轮整合引用了不存在的编号
            # → 立即停下，不空转到 max_rounds=4。
            stopped = self.controller.run_until_control_point(run_id)
            self.assertEqual(("STOPPED", 2), (stopped["status"], stopped["round"]))
            self.assertEqual("DISCUSSION_SCOPE_STOPPED", stopped["events"][-1]["type"])
            unavailable = [e for e in stopped["events"] if e["type"] == "DISCUSSION_SCOPE_UNAVAILABLE"]
            self.assertEqual(1, len(unavailable))
            self.assertIn("不存在的异议编号", unavailable[0]["payload"]["reason"])
            self.assertGreaterEqual(unavailable[0]["payload"]["open_count"], 1)

            # 整合失败后，不加新信息不能复审（否则就是用户遇到的死循环）。
            with self.assertRaisesRegex(InvalidTransition, "新的首版范围"):
                self.controller.recover(run_id, stopped["events"][-1]["event_id"])

            # 补充信息后恢复：第 3 轮 LLM 报错（暂时性）→ 停下但原因可见。
            self.controller.add_message(run_id, "首版先用测试账号走通核心流程。")
            transient = self.controller.recover(run_id, stopped["events"][-1]["event_id"])
            self.assertEqual(("STOPPED", 3), (transient["status"], transient["round"]))
            self.assertEqual("DISCUSSION_SCOPE_STOPPED", transient["events"][-1]["type"])

            # 暂时性故障不需要新信息，直接重试即可：第 4 轮整合成功并完成。
            completed = self.controller.recover(run_id, transient["events"][-1]["event_id"])
        self.assertEqual("COMPLETED", completed["status"])
        unavailable = [e for e in completed["events"] if e["type"] == "DISCUSSION_SCOPE_UNAVAILABLE"]
        proposed = [e for e in completed["events"] if e["type"] == "DISCUSSION_SCOPE_PROPOSED"]
        self.assertEqual(2, len(unavailable))
        self.assertIn("连接失败", unavailable[1]["payload"]["reason"])
        self.assertTrue(unavailable[1]["payload"]["transient"])
        self.assertFalse(unavailable[0]["payload"]["transient"])
        self.assertEqual(1, len(proposed))
        self.assertIn("covering", proposed[0]["payload"])
        self.assertTrue(self.controller.replay(run_id)["passed"])

    def test_persistent_transient_scope_failure_stops_retrying(self):
        """整合模型持续不可用时，直接重试有上限，超过后要求检查配置或补充信息。"""
        original = self.llm.complete_json

        def response(**kwargs):
            if (kwargs["context"] or {}).get("node_id") == "DISCUSSION_SCOPE":
                raise AgentExecutionError("大模型 API 连接失败")
            return original(**kwargs)

        run_id = self.controller.create_run("构建校园失物招领平台", max_rounds=5)["run_id"]
        with patch.object(self.llm, "complete_json", side_effect=response):
            run = self.controller.run_until_control_point(run_id)
            self.assertEqual(("STOPPED", 2), (run["status"], run["round"]))
            for _ in range(2):
                run = self.controller.recover(run_id, run["events"][-1]["event_id"])
                self.assertEqual("DISCUSSION_SCOPE_STOPPED", run["events"][-1]["type"])
            self.assertEqual(4, run["round"])
            with self.assertRaisesRegex(InvalidTransition, "连续多次不可用"):
                self.controller.recover(run_id, run["events"][-1]["event_id"])
        self.assertEqual(3, len([e for e in run["events"] if e["type"] == "DISCUSSION_SCOPE_UNAVAILABLE"]))

    def _nitpicking_model(self, *, stance_per_round=None, severity="medium", close_scoped=True):
        """模拟爱挑刺的思考模型：每轮关闭经 scope 整合的旧异议，但总能再提新细节。

        这是 2026-12-03 用 GLM-5.3-FlashX 真实观察到的模式（RUN-5394645CA5）：
        开放数 8→4→5→2 持续下降却永不为零，四位角色全部 Conditional。
        ``close_scoped=False`` 模拟持反对立场的角色：不把任何异议放进 resolved_ids。
        """
        original = self.llm.complete_json
        counter = {"n": 0}

        def response(**kwargs):
            context = kwargs["context"] or {}
            if context.get("node_id") != "CRITIQUE":
                return original(**kwargs)
            payload = json.loads(kwargs["user"])
            round_number = int(payload.get("round") or 1)
            stance = (stance_per_round or {}).get(round_number, "Conditional")
            scoped = []
            if close_scoped and stance in ("Agree", "Conditional") and payload.get("discussion_scope"):
                scoped = [
                    item["objection_id"] for item in payload.get("objections", [])
                    if item.get("status") == "open" and item.get("guidance") and item["raised_by"] == context["role"]
                ]
            objection = None
            if round_number == 1 and context["role"] == "质疑者":
                # 第 1 轮：质疑者提出 2 条，形成初始开放异议。
                objection = [{
                    "target_id": "C001", "category": "fact", "severity": severity, "status": "open",
                    "content": "目标用户与使用频率缺少事实证据。", "evidence": "当前没有用户调研记录。",
                }, {
                    "target_id": "C001", "category": "tradeoff", "severity": severity, "status": "open",
                    "content": "首版范围与验证成本未明确取舍。", "evidence": "没有验收阈值。",
                }]
            elif round_number == 2 and context["role"] == "产品经理":
                # 第 2 轮：整合关闭了 2 条旧异议，只剩产品经理挑出 1 条新细节 → 2 → 1，下降 50%。
                counter["n"] += 1
                objection = [{
                    "target_id": "C001", "category": "fact", "severity": severity, "status": "open",
                    "content": f"第 {round_number} 轮细节缺口 {counter['n']}：阈值数值未书面锁定。",
                    "evidence": "决策文档只写了口径，没有数值。",
                }]
            elif round_number > 2:
                # 之后每轮只再挑 1 条，开放数持平于 1，仍有条件收敛（≤ 上一轮的 50% 会在 1→1 时不满足，
                # 但此时已在第 2 轮收敛，不会走到这里）。
                counter["n"] += 1
                objection = [{
                    "target_id": "C001", "category": "fact", "severity": severity, "status": "open",
                    "content": f"第 {round_number} 轮细节缺口 {counter['n']}。",
                    "evidence": "决策文档只写了口径。",
                }]
            return {
                "objections": objection or [], "resolved_ids": scoped,
                "resolution_reasons": dict.fromkeys(scoped, "认可整合方案的做法与验证条件。"),
                "stance": {"stance": stance, "reason": "方案可执行，剩余细节待补齐。" if stance != "Disagree" else "首版范围尚未确定。"},
            }

        return response

    def test_discussion_ignores_closed_objection_repeats_and_keeps_new_evidence(self):
        original = self.llm.complete_json
        objection = {
            "target_id": "C001", "category": "fact", "severity": "high", "status": "open",
            "content": "终局需要明确重开入口。", "evidence": "旧验收稿没有写明入口。",
        }
        for label, repeated, expected in (
            ("引用原编号", {"same_issue_as": "O001"}, "COMPLETED"),
            ("原样重复", objection, "COMPLETED"),
            ("有新证据", {**objection, "same_issue_as": "O001", "evidence": "最新实现的终局界面缺少重开按钮。"}, "STOPPED"),
        ):
            with self.subTest(case=label):
                def response(**kwargs):
                    result = original(**kwargs)
                    node = kwargs["context"]["node_id"]
                    if node == "DISCUSSION_SCOPE":
                        for decision in result["decisions"]:
                            decision["disposition"] = "adopt"
                    if node == "CRITIQUE" and kwargs["context"]["role"] == "质疑者":
                        round_number = json.loads(kwargs["user"])["round"]
                        new_by_round = {
                            1: objection,
                            2: {**objection, "content": "暂停计时规则待确定。"},
                            3: repeated,
                        }
                        result["objections"] = [new_by_round[round_number]]
                    return result

                run_id = self.controller.create_run("构建离线方块小游戏", "通过按钮重开", max_rounds=3)["run_id"]
                with patch.object(self.llm, "complete_json", side_effect=response):
                    run = self.controller.run_until_control_point(run_id)
                self.assertEqual(expected, run["status"], run.get("failure"))
                statuses = [objection["status"] for objection in run["blackboard"]["objections"]]
                if expected == "COMPLETED":
                    self.assertEqual(["resolved", "resolved"], statuses)
                else:
                    self.assertEqual(["resolved", "resolved", "open"], statuses)
                    self.assertIsNone(run["blackboard"]["r1"])

    def test_conditional_convergence_defers_remaining_objections_and_proceeds(self):
        """开放数持续下降 + 全员 Conditional + 无 high → 带条件收敛，剩余异议转为待验证。"""
        run_id = self.controller.create_run("构建校园失物招领平台", max_rounds=5)["run_id"]
        with patch.object(self.llm, "complete_json", side_effect=self._nitpicking_model()):
            run = self.controller.run_until_control_point(run_id)
        self.assertEqual("COMPLETED", run["status"])
        converged = next(e for e in run["events"] if e["type"] == "DISCUSSION_CONVERGED")
        self.assertTrue(converged["payload"]["conditional"])
        self.assertGreaterEqual(len(converged["payload"]["deferred"]), 1)
        self.assertNotIn("open", {item["status"] for item in run["blackboard"]["objections"]})
        deferred_items = [item for item in run["blackboard"]["objections"] if item["status"] == "deferred"]
        self.assertEqual(converged["payload"]["deferred"], [item["objection_id"] for item in deferred_items])
        for item in deferred_items:
            self.assertTrue(item["verification_needed"], "带条件放行的异议必须带验证条件进入 R1")
            self.assertTrue(item["resolution_ref"])
        decision = next(d for d in run["blackboard"]["decisions"] if d["kind"] == "conditional_convergence")
        self.assertTrue(decision["verification_needed"])
        # 第 2 轮开放数应显著低于第 1 轮 → 不该拖到轮数上限。
        self.assertLessEqual(run["round"], 3, "有条件收敛不该拖到轮数上限")
        self.assertTrue(self.controller.replay(run_id)["passed"])

    def test_conditional_convergence_is_refused_when_roles_disagree_or_high_remains(self):
        """有角色 Disagree、或仍有 high 异议时不能放行——避免把真阻断当成细节。"""
        for label, kwargs in (
            ("disagree", {"stance_per_round": {1: "Conditional", 2: "Disagree", 3: "Conditional"}}),
            ("high", {"severity": "high"}),
        ):
            with self.subTest(label):
                run_id = self.controller.create_run("构建校园失物招领平台", max_rounds=3)["run_id"]
                with patch.object(self.llm, "complete_json", side_effect=self._nitpicking_model(**kwargs)):
                    run = self.controller.run_until_control_point(run_id)
                self.assertEqual("STOPPED", run["status"], f"{label} 不应有条件收敛")
                self.assertNotIn("DISCUSSION_CONVERGED", [e["type"] for e in run["events"]])
                self.assertNotIn("deferred", {item["status"] for item in run["blackboard"]["objections"]})

    def test_conditional_convergence_requires_shrinking_open_count(self):
        """开放数不降反升（模型越审越多、不关闭任何异议）时不能放行，必须停下来交给人。"""
        run_id = self.controller.create_run("构建校园失物招领平台", max_rounds=4)["run_id"]
        with patch.object(self.llm, "complete_json", side_effect=self._nitpicking_model(close_scoped=False)):
            run = self.controller.run_until_control_point(run_id)
        self.assertEqual("STOPPED", run["status"])
        self.assertNotIn("DISCUSSION_CONVERGED", [e["type"] for e in run["events"]])
        self.assertIn("open", {item["status"] for item in run["blackboard"]["objections"]})
        self.assertNotIn("deferred", {item["status"] for item in run["blackboard"]["objections"]})

    def test_conditional_convergence_open_count_thresholds(self):
        """数值边界：持续下降放行；基数小时持平也放行；基数大时持平不放行。

        实测 GLM 序列 8→4→5→2→2：最后一轮已有角色 Agree、其余为可低成本补齐的 medium，
        2→2 持平应当放行；而 6→6 这种持平说明还没收敛，必须继续或交给人。
        """
        evaluator = self.controller.evaluator

        def board(n_open: int, stances=None) -> dict:
            return {
                "objections": [
                    {"objection_id": f"O{i:03d}", "status": "open", "severity": "medium", "category": "fact", "round": 3}
                    for i in range(n_open)
                ],
                "stances": stances or [{"role": role, "stance": "Conditional", "reason": "细节待补齐。"} for role in ROLES],
            }

        cases = [
            (8, 2, 2, True, "下降放行"),
            (2, 2, 2, True, "低基数持平放行"),
            (2, 1, 2, True, "低基数继续下降放行"),
            (6, 6, 6, False, "高基数持平不放行"),
            (2, 3, 2, False, "低基数反弹不放行"),
            (2, 1, 0, False, "本轮未处置任何异议不放行（整合失败后各自为政）"),
        ]
        for previous, current, addressed, expected, label in cases:
            with self.subTest(label):
                verdict = evaluator.evaluate_discussion(board(current), 3, previous, addressed)
                self.assertEqual(expected, verdict["conditional_convergence"], verdict["conditional_reason"])
        # 不放行时必须给出可读原因，便于回溯为什么没收敛。
        verdict = evaluator.evaluate_discussion(board(6), 3, 6, 6)
        self.assertIn("未显著下降", verdict["conditional_reason"])
        verdict = evaluator.evaluate_discussion(board(1), 3, 1, 0)
        self.assertIn("未处置", verdict["conditional_reason"])
        # 一名角色 Agree、其余 Conditional 也放行——比全员 Conditional 更强的共识。
        stances = [{"role": role, "stance": "Agree" if role == "用户研究员" else "Conditional", "reason": "ok"} for role in ROLES]
        self.assertTrue(evaluator.evaluate_discussion(board(2, stances), 3, 2, 2)["conditional_convergence"])

    def test_fast_modes_publish_r1_and_design_spec(self):
        for mode in ("simplified", "minimal"):
            with self.subTest(mode=mode):
                run = self.completed_run(mode=mode)
                self.assertIsNotNone(run["blackboard"]["r1"])
                self.assertEqual("CONFIRMED", run["blackboard"]["r1"]["status"])
                spec = r1_to_design_spec(run, self.history)
                self.assertEqual("PASSED", spec["design_review"]["structural_status"])
                self.assertEqual("PENDING_AGENT_REVIEW", spec["design_review"]["semantic_status"])

    def test_semantic_status_only_passes_after_agent_review(self):
        run = self.completed_run()
        before = r1_to_design_spec(run, self.history)
        self.assertEqual("PENDING_AGENT_REVIEW", before["design_review"]["semantic_status"])
        reviewed = self.controller.semantic_review(run["run_id"])
        self.assertEqual("PASSED", reviewed["design_review"]["semantic_status"])
        self.assertTrue(reviewed["design_review"]["semantic_review"]["reviewed_sha256"])
        stale = r1_to_design_spec(run, self.history)
        stale["requirements"][0]["title"] = "评审后被改写的需求"
        stale_review = apply_semantic_review(stale, reviewed["design_review"]["semantic_review"])
        self.assertEqual("PENDING_AGENT_REVIEW", stale_review["design_review"]["semantic_status"])

    def test_design_refinement_creates_parented_baseline_and_supports_review(self):
        run = self.completed_run()
        before = r1_to_design_spec(run, self.history)
        refined = self.controller.refine_design(run["run_id"])
        self.assertEqual(2, refined["baseline"]["revision"])
        self.assertEqual(before["baseline"]["baseline_id"], refined["baseline"]["parent_baseline_id"])
        self.assertEqual("llm", refined["design_refinement"]["generation_source"])
        self.assertNotIn("payload", refined["contract"]["field_bounds"])
        self.assertNotIn("semantic_review", run["blackboard"])
        reviewed = self.controller.semantic_review(run["run_id"])
        self.assertEqual("PASSED", reviewed["design_review"]["semantic_status"])
        self.assertEqual(refined["baseline"]["baseline_id"], reviewed["baseline"]["baseline_id"])
        refinement_calls = [call for call in self.llm.calls if "设计契约细化" in call["system"]]
        self.assertEqual((len(before["requirements"]) + 1) // 2, len(refinement_calls))
        self.assertTrue(all(len(json.loads(call["user"])["requirements"]) <= 2 for call in refinement_calls))
        self.assertEqual(run["run_id"], refinement_calls[0]["context"]["run_id"])

    def test_design_sections_are_recorded_rendered_and_reviewed(self):
        class DetailedLLM(FakeLLM):
            design_detail = "保存成功后显示物品编号。"

            def complete_json(self, *, system, user, context=None):
                result = super().complete_json(system=system, user=user, context=context)
                if project := json.loads(user).get("project_design"):
                    result["design_sections"] = {
                        "architecture": [{"title": "发布端与服务", "details": ["发布端调用物品服务。"]}],
                        "technology": [{"title": "HTTP", "details": ["发布端以 JSON 提交。"]}],
                        "ui": [{
                            "title": "物品发布页", "details": [self.design_detail],
                            "design_refs": [project["design_entries"][0]["design_id"]],
                        }],
                    }
                return result

        run = self.completed_run()
        llm = DetailedLLM()
        self.controller.agents.llm_client = llm
        refined = self.controller.refine_design(run["run_id"])
        rendered = design_document(refined)
        for text in ("系统架构设计", "技术选型", "界面与交互设计", llm.design_detail, "设计验证与需求覆盖"):
            self.assertIn(text, rendered["markdown"])
        self.assertNotIn("工程与部署设计", rendered["markdown"])

        reviewed = self.controller.semantic_review(run["run_id"])
        self.assertEqual("PASSED", reviewed["design_review"]["semantic_status"])
        role_calls = [json.loads(call["user"]) for call in llm.calls if call["context"]["node_id"] == "DESIGN_SEMANTIC_REVIEW"]
        self.assertEqual(len(ROLES), len(role_calls))
        self.assertTrue(all(item["design_sections"] == refined["design_sections"] for item in role_calls))

        llm.design_detail = "保存成功后保留物品编号并返回列表。"
        updated = self.controller.refine_design(run["run_id"])
        self.assertEqual(refined["contract"], updated["contract"])
        self.assertNotEqual(refined["baseline"]["sha256"], updated["baseline"]["sha256"])
        self.assertEqual(refined["baseline"]["baseline_id"], updated["baseline"]["parent_baseline_id"])
        stale = apply_semantic_review(updated, reviewed["design_review"]["semantic_review"])
        self.assertEqual("PENDING_AGENT_REVIEW", stale["design_review"]["semantic_status"])

    def test_controller_feeds_previous_semantic_review_to_refinement_and_review(self):
        run = self.completed_run()
        self.controller.semantic_review(run["run_id"])
        stored = self.controller.store.get(run["run_id"])
        previous = stored["blackboard"]["semantic_review"]
        refinement_risk = "REQ-01：旧版实体的创建入口尚未闭合。"
        previous.update({
            "semantic_status": "PENDING_AGENT_REVIEW",
            "status": "PENDING_AGENT_REVIEW",
            "risks": [refinement_risk],
        })
        self.controller.store.save(stored)

        self.controller.refine_design(run["run_id"])
        refinement_calls = [
            call for call in self.llm.calls
            if call["context"].get("node_id") == "DESIGN_REFINEMENT"
        ]
        self.assertEqual(len(run["blackboard"]["r1"]["requirements"]), len(refinement_calls))
        for call in refinement_calls:
            payload = json.loads(call["user"])
            self.assertIn(refinement_risk, payload["previous_semantic_risks"])
            self.assertTrue(payload["two_part_output"])
            self.assertEqual(
                "PENDING_AGENT_REVIEW",
                payload["structural_review"]["semantic_status"],
            )
            self.assertEqual(8192, call["context"]["max_tokens"])
        model_calls = [
            call for call in self.llm.calls
            if call["context"].get("node_id") == "DESIGN_MODEL_REFINEMENT"
        ]
        self.assertEqual(len(refinement_calls), len(model_calls))
        self.assertTrue(all(call["context"]["max_tokens"] == 8192 for call in model_calls))

        review_risk = "REQ-02：上一轮隐私风险仍需逐项复核。"
        previous["risks"] = [review_risk]
        stored = self.controller.store.get(run["run_id"])
        stored["blackboard"]["semantic_review"] = previous
        self.controller.store.save(stored)
        before_review_calls = len([
            call for call in self.llm.calls if "设计语义评审" in call["system"]
        ])
        self.controller.semantic_review(run["run_id"])
        review_calls = [
            call for call in self.llm.calls if "设计语义评审" in call["system"]
        ][before_review_calls:]
        self.assertEqual(4, len(review_calls))
        for call in review_calls:
            payload = json.loads(call["user"])
            structural_review = payload["structural_review"]
            self.assertIn(review_risk, structural_review["semantic_review"]["risks"])
            self.assertIn(review_risk, payload["previous_semantic_risks"])
            self.assertTrue(payload["previous_semantic_signoffs"])
            self.assertEqual("PENDING_AGENT_REVIEW", structural_review["semantic_status"])

    def test_design_refinement_batches_at_most_two_requirements(self):
        spec = {
            "title": "分批契约测试",
            "requirements": [
                {"req_id": f"R{index}", "title": f"需求 {index}", "description": f"需求 {index}",
                 "acceptance": ["标题不超过 80 字且必填"]}
                for index in range(1, 6)
            ],
            "contract": {}, "design_review": {},
            "phase1_source": {"run_id": "RUN-REFINE-BATCH"},
        }
        result = LocalAgentGateway(self.llm).refine_design(spec)
        calls = [call for call in self.llm.calls if "设计契约细化" in call["system"]]
        self.assertEqual(3, len(calls))
        payloads = [json.loads(call["user"]) for call in calls]
        self.assertTrue(all(len(payload["requirements"]) <= 2 for payload in payloads))
        self.assertEqual({}, payloads[0]["shared_definitions"]["field_bounds"])
        expected_first = {
            f"OP-R{index}.request.title": {
                "type": "string", "min_length": 1, "max_length": 80,
                "required": True, "source": "acceptance", "operation_ref": f"OP-R{index}",
            }
            for index in (1, 2)
        }
        self.assertEqual(expected_first, payloads[1]["shared_definitions"]["field_bounds"])
        self.assertEqual(4, len(payloads[2]["shared_definitions"]["field_bounds"]))
        self.assertIn("op_id.request.field", calls[1]["system"])
        self.assertEqual(
            {f"R{index}" for index in range(1, 6)},
            {ref for operation in result["contract"]["operations"] for ref in operation["req_refs"]},
        )
        self.assertTrue(all(
            field.get("bound_ref", "").startswith(operation["op_id"] + ".request.")
            for operation in result["contract"]["operations"]
            for field in operation["request_fields"]
        ))

    def test_refinement_carries_previous_semantic_feedback_and_shared_model(self):
        risk = "技术架构师：R3 引用的 OP-R3-DETAIL 未登记；状态字段缺少枚举，重复实体字段不一致。"
        signoff = {
            "role": "技术架构师", "stance": "Disagree",
            "reason": risk, "generation_source": "llm",
        }
        spec = {
            "title": "旧语义意见闭环",
            "requirements": [
                {"req_id": f"R{index}", "title": f"需求 {index}", "acceptance": ["状态可验证"]}
                for index in range(1, 4)
            ],
            "contract": {
                "operations": [
                    {"op_id": "OP-OLD-R1", "req_refs": ["R1"], "request_fields": []},
                    {"op_id": "OP-OLD-R2", "req_refs": ["R2"], "request_fields": []},
                ],
                "data_model": [
                    {"entity": "OldR1", "req_refs": ["R1"]},
                    {"entity": "OldR2", "req_refs": ["R2"]},
                ],
            },
            "design_review": {
                "structural_status": "PASSED",
                "semantic_review": {"risks": [risk], "signoffs": [signoff]},
            },
            "phase1_source": {"run_id": "RUN-SEMANTIC-FEEDBACK"},
        }
        result = LocalAgentGateway(self.llm).refine_design(spec)
        refinement_calls = [
            call for call in self.llm.calls
            if call["context"].get("node_id") == "DESIGN_REFINEMENT"
        ]
        payloads = [json.loads(call["user"]) for call in refinement_calls]
        self.assertEqual(3, len(payloads))
        self.assertTrue(all(len(payload["requirements"]) == 1 for payload in payloads))
        self.assertTrue(all(payload["two_part_output"] for payload in payloads))
        model_calls = [
            call for call in self.llm.calls
            if call["context"].get("node_id") == "DESIGN_MODEL_REFINEMENT"
        ]
        self.assertEqual(3, len(model_calls))
        self.assertTrue(all(call["context"]["max_tokens"] == 8192 for call in model_calls))
        self.assertTrue(all(call["context"]["max_tokens"] == 8192 for call in refinement_calls))
        self.assertTrue(all("未受本批修订影响的实体由系统原样保留" in call["system"] for call in model_calls))
        self.assertTrue(all(payload["previous_semantic_risks"] == [risk] for payload in payloads))
        self.assertTrue(all(payload["previous_semantic_signoffs"] == [signoff] for payload in payloads))
        self.assertEqual([[], [], ["OP-R3-DETAIL"]], [
            payload["required_new_operation_ids"] for payload in payloads
        ])
        self.assertEqual(["OP-OLD-R1"], [item["op_id"] for item in payloads[0]["current_contract"]["operations"]])
        self.assertEqual(["OldR1"], [item["entity"] for item in payloads[0]["current_contract"]["data_model"]])
        self.assertTrue(all("semantic_review" not in payload["structural_review"] for payload in payloads))
        self.assertEqual([], payloads[0]["shared_definitions"]["data_model"])
        self.assertEqual(
            ["OldR1", "ItemR1"],
            [item["entity"] for item in payloads[1]["shared_definitions"]["data_model"]],
        )
        self.assertTrue({"OldR1", "OldR2"} <= {
            item["entity"] for item in result["contract"]["data_model"]
        })
        self.assertIn("bounds.enum", self.llm.calls[0]["system"])

    def test_large_existing_model_is_refined_one_entity_per_call(self):
        class SingleEntityLLM(FakeLLM):
            def complete_json(self, *, system, user, context=None):
                if (context or {}).get("node_id") == "DESIGN_MODEL_REFINEMENT":
                    self.calls.append({"system": system, "user": user, "context": context})
                    payload = json.loads(user)
                    target = payload["target_entity"]
                    return {"contract": {
                        "data_model": [{
                            "entity": target, "req_refs": ["R1"],
                            "fields": [{"name": "id", "type": "string", "pk": True}],
                            "relations": [], "indexes": ["id"],
                        }],
                        "nonfunctional": [f"{target} 验收计划"] if payload["generate_nonfunctional"] else [],
                    }, "summary": "单实体修订"}
                return super().complete_json(system=system, user=user, context=context)

        spec = {
            "title": "大模型分段",
            "requirements": [{"req_id": "R1", "title": "治理", "acceptance": ["状态可验证"]}],
            "contract": {"data_model": [
                {"entity": name, "req_refs": ["R1"], "fields": [], "relations": [],
                 "indexes": [], "padding": "x" * 2500}
                for name in ("Report", "AuditLog")
            ]},
            "design_review": {"semantic_review": {"risks": ["R1 枚举需要修订"]}},
            "phase1_source": {"run_id": "RUN-SINGLE-ENTITY"},
        }
        llm = SingleEntityLLM()
        result = LocalAgentGateway(llm).refine_design(spec)
        calls = [call for call in llm.calls if call["context"].get("node_id") == "DESIGN_MODEL_REFINEMENT"]
        payloads = [json.loads(call["user"]) for call in calls]
        self.assertEqual(["Report", "AuditLog"], [item["target_entity"] for item in payloads])
        self.assertEqual([True, False], [item["generate_nonfunctional"] for item in payloads])
        self.assertTrue(all(len(item["current_data_model"]) == 1 for item in payloads))
        self.assertTrue(all("【单实体修订】" in call["system"] for call in calls))
        self.assertEqual(["Report", "AuditLog"], [
            item["entity"] for item in result["contract"]["data_model"]
        ])
        self.assertEqual(["Report 验收计划"], result["contract"]["nonfunctional"])

    def test_duplicate_entities_are_reconciled_without_losing_traceability(self):
        class DuplicateEntityLLM(FakeLLM):
            def __init__(self):
                super().__init__()
                self.reconciliation_calls = 0

            def complete_json(self, *, system, user, context=None):
                if "同名实体合并" in system:
                    payload = json.loads(user)
                    self.reconciliation_calls += 1
                    self.calls.append({"system": system, "user": user, "context": context})
                    fields = [
                        {"name": "id", "type": "string", "pk": True},
                        {"name": "title", "type": "string", "pk": False},
                        {"name": "status", "type": "string", "pk": False,
                         "bounds": {"enum": ["published", "completed"]}},
                    ]
                    # 两次真实合并都漏字段，验证最后会从原始模型定义确定性补齐。
                    fields = fields[:-1]
                    if self.reconciliation_calls > 1:
                        assert payload["missing_fields"] == ["status"]
                    return {
                        "entity": {
                            "entity": payload["entity_name"], "req_refs": [], "fields": fields,
                            "relations": [], "indexes": ["id"],
                        },
                        "summary": "合并字段与状态。",
                    }
                result = super().complete_json(system=system, user=user, context=context)
                if "设计契约细化" in system:
                    result["contract"]["data_model"][1]["entity"] = "ItemR1"
                return result

        spec = {
            "title": "共享实体合并",
            "requirements": [
                {"req_id": "R1", "title": "发布", "acceptance": ["标题必填"]},
                {"req_id": "R2", "title": "查询", "acceptance": ["标题可筛选"]},
            ],
            "contract": {}, "design_review": {},
            "phase1_source": {"run_id": "RUN-ENTITY-RECONCILIATION"},
        }
        llm = DuplicateEntityLLM()
        result = LocalAgentGateway(llm).refine_design(spec)
        self.assertEqual(2, llm.reconciliation_calls)
        entities = result["contract"]["data_model"]
        self.assertEqual(1, len(entities))
        self.assertEqual("ItemR1", entities[0]["entity"])
        self.assertEqual(["R1", "R2"], entities[0]["req_refs"])
        self.assertEqual(["id", "title", "status"], [
            field["name"] for field in entities[0]["fields"]
        ])
        self.assertEqual({
            "source": "original_model_definitions", "fields": ["status"],
        }, entities[0]["field_recovery"])

    def test_refinement_output_failures_retry_once_with_compact_request(self):
        from backend.errors import AgentExecutionError

        for first_error in (
            "模拟大模型输出达到 max_tokens 上限",
            "模拟大模型输出不是合法 JSON: 缺少右括号",
        ):
            with self.subTest(first_error=first_error):
                class TruncatedOnceLLM(FakeLLM):
                    def __init__(self):
                        super().__init__()
                        self.truncated = False

                    def complete_json(self, *, system, user, context=None):
                        if "设计契约细化" in system and not self.truncated:
                            self.truncated = True
                            self.calls.append({"system": system, "user": user, "context": context})
                            raise AgentExecutionError(first_error)
                        return super().complete_json(system=system, user=user, context=context)

                llm = TruncatedOnceLLM()
                spec = {
                    "title": "输出预算恢复",
                    "requirements": [{"req_id": "R1", "title": "发布", "acceptance": ["标题必填"]}],
                    "contract": {}, "design_review": {},
                    "phase1_source": {"run_id": "RUN-REFINEMENT-RECOVERY"},
                }
                result = LocalAgentGateway(llm).refine_design(spec)
                self.assertEqual(1, len(result["contract"]["operations"]))
                calls = [call for call in llm.calls if "设计契约细化" in call["system"]]
                self.assertEqual(2, len(calls))
                recovery = json.loads(calls[1]["user"])
                self.assertIn("max_tokens", recovery["output_budget_recovery"])
                self.assertIn("不是合法 JSON", recovery["output_budget_recovery"])
                self.assertIn("输出预算恢复", calls[1]["system"])

    def test_same_field_name_preserves_operation_specific_requiredness(self):
        class ContextualLLM(FakeLLM):
            def complete_json(self, *, system, user, context=None):
                result = super().complete_json(system=system, user=user, context=context)
                if "设计契约细化" in system:
                    for operation in result["contract"]["operations"]:
                        required = operation["op_id"] != "OP-R2"
                        operation["request_fields"][0]["required"] = required
                    result["contract"]["field_bounds"]["title"]["required"] = False
                return result

        spec = {
            "title": "操作级必填性",
            "requirements": [
                {"req_id": "R1", "title": "发布", "acceptance": ["标题必填"]},
                {"req_id": "R2", "title": "查询", "acceptance": ["标题可选筛选"]},
            ],
            "contract": {}, "design_review": {},
            "phase1_source": {"run_id": "RUN-CONTEXTUAL-BOUNDS"},
        }
        result = LocalAgentGateway(ContextualLLM()).refine_design(spec)
        bounds = result["contract"]["field_bounds"]
        self.assertTrue(bounds["OP-R1.request.title"]["required"])
        self.assertFalse(bounds["OP-R2.request.title"]["required"])
        operations = {item["op_id"]: item for item in result["contract"]["operations"]}
        self.assertEqual("OP-R2.request.title", operations["OP-R2"]["request_fields"][0]["bound_ref"])

        class AlreadyScopedLLM(FakeLLM):
            def complete_json(self, *, system, user, context=None):
                result = super().complete_json(system=system, user=user, context=context)
                if "设计契约细化" in system:
                    raw = result["contract"]["field_bounds"].pop("title")
                    for operation in result["contract"]["operations"]:
                        field = operation["request_fields"][0]
                        bound_ref = f"{operation['op_id']}.request.title"
                        field["bound_ref"] = bound_ref
                        result["contract"]["field_bounds"][bound_ref] = dict(raw)
                return result

        scoped = LocalAgentGateway(AlreadyScopedLLM()).refine_design(spec)
        self.assertEqual(
            {"OP-R1.request.title", "OP-R2.request.title"},
            set(scoped["contract"]["field_bounds"]),
        )
        self.assertTrue(all(
            operation["request_fields"][0]["bound_ref"] in scoped["contract"]["field_bounds"]
            for operation in scoped["contract"]["operations"]
        ))

    def test_duplicate_operation_ids_are_unique_before_scoping_field_bounds(self):
        class DuplicateOperationLLM(FakeLLM):
            def __init__(self, qualified):
                super().__init__()
                self.qualified = qualified

            def complete_json(self, *, system, user, context=None):
                result = super().complete_json(system=system, user=user, context=context)
                if "设计契约细化" in system:
                    bounds = result["contract"]["field_bounds"].pop("title")
                    key = "OP-R3.request.title" if self.qualified else "title"
                    result["contract"]["field_bounds"][key] = bounds
                    for index, operation in enumerate(result["contract"]["operations"]):
                        operation["op_id"] = "OP-R3"
                        operation["request_fields"][0]["required"] = index == 0
                return result

        spec = {
            "title": "重复操作编号",
            "requirements": [
                {"req_id": "R1", "title": "发布", "acceptance": ["标题必填"]},
                {"req_id": "R2", "title": "查询", "acceptance": ["标题可选筛选"]},
            ],
            "contract": {}, "design_review": {},
            "phase1_source": {"run_id": "RUN-DUPLICATE-OP"},
        }
        for qualified in (False, True):
            with self.subTest(qualified=qualified):
                result = LocalAgentGateway(DuplicateOperationLLM(qualified)).refine_design(spec)
                operations = result["contract"]["operations"]
                self.assertEqual(["OP-R3", "OP-R3-2"], [item["op_id"] for item in operations])
                self.assertNotIn("model_op_id", operations[0])
                self.assertEqual("OP-R3", operations[1]["model_op_id"])
                self.assertEqual(
                    ["OP-R3.request.title", "OP-R3-2.request.title"],
                    [item["request_fields"][0]["bound_ref"] for item in operations],
                )
                bounds = result["contract"]["field_bounds"]
                self.assertEqual({"OP-R3.request.title", "OP-R3-2.request.title"}, set(bounds))
                self.assertTrue(bounds["OP-R3.request.title"]["required"])
                self.assertFalse(bounds["OP-R3-2.request.title"]["required"])
                self.assertEqual("OP-R3-2", bounds["OP-R3-2.request.title"]["operation_ref"])

    def test_generic_design_refinement_is_rejected_without_new_baseline(self):
        from backend.errors import AgentExecutionError

        run = self.completed_run()
        before = r1_to_design_spec(run, self.history)

        class GenericLLM(FakeLLM):
            def complete_json(self, *, system, user, context=None):
                result = super().complete_json(system=system, user=user, context=context)
                if "设计契约细化" in system:
                    for operation in result["contract"]["operations"]:
                        field = operation["request_fields"][0]
                        field["name"] = "payload"
                        field["source"] = "default"
                    bounds = result["contract"]["field_bounds"].pop("title")
                    bounds["source"] = "default"
                    result["contract"]["field_bounds"]["payload"] = bounds
                return result

        self.controller.agents.llm_client = GenericLLM()
        with self.assertRaisesRegex(AgentExecutionError, "REFINED_FIELD_CONCRETENESS"):
            self.controller.refine_design(run["run_id"])
        after = r1_to_design_spec(run, self.history)
        self.assertEqual(before["baseline"]["baseline_id"], after["baseline"]["baseline_id"])
        self.assertEqual(1, self.history.latest(run["run_id"])["revision"])

    def test_incomplete_semantic_review_cannot_pass(self):
        spec = r1_to_design_spec(self.completed_run(), self.history)
        reviewed = apply_semantic_review(spec, {
            "semantic_status": "PASSED",
            "signoffs": [],
            "review_source": "llm",
            "reviewed_sha256": "abc",
        })
        self.assertEqual("PENDING_AGENT_REVIEW", reviewed["design_review"]["semantic_status"])

    def test_real_model_path_uses_four_isolated_calls_and_run_ids(self):
        run = self.completed_run()
        self.assertEqual("COMPLETED", run["status"])
        divergence = [call for call in self.llm.calls if "独立发散" in call["system"]]
        self.assertEqual(set(ROLES), {call["context"]["role"] for call in divergence})
        self.assertEqual(4, len(divergence))
        self.assertTrue(all("claims" not in call["user"] for call in divergence))
        self.assertTrue(all(call["context"].get("run_id") == run["run_id"] for call in self.llm.calls))
        self.assertTrue(all(item["generation_source"] == "llm" for item in run["blackboard"]["claims"]))
        self.assertTrue(all(item["generation_source"] == "llm" for item in run["blackboard"]["signoffs"]))

    def test_enabled_model_failure_blocks_instead_of_fallback(self):
        class FailingLLM(FakeLLM):
            def complete_json(self, *, system, user, context=None):
                if "独立发散" in system:
                    raise RuntimeError("模拟真实模型连接失败")
                return super().complete_json(system=system, user=user, context=context)

        data_dir = Path(self.temporary.name) / "failed-data"
        controller = DiscussionController(
            BlackboardStore(data_dir),
            agents=LocalAgentGateway(FailingLLM()),
            conversation=ConversationStore(data_dir / "conversation.db"),
        )
        run = controller.create_run("真实失败不得回退")
        controller.step(run["run_id"])
        run = controller.step(run["run_id"])
        self.assertEqual("BLOCKED", run["status"])
        self.assertEqual("DIVERGE", run["stage"])
        self.assertEqual([], run["blackboard"]["claims"])
        self.assertIn("模拟真实模型连接失败", run["failure"]["message"])

    def test_visual_history_and_scorecard_are_available(self):
        run = self.completed_run()
        board = run["blackboard"]
        actions = [item["action"] for item in board["visual_history"]]
        self.assertIn("claims_added", actions)
        self.assertIn("critique_applied", actions)
        self.assertTrue(all("before" in item and "after" in item for item in board["visual_history"]))
        dimensions = {item["dimension"] for item in board["scorecard"]}
        self.assertEqual({"证据充分性", "角色共识", "风险处理"}, dimensions)
        self.assertTrue(all(item["reason"] for item in board["scorecard"]))


if __name__ == "__main__":
    unittest.main()
