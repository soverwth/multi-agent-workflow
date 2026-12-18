from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
for candidate in (ROOT, ROOT.parent / "b03"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from backend.adapters import ROLES  # noqa: E402
from backend.controller import DiscussionController  # noqa: E402
from backend.errors import InvalidTransition, WorkflowError  # noqa: E402
from backend.store import BlackboardStore  # noqa: E402


class DiscussionIssuesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=ROOT)
        self.store = BlackboardStore(Path(self.temporary.name) / "data")
        self.controller = DiscussionController(self.store)

    def tearDown(self):
        self.temporary.cleanup()

    def stop_at_budget(self, max_rounds: int = 1):
        run = self.controller.create_run("构建校园失物招领平台", max_rounds=max_rounds)
        stopped = self.controller.run_until_control_point(run["run_id"])
        self.assertEqual("STOPPED", stopped["status"])
        self.assertIn(stopped["events"][-1]["type"], ("BUDGET_STOPPED", "DISCUSSION_SCOPE_STOPPED", "DISCUSSION_REVIEW_STOPPED"))
        return stopped

    def test_budget_stop_records_issue_list_and_events(self):
        stopped = self.stop_at_budget(1)
        issues = stopped["blackboard"]["discussion_issues"]
        self.assertEqual(2, len(issues))
        self.assertTrue(all(item["status"] == "pending" for item in issues))
        self.assertTrue(all(item["issue_id"].startswith("ISS-") for item in issues))
        self.assertEqual([item["objection_id"] for item in issues], ["O001", "O002"])
        self.assertEqual([item["issue_id"] for item in issues], stopped["events"][-1]["payload"]["issues"])
        listed = self.controller.list_discussion_issues(stopped["run_id"])
        self.assertEqual(2, listed["open_count"])
        self.assertEqual(1, listed["round"])
        self.assertEqual(1, listed["max_rounds"])

    def test_edit_selected_issue_continues_discussion_with_cap(self):
        stopped = self.stop_at_budget(1)
        event_id = stopped["events"][-1]["event_id"]
        continued = self.controller.continue_with_issues(stopped["run_id"], {
            "expected_event_id": event_id,
            "issues": [{
                "issue_id": "ISS-001",
                "action": "edit",
                "content": "目标用户与使用频率需要先用测试账号验证。",
            }],
        })
        self.assertEqual(2, continued["round"])
        self.assertEqual(2, continued["max_rounds"])
        self.assertTrue(any(event["type"] == "DISCUSSION_ISSUES_CONTINUED" for event in continued["events"]))
        edited = continued["blackboard"]["discussion_issues"][0]
        self.assertEqual("目标用户与使用频率需要先用测试账号验证。", edited["edited_content"])
        self.assertIn("目标用户与使用频率需要先用测试账号验证。", continued["blackboard"]["objections"][0]["content"])
        self.assertTrue(any("目标用户与使用频率需要先用测试账号验证。" in item for item in continued["blackboard"]["user_context"]))
        self.assertTrue(self.controller.replay(stopped["run_id"])["passed"])

    def test_resolve_and_defer_selected_issues_leave_no_open_objections(self):
        stopped = self.stop_at_budget(1)
        continued = self.controller.continue_with_issues(stopped["run_id"], {
            "expected_event_id": stopped["events"][-1]["event_id"],
            "issues": [
                {"issue_id": "ISS-001", "action": "resolved", "resolution": "同意按测试账号口径验证。"},
                {
                    "issue_id": "ISS-002",
                    "action": "deferred",
                    "resolution": "首期先按演示口径实现。",
                    "verification": "上线前核对真实试用日志。",
                },
            ],
        })
        self.assertTrue(any(event["type"] == "DISCUSSION_ISSUES_RESOLVED" for event in continued["events"]))
        issues = {item["issue_id"]: item for item in continued["blackboard"]["discussion_issues"]}
        self.assertEqual("resolved", issues["ISS-001"]["status"])
        self.assertEqual("deferred", issues["ISS-002"]["status"])
        objections = {item["objection_id"]: item for item in continued["blackboard"]["objections"]}
        self.assertEqual("resolved", objections["O001"]["status"])
        self.assertEqual("deferred", objections["O002"]["status"])
        self.assertEqual("上线前核对真实试用日志。", objections["O002"]["verification_needed"])
        kinds = [item["kind"] for item in continued["blackboard"]["decisions"] if item.get("issue_id")]
        self.assertEqual(["user_issue_resolved", "user_issue_deferred"], kinds)

    def test_max_rounds_can_be_updated_within_hard_cap(self):
        stopped = self.stop_at_budget(1)
        updated = self.controller.update_max_rounds(stopped["run_id"], 3)
        self.assertEqual(3, updated["max_rounds"])
        events = [item["type"] for item in updated["events"]]
        self.assertIn("MAX_ROUNDS_UPDATED", events)
        with self.assertRaises(WorkflowError):
            self.controller.update_max_rounds(stopped["run_id"], 0)
        with self.assertRaises(WorkflowError):
            self.controller.update_max_rounds(stopped["run_id"], 6)
        with self.assertRaises(WorkflowError):
            self.controller.update_max_rounds(stopped["run_id"], 0)

    def test_manual_edit_continuation_stops_at_cumulative_limit(self):
        stopped = self.stop_at_budget(1)
        run = self.store.get(stopped["run_id"])
        run["round"] = 10
        run["max_rounds"] = 10
        self.store.save(run)
        event_id = run["events"][-1]["event_id"]
        with self.assertRaisesRegex(WorkflowError, "累计讨论轮数上限"):
            self.controller.continue_with_issues(run["run_id"], {
                "expected_event_id": event_id,
                "issues": [{"issue_id": "ISS-001", "action": "edit", "content": "再改一次"}],
            })
        with self.assertRaisesRegex(WorkflowError, "累计讨论轮数上限"):
            self.controller.recover(run["run_id"], event_id)
        # 用户仍可在达到上限后手动关闭/带条件放行剩余问题。
        resolved = self.controller.continue_with_issues(run["run_id"], {
            "expected_event_id": event_id,
            "issues": [
                {"issue_id": "ISS-001", "action": "resolved", "resolution": "确认口径。"},
                {"issue_id": "ISS-002", "action": "deferred", "resolution": "首期先按演示口径。"},
            ],
        })
        self.assertTrue(any(event["type"] == "DISCUSSION_ISSUES_RESOLVED" for event in resolved["events"]))

    def test_budget_metrics_and_stop_reason_are_recorded(self):
        stopped = self.stop_at_budget(1)
        budget = self.controller.budget_view(stopped)
        self.assertEqual(1, budget["batch_index"])
        self.assertEqual(1, budget["batch_round_limit"])
        self.assertEqual(1, budget["batch_rounds_used"])
        self.assertEqual(1, budget["cumulative_rounds_used"])
        self.assertEqual(1, len(budget["progress_history"]))
        self.assertEqual("ROUND_BUDGET_EXHAUSTED", budget["stop_reason"])
        self.assertTrue(budget["stop_detail"])

    def test_no_progress_stops_auto_discussion_and_lists_blockers(self):
        def critique(board, round_number, scenario, extra_context=None, **kwargs):
            return {
                "objections": [{
                    "raised_by": "质疑者", "target_id": "C001", "category": "fact",
                    "content": "缺少证据", "evidence": "没有调研", "severity": "high", "status": "open",
                }],
                "resolved_ids": [],
                "resolution_reasons": {},
                "stances": [{"role": role, "stance": "Conditional", "reason": "待证据"} for role in ROLES],
            }
        run = self.controller.create_run("构建校园失物招领平台", max_rounds=5)
        with patch.object(self.controller.agents, "critique", side_effect=critique), \
                patch.object(self.controller, "_prepare_discussion_scope", lambda current: None):
            stopped = self.controller.run_until_control_point(run["run_id"])
        self.assertEqual(("STOPPED", 3), (stopped["status"], stopped["round"]))
        self.assertEqual("NO_PROGRESS_STOPPED", stopped["events"][-1]["type"])
        payload = stopped["events"][-1]["payload"]
        self.assertEqual("NO_PROGRESS", payload["stop_reason"])
        self.assertEqual(["revise", "accept", "defer", "append"], payload["available_actions"])
        self.assertTrue(payload["blockers"])
        self.assertEqual("NO_PROGRESS", self.controller.budget_view(stopped)["stop_reason"])
        self.assertTrue(self.controller.replay(stopped["run_id"])["passed"])

    def test_explicit_append_creates_new_batch_and_keeps_old_history(self):
        stopped = self.stop_at_budget(1)
        appended = self.controller.append_discussion(stopped["run_id"], {
            "expected_event_id": stopped["events"][-1]["event_id"],
            "rounds": 2,
            "reason": "补充用户调研证据后继续讨论",
        })
        budget = self.controller.budget_view(appended)
        self.assertEqual(2, budget["batch_index"])
        self.assertEqual(1, len(budget["appends"]))
        record = budget["appends"][0]
        self.assertEqual(2, record["rounds"])
        self.assertEqual("补充用户调研证据后继续讨论", record["reason"])
        self.assertEqual(1, record["previous_batch_limit"])
        self.assertEqual(1, record["previous_batch_used"])
        self.assertEqual(3, record["new_max_rounds"])
        self.assertTrue(any(event["type"] == "DISCUSSION_APPENDED" for event in appended["events"]))
        self.assertTrue(self.controller.replay(stopped["run_id"])["passed"])

    def test_append_requires_reason_and_respects_cumulative_limit(self):
        stopped = self.stop_at_budget(1)
        with self.assertRaisesRegex(WorkflowError, "理由"):
            self.controller.append_discussion(stopped["run_id"], {"rounds": 1, "reason": ""})
        run = self.store.get(stopped["run_id"])
        run["round"] = 10
        run["max_rounds"] = 10
        self.store.save(run)
        with self.assertRaisesRegex(WorkflowError, "超过累计讨论轮数上限"):
            self.controller.append_discussion(stopped["run_id"], {
                "expected_event_id": run["events"][-1]["event_id"],
                "rounds": 1,
                "reason": "继续追加",
            })

    def test_revise_requires_review_and_rejected_revision_stays_pending(self):
        stopped = self.stop_at_budget(1)
        rejected = self.controller.continue_with_issues(stopped["run_id"], {
            "expected_event_id": stopped["events"][-1]["event_id"],
            "issues": [{"issue_id": "ISS-001", "action": "revise", "content": "同意"}],
        })
        issue = next(item for item in rejected["blackboard"]["discussion_issues"] if item["issue_id"] == "ISS-001")
        self.assertEqual("pending", issue["status"])
        self.assertEqual("rejected", issue["last_review"]["decision"])
        self.assertTrue(issue["review_reason"])
        objection = next(o for o in rejected["blackboard"]["objections"] if o["objection_id"] == "O001")
        self.assertEqual("open", objection["status"])
        disposition = next(e for e in rejected["events"] if e["type"] == "DISCUSSION_ISSUE_DISPOSED")
        self.assertEqual("revise", disposition["payload"]["dispositions"][0]["action"])
        self.assertEqual("rejected", disposition["payload"]["dispositions"][0]["review"]["decision"])

        approved = self.controller.continue_with_issues(stopped["run_id"], {
            "expected_event_id": rejected["events"][-1]["event_id"],
            "issues": [{
                "issue_id": "ISS-001",
                "action": "revise",
                "content": "首期仅用测试账号验证使用频率，正式开放前补充访谈记录。",
            }],
        })
        issue = next(item for item in approved["blackboard"]["discussion_issues"] if item["issue_id"] == "ISS-001")
        self.assertEqual("resolved", issue["status"])
        self.assertEqual("approved", issue["last_review"]["decision"])
        self.assertEqual(issue.get("raised_by"), issue["last_review"]["reviewer"])
        kinds = [item["kind"] for item in approved["blackboard"]["decisions"] if item.get("issue_id") == "ISS-001"]
        self.assertIn("user_issue_revised", kinds)

    def test_accept_and_blocking_defer_actions(self):
        stopped = self.stop_at_budget(1)
        blocked = self.controller.continue_with_issues(stopped["run_id"], {
            "expected_event_id": stopped["events"][-1]["event_id"],
            "issues": [
                {
                    "issue_id": "ISS-001", "action": "accept", "resolution": "接受首期仅使用测试账号",
                    "impact": "首期用户范围", "verification": "上线前补充访谈记录",
                },
                {"issue_id": "ISS-002", "action": "defer", "resolution": "首期暂不处理失败路径细化", "blocking": True},
            ],
        })
        self.assertEqual("STOPPED", blocked["status"])
        self.assertEqual("DISCUSSION_ISSUES_BLOCKED", blocked["events"][-1]["type"])
        issues = {item["issue_id"]: item for item in blocked["blackboard"]["discussion_issues"]}
        self.assertEqual("accepted_risk", issues["ISS-001"]["status"])
        self.assertEqual("首期用户范围", issues["ISS-001"]["impact"])
        self.assertEqual("deferred", issues["ISS-002"]["status"])
        self.assertTrue(issues["ISS-002"]["blocking"])
        readiness = self.controller.completion_check(stopped["run_id"])
        self.assertFalse(readiness["ready"])
        self.assertTrue(any(item.get("code") == "ISSUE_BLOCKING_DEFERRED" for item in readiness["blockers"]))

        unblocked = self.controller.continue_with_issues(stopped["run_id"], {
            "expected_event_id": blocked["events"][-1]["event_id"],
            "issues": [{"issue_id": "ISS-002", "action": "defer", "resolution": "首期暂缓，后续版本处理", "blocking": False}],
        })
        self.assertNotEqual("DISCUSSION_ISSUES_BLOCKED", unblocked["events"][-1]["type"])
        self.assertFalse(next(item for item in unblocked["blackboard"]["discussion_issues"] if item["issue_id"] == "ISS-002")["blocking"])

    def test_issue_disposition_binds_version_and_repeated_request_only_applies_once(self):
        stopped = self.stop_at_budget(1)
        event_id = stopped["events"][-1]["event_id"]
        payload = {
            "expected_event_id": event_id,
            "issues": [{"issue_id": "ISS-001", "action": "resolved", "resolution": "确认按此口径", "expected_version": 1}],
        }
        first = self.controller.continue_with_issues(stopped["run_id"], payload)
        decisions_after_first = len(first["blackboard"]["decisions"])
        events_after_first = len(first["events"])
        again = self.controller.continue_with_issues(stopped["run_id"], payload)
        self.assertEqual(decisions_after_first, len(again["blackboard"]["decisions"]))
        self.assertEqual(events_after_first, len(again["events"]))
        fresh = self.stop_at_budget(1)
        with self.assertRaisesRegex(WorkflowError, "已被更新"):
            self.controller.continue_with_issues(fresh["run_id"], {
                "expected_event_id": fresh["events"][-1]["event_id"],
                "issues": [{"issue_id": "ISS-001", "action": "resolved", "resolution": "再次修改", "expected_version": 99}],
            })

    def test_completion_check_binds_r1_hash_and_blocks_stale_or_unready_spec(self):
        from backend.phase_bridge import r1_to_design_spec

        run = self.controller.create_run("构建校园失物招领平台", max_rounds=2)
        for _ in range(12):
            run = self.controller.run_until_control_point(run["run_id"])
            if run["status"] in ("STOPPED", "BLOCKED"):
                run = self.controller.recover(run["run_id"], run["events"][-1]["event_id"])
            if run["stage"] == "HUMAN_CONFIRMATION":
                run = self.controller.confirm_requirements(run["run_id"], list(ROLES))
            if run["status"] == "COMPLETED":
                break
        self.assertEqual("COMPLETED", run["status"])
        report = self.controller.completion_check(run["run_id"])
        self.assertTrue(report["ready"])
        r1 = run["blackboard"]["r1"]
        self.assertEqual(r1["sha256"], report["binding"]["r1_sha256"])
        spec = r1_to_design_spec(run)
        self.assertTrue(spec["baseline"]["completion_check"]["ready"])
        self.assertEqual(spec["completion_check"]["binding"]["r1_sha256"], r1["sha256"])

        stale = self.store.get(run["run_id"])
        stale["blackboard"]["completion_check"]["binding"]["r1_sha256"] = "0" * 64
        self.store.save(stale)
        with self.assertRaisesRegex(WorkflowError, "确认已过期"):
            r1_to_design_spec(stale)

        blocked = self.store.get(run["run_id"])
        blocked["blackboard"]["completion_check"] = {"ready": False, "blockers": [{"message": "仍有阻断项"}]}
        self.store.save(blocked)
        with self.assertRaisesRegex(WorkflowError, "需求完成检查未通过"):
            r1_to_design_spec(blocked)

    def _completed_run(self):
        run = self.controller.create_run("构建校园失物招领平台", max_rounds=2)
        for _ in range(12):
            run = self.controller.run_until_control_point(run["run_id"])
            if run["status"] == "STOPPED":
                run = self.controller.recover(run["run_id"], run["events"][-1]["event_id"])
            if run["stage"] == "HUMAN_CONFIRMATION":
                run = self.controller.confirm_requirements(run["run_id"], list(ROLES))
            if run["status"] == "COMPLETED":
                break
        self.assertEqual("COMPLETED", run["status"])
        return run

    def test_semantic_risk_acceptance_gates_completion_until_all_risks_confirmed(self):
        run = self._completed_run()
        stored = self.store.get(run["run_id"])
        stored["blackboard"]["semantic_review"] = {
            "semantic_status": "PENDING_AGENT_REVIEW",
            "status": "PENDING_AGENT_REVIEW",
            "risks": ["风险一：字段边界未闭合", "风险二：状态流转需确认"],
            "reviewed_sha256": "review-hash-1",
        }
        self.store.save(stored)
        report = self.controller.completion_check(run["run_id"])
        self.assertFalse(report["ready"])
        self.assertTrue(any(item.get("code") == "SEMANTIC_RISKS_PENDING" for item in report["blockers"]))
        self.assertEqual(["SR-01", "SR-02"], report["semantic_review"]["risk_ids"])

        partial = self.controller.accept_semantic_risks(run["run_id"], {
            "risk_ids": ["SR-01"], "reason": "首期接受字段边界风险，后续版本补齐。",
        })
        self.assertEqual(["SR-01"], partial["acceptance"]["accepted_risk_ids"])
        self.assertEqual(["SR-02"], partial["acceptance"]["remaining_risk_ids"])
        self.assertFalse(partial["completion_check"]["ready"])
        self.assertEqual("PENDING_AGENT_REVIEW", partial["design_spec"]["design_review"]["semantic_status"])

        complete = self.controller.accept_semantic_risks(run["run_id"], {
            "risk_ids": ["SR-02"], "reason": "状态流转按测试账号口径验证。",
        })
        self.assertEqual(["SR-01", "SR-02"], complete["acceptance"]["accepted_risk_ids"])
        self.assertEqual([], complete["acceptance"]["remaining_risk_ids"])
        self.assertTrue(complete["completion_check"]["ready"])
        self.assertTrue(any(
            item.get("source") == "semantic_risk"
            for item in complete["completion_check"]["accepted_items"]
        ))
        log = self.controller.intervention_log(run["run_id"])
        accepted_events = [item for item in log["interventions"] if item["type"] == "SEMANTIC_RISKS_ACCEPTED"]
        self.assertEqual(2, len(accepted_events))
        self.assertIn("接受语义评审风险", [item["title"] for item in log["interventions"]])

        invalid = self.store.get(run["run_id"])
        invalid["blackboard"]["r1"]["sha256"] = "stale-hash"
        self.store.save(invalid)
        stale_report = self.controller.completion_check(run["run_id"])
        self.assertFalse(stale_report["ready"])
        self.assertTrue(any(item.get("code") == "SEMANTIC_RISKS_PENDING" for item in stale_report["blockers"]))

    def test_semantic_risk_acceptance_reason_optional_and_known_ids(self):
        run = self._completed_run()
        stored = self.store.get(run["run_id"])
        stored["blackboard"]["semantic_review"] = {
            "semantic_status": "PENDING_AGENT_REVIEW",
            "risks": ["风险一"],
            "reviewed_sha256": "review-hash-1",
        }
        self.store.save(stored)
        with self.assertRaisesRegex(WorkflowError, "未知语义风险编号"):
            self.controller.accept_semantic_risks(run["run_id"], {"risk_ids": ["SR-99"], "reason": "确认"})
        accepted = self.controller.accept_semantic_risks(run["run_id"], {"risk_ids": ["SR-01"]})
        self.assertEqual(["SR-01"], accepted["acceptance"]["accepted_risk_ids"])
        self.assertTrue(accepted["acceptance"]["reason"])
        self.assertTrue(accepted["completion_check"]["ready"])


if __name__ == "__main__":
    unittest.main()
