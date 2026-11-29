"""E-5：B06 质量门的证据链校验（签名可信 / 篡改 / 未签名 / 校验异常）。"""

from __future__ import annotations

from multiagent_quality.task_gate import review_task

PLAN = {
    "project_id": "demo", "spec_version": "S1", "contract_version": "C1", "plan_version": "P1",
    "required_requirements": ["R1"], "tasks": [], "topological_order": [],
    "input_snapshot": {"spec_sha256": "a" * 64},
}
TASK = {"task_id": "T01"}
RUN = {"plan_version": "P1", "input_snapshot": "a" * 64, "status": "RUNNING"}
RESULT = {
    "status": "SUCCEEDED", "attempt_id": 0,
    "artifacts": [], "logs": [], "test_results": [], "candidate_commit": "abcdef0",
    "evidence": {"report": {"schema_version": 1}, "signature": "x"},
}


def _codes(outcome):
    return [item["code"] for item in outcome["findings"]]


def _review(verifier):
    return review_task(
        {"plan": PLAN, "task": TASK, "run": RUN, "result": RESULT},
        evidence_verifier=verifier,
    )


def test_signed_evidence_produces_verified_finding():
    outcome = _review(lambda **kwargs: {"accepted": True, "reasons": []})
    assert "EVIDENCE_VERIFIED" in _codes(outcome)


def test_tampered_evidence_produces_untrusted_finding():
    outcome = _review(lambda **kwargs: {"accepted": False, "reasons": ["untrusted or tampered runner report"]})
    assert "EVIDENCE_UNTRUSTED" in _codes(outcome)
    untrusted = next(item for item in outcome["findings"] if item["code"] == "EVIDENCE_UNTRUSTED")
    assert untrusted["severity"] == "blocking"


def test_unsigned_evidence_does_not_block():
    outcome = _review(lambda **kwargs: None)
    codes = _codes(outcome)
    assert "EVIDENCE_UNSIGNED" in codes
    unsigned = next(item for item in outcome["findings"] if item["code"] == "EVIDENCE_UNSIGNED")
    assert unsigned["severity"] == "minor"


def test_verifier_exception_is_treated_as_untrusted():
    def boom(**kwargs):
        raise RuntimeError("verifier down")

    outcome = _review(boom)
    assert "EVIDENCE_UNTRUSTED" in _codes(outcome)


def test_no_evidence_and_no_verifier_matches_original_behavior():
    payload = {"plan": PLAN, "task": TASK, "run": RUN, "result": {k: v for k, v in RESULT.items() if k != "evidence"}}
    with_verifier = review_task(payload, evidence_verifier=lambda **kwargs: {"accepted": True, "reasons": []})
    without_verifier = review_task(payload)
    assert _codes(with_verifier) == _codes(without_verifier)
