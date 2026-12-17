from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.adapters import ROLES, ConsensusEvaluator  # noqa: E402
from backend.spec_quality import (  # noqa: E402
    accepted_risks_from_objections,
    accepted_risks_from_signoffs,
    evaluate_spec_quality,
    objection_is_closed,
)


def requirement(**overrides):
    value = {
        "req_id": "R1",
        "description": "用户可以提交一条记录。",
        "acceptance": ["提交成功后可按编号查询。"],
        "actor": "用户",
        "verification": "acceptance",
    }
    value.update(overrides)
    return value


def scope(**overrides):
    value = {
        "goals": ["交付首版可验收能力"],
        "target_users": ["用户"],
        "out_of_scope": ["未在需求中明确列出的扩展功能"],
    }
    value.update(overrides)
    return value


class SpecQualityTests(unittest.TestCase):
    def evaluate(self, **overrides):
        arguments = {
            "requirements": [requirement()],
            "scope": scope(),
            "open_questions": [],
            "objections": [],
            "signoffs": [],
            "accepted_risks": [],
        }
        arguments.update(overrides)
        return evaluate_spec_quality(**arguments)

    def test_clean_r1_passes_all_checks(self):
        report = self.evaluate()
        self.assertTrue(report["passed"])
        self.assertEqual([], report["failed_checks"])
        self.assertEqual(9, len(report["checks"]))

    def test_missing_requirement_and_scope_fields_fail(self):
        report = self.evaluate(
            requirements=[requirement(actor="", verification="unknown")],
            scope=scope(goals=[], target_users=[], out_of_scope=[]),
        )
        self.assertFalse(report["passed"])
        self.assertIn("REQUIREMENT_ACTOR", report["failed_checks"])
        self.assertIn("REQUIREMENT_VERIFICATION", report["failed_checks"])
        self.assertIn("SCOPE_GOALS", report["failed_checks"])
        self.assertIn("SCOPE_TARGET_USERS", report["failed_checks"])
        self.assertIn("SCOPE_OUT_OF_SCOPE", report["failed_checks"])

    def test_high_objection_must_have_resolution(self):
        objection = {
            "objection_id": "O001",
            "severity": "high",
            "status": "responded",
            "content": "隐私与功能完整性存在取舍。",
            "resolution": None,
        }
        report = self.evaluate(objections=[objection])
        self.assertIn("HIGH_OBJECTION_CLOSURE", report["failed_checks"])
        self.assertFalse(objection_is_closed(objection))

        objection["resolution"] = {"status": "accepted_risk", "rationale": "保留取舍。"}
        report = self.evaluate(objections=[objection])
        self.assertTrue(report["passed"])
        self.assertTrue(objection_is_closed(objection))

    def test_conditional_signoff_requires_risk_record(self):
        signoff = {"role": "技术架构师", "stance": "Conditional", "reason": "需补充失败矩阵。"}
        report = self.evaluate(signoffs=[signoff])
        self.assertIn("CONDITIONAL_SIGNOFF_RISK", report["failed_checks"])

        risks = accepted_risks_from_signoffs([signoff])
        report = self.evaluate(signoffs=[signoff], accepted_risks=risks)
        self.assertTrue(report["passed"])
        self.assertEqual("conditional_signoff", risks[0]["source"])

    def test_proposal_gate_rejects_responded_high_without_resolution(self):
        board = {
            "proposal_draft": "方案",
            "signoffs": [{"role": role, "stance": "Agree", "reason": "同意"} for role in ROLES],
            "objections": [{
                "objection_id": "O001",
                "severity": "high",
                "status": "responded",
                "content": "仍有未验证取舍。",
            }],
        }
        evaluator = ConsensusEvaluator()
        self.assertFalse(evaluator.evaluate_proposal(board)["can_proceed"])

        board["objections"][0]["resolution"] = {"status": "accepted_risk", "rationale": "接受风险。"}
        self.assertTrue(evaluator.evaluate_proposal(board)["can_proceed"])

    def test_accepted_and_deferred_objections_become_risks(self):
        objections = [
            {
                "objection_id": "O001",
                "severity": "high",
                "status": "responded",
                "content": "需要外部证据。",
                "resolution": {"status": "deferred", "rationale": "待调研。"},
            },
            {
                "objection_id": "O002",
                "severity": "medium",
                "status": "responded",
                "content": "首期接受成本风险。",
                "resolution": {"status": "accepted_risk", "rationale": "预算已确认。"},
            },
        ]
        risks = accepted_risks_from_objections(objections)
        self.assertEqual(["deferred", "accepted"], [item["status"] for item in risks])
        self.assertEqual(["O001", "O002"], [item["ref"] for item in risks])


if __name__ == "__main__":
    unittest.main()
