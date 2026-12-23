from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.adapters import ROLES  # noqa: E402
from backend.controller import DiscussionController  # noqa: E402
from backend.errors import WorkflowError  # noqa: E402
from backend.prd import build_prd_document, export_prd  # noqa: E402
from backend.prd_standard import standard_document  # noqa: E402
from backend.store import BlackboardStore  # noqa: E402


class PrdDocumentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=ROOT)
        self.store = BlackboardStore(Path(self.temporary.name) / "data")
        self.controller = DiscussionController(self.store)

    def tearDown(self):
        self.temporary.cleanup()

    def completed_run(self):
        run = self.controller.create_run("构建校园教材交换平台", "移动端、隐私、成本可控", mode="minimal")
        return self.controller.run_until_control_point(run["run_id"])

    def pending_review(self, idea="按任务需求调用不同 Agent 的平台，先实现桌面端查询"):
        run = self.controller.create_run(idea)
        for _ in range(15):
            if run["stage"] == "PROPOSAL_REVIEW":
                return run
            run = self.controller.step(run["run_id"])
        self.fail("未进入评审")

    def test_preview_matches_published_query_workflow(self):
        run = self.pending_review()
        self.assertFalse(run["blackboard"]["r1"])
        document = build_prd_document(run)
        self.assertEqual([], document["open_questions"])
        self.assertEqual(3, len(document["requirements"]))
        self.assertFalse(self.controller.completion_check(run["run_id"])["ready"])
        markdown = standard_document(document, run["blackboard"])["markdown"]
        for term in ("桌面端", "匹配 Agent", "能力目录", "超时", "迟到", "8 条验收条件"):
            self.assertIn(term, markdown)
        for term in ("目标用户（待确认）", "完成核心业务操作", "必须包含哪三类", "尚未确定技术方案"):
            self.assertNotIn(term, markdown)
        final = self.controller.step(run["run_id"], decision="PROPOSAL_REVIEW")
        self.assertEqual("COMPLETED", final["status"])
        self.assertTrue(self.controller.completion_check(run["run_id"])["ready"])
        self.assertEqual(4, len(final["blackboard"]["signoffs"]))
        self.assertEqual([{**row, "status":"CONFIRMED"} for row in document["requirements"]],
                         build_prd_document(final)["requirements"])

    def test_old_checkpoint_preview_does_not_write_or_drop_unrelated_questions(self):
        run = self.pending_review()
        board = run["blackboard"]
        board.update(requirements_draft=None, proposal_draft="", open_questions=["需要本地缓存吗？"])
        self.store.save(run)
        preview, design = self.controller.design_snapshot(run["run_id"], require_spec=False)
        self.assertIsNone(design)
        self.assertEqual(["需要本地缓存吗？"], build_prd_document(preview)["open_questions"])
        self.assertEqual(3, len(build_prd_document(preview)["requirements"]))
        self.assertEqual(run, self.store.get(run["run_id"]))
        edit = self.payload(preview)
        edit["requirements"][0]["description"] = "只查询团队文档。"
        self.controller.update_prd(run["run_id"], edit)
        result = self.controller.step(run["run_id"], decision="PROPOSAL_REVIEW")
        self.assertEqual("只查询团队文档。", result["blackboard"]["r1"]["requirements"][0]["description"])

    def test_generic_placeholder_cannot_be_approved_from_checkpoint(self):
        run = self.pending_review("制作一个待细化的应用")
        result = self.controller.step(run["run_id"], decision="PROPOSAL_REVIEW")
        self.assertEqual("READY", result["status"])
        self.assertIsNone(result["blackboard"]["r1"])
        self.assertTrue(result["blackboard"]["requirements_draft"]["needs_detail"])

    def payload(self, run):
        document = build_prd_document(run)
        return {
            "expected_revision": document["revision"],
            "title": document["title"],
            "overview": document["overview"],
            "proposal": document["proposal"],
            "requirements": document["requirements"],
            "open_questions": document["open_questions"],
            "note": "课堂演示前修订",
        }

    def test_export_is_independent_readable_prd(self):
        run = self.completed_run()
        run["blackboard"]["proposal_draft"] = "{'title': '教材交换 MVP', 'objectives': ['降低找书成本'], 'scope_out': ['支付与物流']}"
        self.store.save(run)

        document = build_prd_document(run)
        artifact = export_prd(run, "markdown")

        self.assertEqual("教材交换 MVP", document["proposal"]["title"])
        self.assertEqual(f"{run['run_id']}_PRD_r1.md", artifact["filename"])
        self.assertIn("# 构建校园教材交换平台 · 产品需求文档", artifact["content"])
        self.assertIn("## 产品方案", artifact["content"])
        self.assertIn("降低找书成本", artifact["content"])
        self.assertIn("**优先级**", artifact["content"])
        self.assertIn("**验收条件**", artifact["content"])
        self.assertIn("## 版本记录", artifact["content"])
        for excluded in ("控制伪代码", "阶段迁移表", "控制事件回放", "六人确认"):
            self.assertNotIn(excluded, artifact["content"])

        json_artifact = export_prd(run, "json")
        self.assertEqual("prd.v1", json.loads(json_artifact["content"])["schema_version"])

    def test_user_edit_creates_version_and_invalidates_old_design_review(self):
        run = self.completed_run()
        previous = run["blackboard"]["r1"]
        run["blackboard"]["design_refinement"] = {"generation_source": "llm"}
        run["blackboard"]["semantic_review"] = {"semantic_status": "PASSED"}
        self.store.save(run)
        payload = self.payload(run)
        payload["requirements"][0]["description"] = "用户修订后的第一条需求，必须可通过浏览器验收。"
        payload["requirements"][0]["constraints"] = ["不得泄露用户联系方式"]

        updated = self.controller.update_prd(run["run_id"], payload)
        current = updated["blackboard"]["r1"]

        self.assertEqual(2, current["revision"])
        self.assertEqual(previous["r1_id"], current["parent_r1_id"])
        self.assertNotEqual(previous["r1_id"], current["r1_id"])
        self.assertNotEqual(previous["sha256"], current["sha256"])
        self.assertEqual("user-edit", current["generation_source"])
        self.assertEqual(["user"], current["confirmed_by"])
        self.assertEqual(list(ROLES), current["agent_confirmed_by"])
        self.assertEqual("CONFIRMED", current["status"])
        self.assertNotIn("design_refinement", updated["blackboard"])
        self.assertNotIn("semantic_review", updated["blackboard"])
        self.assertEqual(2, len(updated["blackboard"]["prd_versions"]))
        self.assertIn("PRD_USER_EDITED", [event["type"] for event in updated["events"]])
        self.assertTrue(self.controller.replay(run["run_id"])["passed"])

        reloaded = self.controller.get(run["run_id"])
        document = build_prd_document(reloaded)
        self.assertEqual(2, document["revision"])
        self.assertIn("用户修订后的第一条需求", document["requirements"][0]["description"])
        self.assertEqual(["不得泄露用户联系方式"], document["requirements"][0]["constraints"])
        self.assertIn("课堂演示前修订", export_prd(reloaded, "markdown")["content"])

    def test_edit_rejects_conflict_duplicates_and_missing_acceptance(self):
        run = self.completed_run()
        payload = self.payload(run)
        payload["expected_revision"] = 0
        with self.assertRaises(WorkflowError) as conflict:
            self.controller.update_prd(run["run_id"], payload)
        self.assertEqual(409, conflict.exception.status)

        payload = self.payload(run)
        payload["requirements"][1] = dict(payload["requirements"][0])
        with self.assertRaisesRegex(WorkflowError, "不能为空或重复"):
            self.controller.update_prd(run["run_id"], payload)

        payload = self.payload(run)
        payload["requirements"][0]["acceptance"] = []
        with self.assertRaisesRegex(WorkflowError, "至少需要一条验收条件"):
            self.controller.update_prd(run["run_id"], payload)

    def test_read_model_rejoins_legacy_single_character_constraints(self):
        run = self.completed_run()
        previous = run["blackboard"]["r1"]
        run["blackboard"]["r1"]["requirements"][0]["constraints"] = ["仅", "实", "名", "用", "户"]
        self.store.save(run)

        document = build_prd_document(run)
        self.assertEqual(["仅实名用户"], document["requirements"][0]["constraints"])
        self.assertIn("仅实名用户", export_prd(run, "markdown")["content"])
        # 只修展示与导出，不改写原始黑板数据与 R1 哈希。
        self.assertEqual(["仅", "实", "名", "用", "户"], run["blackboard"]["r1"]["requirements"][0]["constraints"])
        self.assertEqual(previous["sha256"], run["blackboard"]["r1"]["sha256"])

    def test_draft_can_be_edited_before_r1_without_fake_publication(self):
        run = self.controller.create_run("构建活动报名工具")
        updated = self.controller.update_prd(run["run_id"], {
            "expected_revision": 0,
            "title": "构建设备借用管理工具",
            "overview": {"constraints": "移动端", "problem": "报名统计费时", "assumptions": ["复用登录"]},
            "proposal": "先完成活动发布、报名和签到。",
            "requirements": [{
                "req_id": "R1", "description": "组织者可以发布活动", "priority": "P0",
                "acceptance": ["缺少活动名称时提示补充"], "constraints": ["仅实名用户"],
            }],
            "open_questions": ["是否需要短信提醒"],
        })

        self.assertEqual(1, updated["blackboard"]["prd_revision"])
        self.assertIsNone(updated["blackboard"]["r1"])
        self.assertEqual("IN_REVIEW", updated["blackboard"]["requirements_draft"]["status"])
        document = build_prd_document(self.controller.get(run["run_id"]))
        self.assertEqual(1, document["revision"])
        self.assertEqual("user-edit", document["generation_source"])
        self.assertEqual("构建设备借用管理工具", document["title"])
        published = self.controller.run_until_control_point(run["run_id"])
        self.assertEqual("COMPLETED", published["status"])
        self.assertEqual("组织者可以发布活动", published["blackboard"]["r1"]["requirements"][0]["description"])
        self.assertEqual(1, published["blackboard"]["r1"]["revision"])
        document = build_prd_document(published)
        self.assertEqual(2, document["revision"])
        self.assertEqual([2, 1, 0], [version["revision"] for version in document["versions"]])

        revised = self.controller.update_prd(run["run_id"], self.payload(published))
        self.assertEqual(3, build_prd_document(revised)["revision"])
        self.assertEqual(2, revised["blackboard"]["r1"]["revision"])


    def test_compact_document_preserves_acceptance_and_deduplicates_constraints(self):
        from backend.prd_brief import brief_document
        run = self.completed_run()
        document = build_prd_document(run)
        for item in document["requirements"]:
            item["constraints"] = ["公共隐私规则", "公共隐私规则"]
        before = json.dumps(document)
        brief = brief_document(document, run["blackboard"])
        self.assertEqual(5, len(brief["sections"]))
        self.assertEqual(1, brief["markdown"].count("公共隐私规则"))
        self.assertNotIn("角色签核", brief["markdown"])
        for item in document["requirements"]:
            self.assertIn(item["req_id"], brief["markdown"])
            for check in item["acceptance"]:
                self.assertIn(check, brief["markdown"])
        self.assertEqual(before, json.dumps(document))

    def test_standard_view_keeps_business_details_without_mutating_confirmation(self):
        from backend.prd_standard import standard_document
        run = self.completed_run()
        document = build_prd_document(run)
        first = document["requirements"][0]
        first.update(description="提交书名和成色。", preconditions=["已登录。"],
                     main_flow=["提交书名和成色。", "核对发布结果。"],
                     exception_flows=["缺少书名时保留草稿。"], verification="manual",
                     input_fields=[{"name": "book", "label": "书名", "type": "string"}],
                     output_fields=[{"name": "id", "label": "发布编号", "type": "integer"}])
        for item in document["requirements"]:
            item["constraints"] = ["不得公开手机号。"]
        document["proposal"] = {"scope_in": ["校内发布"], "privacy_and_security": "只显示昵称。",
                                "validation_plan": {"experiments": ["复查失败提示。"]}}
        board = run["blackboard"]
        board["r1"]["accepted_risks"] = [{"summary": "身份源待接入", "status": "deferred",
                                           "verification": "校验测试账号", "affected_req_ids": [first["req_id"]]}]
        board["claims"] = [{"content": "讨论原文仅归档"}]
        original = json.dumps([board, document])
        view = standard_document(document, board)
        self.assertEqual(len(view["sections"]), 5)
        text = view["markdown"]
        for detail in ("前置条件", "已登录。", "核对发布结果。", "缺少书名时保留草稿。", "书名", "发布编号",
                       "校内发布", "只显示昵称。", "复查失败提示。", "暂缓", "身份源待接入", "校验测试账号", "人工核验"):
            self.assertIn(detail, text)
        self.assertEqual(text.count("不得公开手机号。"), 1)
        self.assertEqual(text.count("提交书名和成色。"), 1)
        self.assertNotIn("讨论原文仅归档", text)
        self.assertEqual(original, json.dumps([board, document]))

    def test_standard_view_marks_missing_checks_and_preserves_plain_text_proposal(self):
        from backend.prd_standard import standard_document
        run = self.completed_run()
        document = build_prd_document(run)
        document["proposal"] = {"summary": "客户端只需浏览器。"}
        document["requirements"][0]["acceptance"] = []
        result = standard_document(document, run["blackboard"])["markdown"]
        self.assertIn("尚未明确验收条件的需求", result)
        self.assertIn("客户端只需浏览器。", result)
        self.assertNotIn("尚未确定技术方案", result)

    def test_archive_remains_bound_to_old_version(self):
        run = self.completed_run()
        rid = run["run_id"]
        run["blackboard"]["claims"].append({"api_key":"private-value", "content":"Bearer private-token"})
        self.store.save(run)
        before = self.controller.discussion_archive(rid, 1)
        self.assertNotIn("private-", json.dumps(before))
        payload = self.payload(run)
        payload["overview"]["problem"] = "修订后的项目目标"
        self.controller.update_prd(rid, payload)
        reloaded = DiscussionController(BlackboardStore(self.store.data_dir))
        self.assertEqual(before, reloaded.discussion_archive(rid, 1))
        self.assertIn("修订后的项目目标", reloaded.discussion_archive(rid, 2)["brief"])
        self.assertNotIn("修订后的项目目标", before["brief"])
        stored = next(self.store.data_dir.glob("*.archive"))
        self.assertIn(stored.name, self.store.history_filenames(rid))
        self.assertEqual(len(self.store.list()), 1)
        with self.assertRaises(WorkflowError):
            reloaded.discussion_archive(rid, 3)
        stored.write_text("{}")
        with self.assertRaises(WorkflowError):
            reloaded.discussion_archive(rid, 1)


if __name__ == "__main__":
    unittest.main()
