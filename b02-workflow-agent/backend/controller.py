from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from .adapters import ROLES, ConsensusEvaluator, LocalAgentGateway, RequirementGateway, r1_content_hash, specification_texts
from .contract_consistency import find_issues, repair
from .discussion_readiness import evaluate_completion, semantic_risk_ids
from .errors import AgentExecutionError, InvalidTransition, WorkflowError
from .history import OBSERVATION_TABLES, delete_history_record
from .prd import current_prd_revision, prd_snapshot
from .requirement_templates import default_scope_question
from .spec_quality import (
    accepted_risks_from_objections,
    accepted_risks_from_signoffs,
    evaluate_spec_quality,
    merge_accepted_risks,
    objection_is_closed,
)
from .store import BlackboardStore
from workflow_runtime.canonical import canonical_hash

ROUNDTABLE_ACTIONS = ("call_on", "follow_up", "demand_evidence", "debate")


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


# 单批最多轮数、累计轮数、Proposal 修订次数与模型调用/耗时上限均可统一配置。
MAX_CRITIQUE_ROUNDS = _env_int("SE_DISCUSSION_MAX_BATCH_ROUNDS", 5)
DEFAULT_MAX_ROUNDS = min(2, MAX_CRITIQUE_ROUNDS)
MAX_CUMULATIVE_ROUNDS = _env_int("SE_DISCUSSION_MAX_CUMULATIVE_ROUNDS", 10)
MAX_PROPOSAL_REVISIONS = _env_int("SE_DISCUSSION_MAX_PROPOSAL_REVISIONS", 3)
MAX_MODEL_CALLS = _env_int("SE_DISCUSSION_MAX_MODEL_CALLS", 200)
MAX_DISCUSSION_SECONDS = _env_int("SE_DISCUSSION_MAX_SECONDS", 3600)
# 整合模型连续暂时性故障时允许的直接重试次数；超过后要求补充信息或检查模型配置。
MAX_TRANSIENT_SCOPE_RETRIES = 2
# 连续多少次评估没有实质进展后暂停自动讨论。
MAX_NO_PROGRESS_ROUNDS = 2


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class DiscussionController:
    """B02 WorkflowAgent: the only component allowed to advance discussion stages."""

    def __init__(
        self,
        store: BlackboardStore,
        agents=None,
        evaluator=None,
        requirements=None,
        on_event=None,
        conversation=None,
        baseline_history=None,
        observation_store=None,
    ):
        self.store = store
        self.agents = agents or LocalAgentGateway()
        self.evaluator = evaluator or ConsensusEvaluator()
        self.requirements = requirements or RequirementGateway()
        self.on_event = on_event
        self.conversation = conversation
        self.baseline_history = baseline_history
        self.observation_store = observation_store
        self._lock = threading.RLock()
        # Messages and baseline reads can proceed during model calls, but must finish before removal.
        self._history_lock = threading.RLock()

    def _record(self, run: dict, event_type: str, payload: dict | None = None) -> dict:
        if isinstance(run.get("budget"), dict):
            budget = run["budget"]
            budget["cumulative_rounds_used"] = int(run.get("round") or 0)
            budget["model_calls_used"] = self._model_call_count(run.get("run_id") or "")
            budget["elapsed_seconds"] = self._elapsed_seconds(run)
            budget["remaining_rounds"] = max(0, int(run.get("max_rounds") or 0) - int(run.get("round") or 0))
        event = {
            "event_id": f"E{len(run['events']) + 1:03d}", "sequence": len(run["events"]) + 1,
            "type": event_type, "time": now_iso(), "payload": payload or {},
            "after": {"stage": run["stage"], "status": run["status"], "round": run["round"]},
        }
        run["events"].append(event)
        run["updated_at"] = event["time"]
        self.store.save(run)
        if self.on_event:
            self.on_event(run, event)
        return event

    @staticmethod
    def _objection_resolution(
        status: str,
        rationale: str,
        *,
        decided_by: str,
        decision_id: str | None = None,
        verification: str = "",
        evidence_refs: list[str] | None = None,
        affected_req_ids: list[str] | None = None,
    ) -> dict:
        return {
            "status": status,
            "rationale": rationale,
            "decided_by": decided_by,
            "decision_id": decision_id,
            "verification": verification,
            "evidence_refs": list(evidence_refs or []),
            "affected_req_ids": list(affected_req_ids or []),
            "decided_at": now_iso(),
        }

    @staticmethod
    def _budget(run: dict) -> dict:
        budget = run.get("budget")
        if not isinstance(budget, dict):
            budget = {}
            run["budget"] = budget
        max_rounds = int(run.get("max_rounds") or DEFAULT_MAX_ROUNDS)
        budget.setdefault("batch_index", 1)
        budget.setdefault("batch_round_limit", max_rounds)
        budget.setdefault("max_batch_rounds", MAX_CRITIQUE_ROUNDS)
        budget.setdefault("batch_rounds_used", min(int(run.get("round") or 0), max_rounds))
        budget.setdefault("cumulative_round_limit", MAX_CUMULATIVE_ROUNDS)
        budget.setdefault("proposal_revision_limit", MAX_PROPOSAL_REVISIONS)
        budget.setdefault("proposal_revisions_used", int(run.get("revision_attempts") or 0))
        budget.setdefault("model_call_limit", MAX_MODEL_CALLS)
        budget.setdefault("time_limit_seconds", MAX_DISCUSSION_SECONDS)
        budget.setdefault("appends", [])
        budget.setdefault("stop_reason", None)
        budget.setdefault("stop_detail", None)
        budget.setdefault("progress_history", [])
        budget.setdefault("no_progress_rounds", 0)
        return budget

    def _model_call_count(self, run_id: str) -> int | None:
        if self.observation_store is None:
            return None
        try:
            return len(self.observation_store.list_model_calls(run_id))
        except Exception:
            return None

    def _elapsed_seconds(self, run: dict) -> int:
        started = str(run.get("created_at") or "")
        if not started:
            return 0
        try:
            start = datetime.fromisoformat(started)
            now = datetime.fromisoformat(now_iso())
            return max(0, int((now - start).total_seconds()))
        except ValueError:
            return 0

    def budget_view(self, run: dict) -> dict:
        budget = self._budget(run)
        view = json.loads(json.dumps(budget, ensure_ascii=False))
        view["cumulative_rounds_used"] = int(run.get("round") or 0)
        view["model_calls_used"] = self._model_call_count(run.get("run_id") or "")
        view["elapsed_seconds"] = self._elapsed_seconds(run)
        view["remaining_rounds"] = max(0, int(run.get("max_rounds") or 0) - int(run.get("round") or 0))
        return view

    @staticmethod
    def _progress_signature(run: dict) -> str:
        board = run.get("blackboard") or {}
        pending = sorted(
            (
                item.get("objection_id"),
                item.get("status"),
                canonical_hash([item.get("content") or "", item.get("evidence") or ""]),
                item.get("response") or "",
                item.get("verification_needed") or "",
                item.get("resolution_ref") or "",
            )
            for item in board.get("objections") or []
            if isinstance(item, dict) and item.get("status") in ("open", "pending_review", "in_review")
        )
        return canonical_hash({
            "pending_objections": pending,
            "decisions": len(board.get("decisions") or []),
            "claims": len(board.get("claims") or []),
            "requirements": canonical_hash(board.get("requirements_draft") or {}),
            "proposal": canonical_hash(str(board.get("proposal_draft") or "")),
            "scope": canonical_hash(board.get("discussion_scope") or {}),
            "issues": [
                (item.get("issue_id"), item.get("status"), item.get("content"), item.get("edited_content"))
                for item in board.get("discussion_issues") or [] if isinstance(item, dict)
            ],
        })

    @staticmethod
    def _set_stop(run: dict, code: str | None, detail: str | None = None) -> None:
        budget = DiscussionController._budget(run)
        budget["stop_reason"] = code
        budget["stop_detail"] = detail
        if code is not None:
            run["status"] = "STOPPED"

    @staticmethod
    def _clear_stop(run: dict) -> None:
        budget = DiscussionController._budget(run)
        budget["stop_reason"] = None
        budget["stop_detail"] = None

    def _round_budget_blocker(self, run: dict) -> tuple[str, str] | None:
        budget = self._budget(run)
        if int(run.get("round") or 0) >= int(budget.get("cumulative_round_limit") or MAX_CUMULATIVE_ROUNDS):
            return (
                "CUMULATIVE_ROUND_LIMIT",
                f"累计讨论轮数已达到上限（{budget.get('cumulative_round_limit')} 轮）。",
            )
        model_calls = self._model_call_count(run.get("run_id") or "")
        if model_calls is not None and model_calls >= int(budget.get("model_call_limit") or MAX_MODEL_CALLS):
            return (
                "MODEL_CALL_LIMIT",
                f"讨论模型调用次数已达到上限（{budget.get('model_call_limit')} 次）。",
            )
        if self._elapsed_seconds(run) >= int(budget.get("time_limit_seconds") or MAX_DISCUSSION_SECONDS):
            return (
                "TIME_LIMIT",
                f"讨论耗时已达到上限（{budget.get('time_limit_seconds')} 秒）。",
            )
        return None

    def _advance_round(self, run: dict) -> int:
        run["round"] = int(run.get("round") or 0) + 1
        budget = self._budget(run)
        budget["batch_rounds_used"] = int(budget.get("batch_rounds_used") or 0) + 1
        return run["round"]

    def create_run(
        self,
        idea: str,
        constraints: str = "",
        scenario: str = "normal",
        max_rounds: int = DEFAULT_MAX_ROUNDS,
        mode: str = "full",
    ) -> dict:
        idea = idea.strip()
        if len(idea) < 3:
            raise WorkflowError("请输入至少 3 个字符的项目想法。")
        if scenario not in ("normal", "value_conflict", "budget_exhaustion", "agent_failure"):
            raise WorkflowError("未知演示场景。")
        max_rounds = int(max_rounds)
        if not 1 <= max_rounds <= MAX_CRITIQUE_ROUNDS:
            raise WorkflowError(f"最大批判轮数必须在 1—{MAX_CRITIQUE_ROUNDS} 之间。")
        if mode not in ("full", "simplified", "minimal"):
            raise WorkflowError("mode 必须是 full、simplified 或 minimal。")
        created_at = now_iso()
        run = {
            "run_id": "RUN-" + uuid4().hex[:10].upper(), "idea": idea, "constraints": constraints.strip(),
            "scenario": scenario, "mode": mode, "max_rounds": max_rounds, "round": 0,
            "revision_attempts": 0,
            "stage": "INTAKE", "status": "READY", "pause_requested": False,
            "created_at": created_at, "updated_at": created_at, "events": [],
            "budget": {
                "batch_index": 1,
                "batch_round_limit": max_rounds,
                "max_batch_rounds": MAX_CRITIQUE_ROUNDS,
                "batch_rounds_used": 0,
                "cumulative_round_limit": MAX_CUMULATIVE_ROUNDS,
                "proposal_revision_limit": MAX_PROPOSAL_REVISIONS,
                "proposal_revisions_used": 0,
                "model_call_limit": MAX_MODEL_CALLS,
                "time_limit_seconds": MAX_DISCUSSION_SECONDS,
                "appends": [],
                "stop_reason": None,
                "stop_detail": None,
                "progress_history": [],
                "no_progress_rounds": 0,
            },
            "blackboard": {
                "idea": idea, "constraints": constraints.strip(), "problem": "", "assumptions": [],
                "claims": [], "clusters": [], "objections": [], "stances": [], "decisions": [],
                "open_questions": [], "proposal_draft": "", "signoffs": [],
                "user_context": [], "requirements_draft": None, "r1": None,
                "visual_history": [], "scorecard": [], "clarification_history": [],
                "discussion_issues": [], "completion_check": None,
            },
            "latest_consensus": None, "failure": None,
        }
        # 模型调用工件需要能追溯到讨论运行；该元数据不参与业务决策。
        run["blackboard"]["run_id"] = run["run_id"]
        self._record(run, "RUN_CREATED", {"scenario": scenario, "max_rounds": max_rounds})
        return run

    def get(self, run_id: str) -> dict:
        run = self.store.get(run_id)
        # Older offline checkpoints have no preview. Project it onto the detached
        # read snapshot only. Never sign, persist or call a model from a GET.
        board = run["blackboard"]
        if (run["stage"] == "PROPOSAL_REVIEW" and run["status"] in ("READY", "PAUSED")
                and not board.get("requirements_draft") and not board.get("proposal_draft")
                and not board.get("r1") and not self._uses_model()
                and board.get("generation_sources", {}).get("request_framing") == "local-offline-fallback"):
            self._prepare_review(run, offline_snapshot=True)
        return run

    def design_snapshot(self, run_id: str, *, require_spec: bool = True) -> tuple[dict, dict | None]:
        from .phase_bridge import r1_to_design_spec

        with self._history_lock:
            run = self.get(run_id)
            r1 = run["blackboard"].get("r1") or {}
            if require_spec or (run["status"] == "COMPLETED" and r1.get("status") == "CONFIRMED"):
                return run, r1_to_design_spec(run, self.baseline_history)
            return run, None

    def delete_run(self, run_id: str) -> dict:
        if not self._lock.acquire(blocking=False):
            raise InvalidTransition("讨论正在处理，请稍后重试删除。", 409)
        try:
            with self._history_lock:
                try:
                    run = self.store.get(run_id)
                except WorkflowError as error:
                    if error.status != 404:
                        raise
                    run = None
                if run and run["run_id"] != run_id:
                    raise WorkflowError("讨论编号与本地快照不一致。", 409)
                delete_history_record(
                    run_id,
                    record_exists=run is not None,
                    root=self.store.data_dir,
                    local_names=self.store.history_filenames(run_id),
                    stores=(
                        (self.conversation, ("conversation_messages",)),
                        (self.baseline_history, ("design_baselines", "r1_baselines")),
                        (self.observation_store, OBSERVATION_TABLES),
                    ),
                )
                return {"deleted": True, "run_id": run_id}
        finally:
            self._lock.release()

    def step(self, run_id: str, *, expected_event_id: str | None = None, decision: str | None = None) -> dict:
        with self._lock:
            run = self.get(run_id)
            if expected_event_id is not None and expected_event_id != run["events"][-1]["event_id"]:
                raise InvalidTransition("讨论已在别处推进，请查看最新进度。", 409)
            if run["status"] == "PAUSED":
                raise InvalidTransition("流程已暂停，请先恢复；恢复前不会派发新角色任务。")
            if run["status"] == "WAITING_HUMAN":
                raise InvalidTransition("当前正在等待人类处理，不能自动越过该门槛。")
            if run["status"] != "READY":
                raise InvalidTransition(f"当前状态 {run['status']} 不允许推进。")
            if run["stage"] in ("COMPLETED", "HUMAN_CONFIRMATION"):
                raise InvalidTransition("当前阶段没有可自动执行的下一步。")
            if decision is not None:
                if decision != run["stage"] or decision not in ("DIVERGE", "EVALUATE", "PROPOSAL_REVIEW"):
                    raise InvalidTransition("待确认步骤已改变，请重新查看。", 409)
                self._record(run, "USER_CONTINUED", {"stage": decision})
            run["status"] = "RUNNING"
            self._record(run, "STAGE_STARTED", {"stage": run["stage"]})
            try:
                self._execute_current_stage(run, interactive_review=decision == "PROPOSAL_REVIEW")
            except Exception as error:
                run["status"] = "BLOCKED"
                run["failure"] = {"type": type(error).__name__, "message": str(error), "stage": run["stage"]}
                self._record(run, "RUN_BLOCKED", run["failure"])
            return run

    def run_until_control_point(self, run_id: str) -> dict:
        for _ in range(40):
            run = self.store.get(run_id)
            if run["status"] != "READY" or run["stage"] in ("HUMAN_CONFIRMATION", "COMPLETED"):
                return run
            self.step(run_id)
        raise WorkflowError("自动控制预算已用尽，请检查事件日志。")

    def _execute_current_stage(self, run: dict, *, interactive_review: bool = False) -> None:
        previous_context = list(run["blackboard"].get("user_context") or [])
        self._consume_user_messages(run)
        stage = run["stage"]
        board = run["blackboard"]
        extra_context = list(board.get("user_context") or [])
        if stage == "INTAKE":
            framed = self.agents.frame(
                run["idea"], run["constraints"], extra_context, run_id=run["run_id"]
            )
            boundary_questions = list(board.get("open_questions") or [])
            board.setdefault("generation_sources", {})["request_framing"] = framed.get(
                "generation_source", "unknown"
            )
            board.update(framed)
            board["open_questions"] = boundary_questions + [
                item for item in board.get("open_questions", []) if item not in boundary_questions
            ]
            board["user_context"] = extra_context
            self._complete(run, "IDEA_FRAMED", "DIVERGE", {
                "problem": board["problem"],
                "assumptions": len(board["assumptions"]),
                "questions": list(board["open_questions"]),
            })
        elif stage == "DIVERGE":
            before = self._visual_snapshot(board)
            claims = self.agents.independent(
                run["idea"], run["constraints"], run["scenario"], extra_context, run_id=run["run_id"]
            )
            self._validate_claims(claims)
            board["claims"] = []
            for claim in claims:
                board["claims"].append({**claim, "claim_id": f"C{len(board['claims']) + 1:03d}", "round": 1})
            self._record_visual_change(run, "claims_added", before, "四角色独立发散完成，禁止互相读取答案。")
            self._complete(run, "INDEPENDENT_DIVERGENCE_COMPLETED", "CLUSTER", {"roles": list(ROLES), "isolated": True})
        elif stage == "CLUSTER":
            board["clusters"] = [{"cluster_id": f"CL-{index:02d}", "theme": claim["role"], "claim_ids": [claim["claim_id"]]} for index, claim in enumerate(board["claims"], 1)]
            self._complete(run, "CLAIMS_CLUSTERED", "CRITIQUE", {"cluster_count": len(board["clusters"])})
            round_number = self._advance_round(run) if int(run.get("round") or 0) == 0 else int(run["round"])
            self._record(run, "ROUND_STARTED", {"round": round_number, "budget": self.budget_view(run)})
        elif stage == "CRITIQUE":
            if run["scenario"] == "normal":
                self._prepare_discussion_scope(run)
            before = self._visual_snapshot(board)
            result = self.agents.critique(board, run["round"], run["scenario"], extra_context)
            addressed = self._apply_critique(run, result)
            self._record_visual_change(run, "critique_applied", before, f"第 {run['round']} 轮结构化批判已写入。")
            self._complete(run, "CRITIQUE_COMPLETED", "EVALUATE", {
                "new_objections": len(board["objections"]) - len(before["objections"]),
                "addressed_objections": addressed,
            })
        elif stage == "EVALUATE":
            self._evaluate_discussion(run)
        elif stage == "PROPOSAL_REVIEW":
            draft = board.get("requirements_draft") or {}
            changed = extra_context != previous_context
            switch_to_model = self._uses_model() and draft.get("generation_source") == "local-heuristic"
            if changed or switch_to_model or not draft:
                self._prepare_review(run, refresh=changed or switch_to_model)
                if interactive_review:
                    run["status"] = "READY"
                    self._record(run, "PROPOSAL_PREVIEW_UPDATED", {"reason": "草案已更新，请核对后再评审。"})
                    return
            if interactive_review and (board.get("requirements_draft") or {}).get("needs_detail"):
                run["status"] = "READY"
                self._record(run, "PROPOSAL_NEEDS_DETAIL", {"reason": "请先补充可验收的业务操作或编辑需求。"})
                return
            self._review_proposal(run)
        else:
            raise InvalidTransition(f"阶段 {stage} 没有自动执行器。")

    @staticmethod
    def _can_review_open_objections(run: dict) -> bool:
        return (
            run["scenario"] == "normal"
            and run["status"] == "STOPPED"
            and run["stage"] == "EVALUATE"
            and any(item["status"] == "open" for item in run["blackboard"]["objections"])
        )

    @staticmethod
    def _can_reconsider_proposal(run: dict) -> bool:
        return (
            run["scenario"] == "normal" and run["status"] == "STOPPED"
            and run["stage"] == "PROPOSAL_REVIEW" and not run["blackboard"].get("r1")
        )

    def add_message(self, run_id: str, content: str) -> dict:
        if self.conversation is None:
            raise WorkflowError("对话记忆存储未配置。")
        content = str(content or "").strip()
        if not content:
            raise WorkflowError("插话内容不能为空。")
        with self._history_lock:
            run = self.store.get(run_id)
            can_reconsider = self._can_review_open_objections(run) or self._can_reconsider_proposal(run)
            if run["status"] in ("COMPLETED", "STOPPED", "BLOCKED") and not can_reconsider:
                raise InvalidTransition("当前运行已结束，不能继续插入消息。")
            return self.conversation.append(
                run_id=run_id, stage=run["stage"], content=content, role="user", kind="user",
            )

    def add_roundtable_message(
        self,
        run_id: str,
        action: str,
        content: str,
        target_role: str | None = None,
        role: str = "产品经理",
        *,
        opponent_role: str | None = None,
        ref_id: str | None = None,
    ) -> dict:
        if self.conversation is None:
            raise WorkflowError("对话记忆存储未配置。")
        if action not in ROUNDTABLE_ACTIONS:
            raise WorkflowError(f"未知圆桌指令：{action}")
        if target_role and target_role not in ROLES:
            raise WorkflowError("圆桌指定角色必须是四个 agent 角色之一。")
        if opponent_role and (action != "debate" or opponent_role not in ROLES or opponent_role == (target_role or "质疑者")):
            raise WorkflowError("辩论需要两个不同的 agent 角色。")
        content = str(content or "").strip()
        if not content:
            raise WorkflowError("圆桌指令内容不能为空。")
        with self._history_lock:
            run = self.store.get(run_id)
            if run["status"] in ("COMPLETED", "STOPPED", "BLOCKED"):
                raise InvalidTransition("当前运行已结束，不能继续插入圆桌指令。")
            if ref_id and not any(item["claim_id"] == ref_id for item in run["blackboard"]["claims"]):
                raise WorkflowError("指定观点不存在于当前讨论。")
            return self.conversation.append(
                run_id=run_id,
                stage=run["stage"],
                content=content,
                role=role,
                kind="roundtable",
                action=action,
                target_role=target_role,
                opponent_role=opponent_role,
                ref_id=ref_id,
            )

    def clarify(self, run_id: str, answer: str | None = None) -> dict:
        """动态澄清：基于想法和已回答内容生成下一轮针对性问题，不改变阶段。"""
        with self._lock:
            run = self.store.get(run_id)
            if run["status"] in ("COMPLETED", "STOPPED", "BLOCKED"):
                raise InvalidTransition("当前运行已结束，不能继续澄清。")
            board = run["blackboard"]
            context = list(board.get("user_context") or [])
            answer = str(answer or "").strip()
            if answer:
                decision_id = f"D{len(board['decisions']) + 1:03d}"
                response = self._response_to_feedback(answer)
                board["decisions"].append({
                    "decision_id": decision_id,
                    "content": answer,
                    "response": response,
                    "writeback": self._writeback_feedback(run, answer, decision_id)["writeback"],
                    "applied_to": self._artifact_target(run),
                    "time": now_iso(),
                    "decided_by": "user:clarification",
                })
                context.append(answer)
                board["user_context"] = context
            framed = self.agents.frame(
                run["idea"], run["constraints"], context, run_id=run["run_id"]
            )
            board.setdefault("generation_sources", {})["clarification"] = framed.get(
                "generation_source", "unknown"
            )
            board["open_questions"] = list(framed.get("open_questions") or [])
            board["clarification_history"].append({
                "round": len(board["clarification_history"]) + 1,
                "answer": answer or None,
                "questions": list(board["open_questions"]),
                "generation_source": framed.get("generation_source", "unknown"),
                "time": now_iso(),
            })
            self._record(run, "CLARIFICATION_UPDATED", {
                "round": len(board["clarification_history"]),
                "answer": answer or None,
                "questions": list(board["open_questions"]),
                "generation_source": framed.get("generation_source", "unknown"),
            })
            return run

    def refine_design(self, run_id: str) -> dict:
        """用真实模型细化契约，结构门通过后才登记新设计基线并使旧评审失效。"""
        from .phase_bridge import r1_to_design_spec

        with self._lock:
            run = self.store.get(run_id)
            board = run["blackboard"]
            current = r1_to_design_spec(run, self.baseline_history)
            previous_review = board.get("semantic_review")
            if isinstance(previous_review, dict) and previous_review:
                # 桥接层只重建结构审查；把上一轮真实语义意见作为修订输入补回，
                # 但不把它登记进新基线，也不沿用旧签核作为通过依据。
                current["design_review"]["semantic_review"] = previous_review
                current["design_review"]["semantic_status"] = str(
                    previous_review.get("semantic_status")
                    or previous_review.get("status")
                    or "PENDING_AGENT_REVIEW"
                )
            current["design_context"] = {
                "scope": (board.get("r1") or {}).get("scope") or {},
                "proposal": board.get("proposal_draft") or "",
            }
            refinement = self.agents.refine_design(
                current, list(board.get("user_context") or [])
            )
            candidate_refinement = {
                **refinement,
                "r1_sha256": current["baseline"]["r1_sha256"],
            }
            # 确定性一致性修复：机械问题（未登记错误码、状态码不一致）就地闭合，
            # 不依赖模型再生成，避免细化→复审反复震荡。语义结论仍由四角色评审给出。
            contract = candidate_refinement.get("contract")
            if isinstance(contract, dict):
                issues = find_issues(contract)
                if issues:
                    fixed, count = repair(contract)
                    if count:
                        candidate_refinement["contract"] = fixed
            previous = board.get("design_refinement")
            board["design_refinement"] = candidate_refinement
            try:
                candidate = r1_to_design_spec(run)
                if candidate["design_review"]["structural_status"] != "PASSED":
                    failed = ", ".join(candidate["design_review"]["failed_checks"])
                    contract = candidate_refinement.get("contract") or {}
                    req_ids = [str(item.get("req_id")) for item in current.get("requirements") or []]
                    model_refs = {
                        str(ref)
                        for entity in contract.get("data_model") or [] if isinstance(entity, dict)
                        for ref in (entity.get("req_refs") or [])
                    }
                    missing = [req_id for req_id in req_ids if req_id not in model_refs]
                    nonfunctional = contract.get("nonfunctional") or []
                    raise AgentExecutionError(
                        f"设计契约细化未通过结构校验：{failed}"
                        f"（缺少数据实体: {', '.join(missing) or '无'}；非功能约束: {len(nonfunctional)} 条）"
                    )
                updated = r1_to_design_spec(run, self.baseline_history)
            except Exception:
                if previous is None:
                    board.pop("design_refinement", None)
                else:
                    board["design_refinement"] = previous
                raise
            board.pop("semantic_review", None)
            board.pop("semantic_risk_acceptance", None)
            self._record(run, "DESIGN_REFINED", {
                "baseline_id": updated["baseline"]["baseline_id"],
                "revision": updated["baseline"]["revision"],
                "parent_baseline_id": updated["baseline"]["parent_baseline_id"],
                "sha256": updated["baseline"]["sha256"],
                "generation_source": refinement["generation_source"],
            })
            return updated

    def override_design_decision(self, run_id: str, decision_id: str, payload: dict) -> dict:
        """人工覆盖确定性消歧裁决；覆盖写入黑板并使旧细化/评审失效。"""
        from .phase_bridge import r1_to_design_spec

        if not isinstance(payload, dict):
            raise WorkflowError("覆盖消歧裁决的请求体必须是对象。", 400)
        with self._lock:
            run = self.store.get(run_id)
            board = run["blackboard"]
            r1 = board.get("r1") or {}
            if run.get("status") != "COMPLETED" or r1.get("status") != "CONFIRMED":
                raise WorkflowError("只有已完成并发布 R1 的运行才能覆盖消歧裁决。", 409)

            current = r1_to_design_spec(run)
            decision = next(
                (item for item in current.get("design_decisions") or []
                 if item.get("decision_id") == decision_id),
                None,
            )
            if decision is None:
                raise WorkflowError(f"未找到消歧裁决 {decision_id}。", 404)
            if not decision.get("overridable"):
                raise WorkflowError(f"消歧裁决 {decision_id} 不允许人工覆盖。", 409)

            overrides = board.get("design_decision_overrides")
            if not isinstance(overrides, dict):
                overrides = {}
            previous_overrides = json.loads(json.dumps(overrides, ensure_ascii=False))
            previous_refinement = board.get("design_refinement")
            previous_review = board.get("semantic_review")
            previous_acceptance = board.get("semantic_risk_acceptance")
            reset = bool(payload.get("reset"))

            if reset:
                if decision_id not in overrides:
                    return current
                removed = overrides.pop(decision_id)
                if overrides:
                    board["design_decision_overrides"] = overrides
                else:
                    board.pop("design_decision_overrides", None)
                event_type = "DESIGN_DECISION_RESET"
                event_payload = {
                    "decision_id": decision_id,
                    "category": decision.get("category"),
                    "previous_reason": str((removed or {}).get("reason") or ""),
                    "invalidated": ["design_refinement", "semantic_review", "semantic_risk_acceptance"],
                }
            else:
                if "value" not in payload:
                    raise WorkflowError("覆盖消歧裁决必须提供 value。", 400)
                reason = str(payload.get("reason") or "").strip()
                if not reason:
                    raise WorkflowError("覆盖消歧裁决必须提供 reason，便于追溯。", 400)
                if len(reason) > 500:
                    raise WorkflowError("覆盖理由不能超过 500 个字符。", 400)
                resolution = str(payload.get("resolution") or "").strip()
                overrides[decision_id] = {
                    "value": payload.get("value"),
                    "reason": reason,
                    "resolution": resolution or None,
                    "decided_by": "user",
                    "decided_at": now_iso(),
                    "previous": {
                        "value": decision.get("value"),
                        "source": decision.get("source"),
                        "confidence": decision.get("confidence"),
                        "resolution": decision.get("resolution"),
                        "original_value": decision.get("original_value"),
                        "original_source": decision.get("original_source"),
                    },
                }
                board["design_decision_overrides"] = overrides
                event_type = "DESIGN_DECISION_OVERRIDDEN"
                event_payload = {
                    "decision_id": decision_id,
                    "category": decision.get("category"),
                    "previous_value": decision.get("value"),
                    "value": payload.get("value"),
                    "reason": reason,
                    "invalidated": ["design_refinement", "semantic_review", "semantic_risk_acceptance"],
                }

            board.pop("design_refinement", None)
            board.pop("semantic_review", None)
            board.pop("semantic_risk_acceptance", None)
            self._record(run, event_type, event_payload)
            try:
                return r1_to_design_spec(run, self.baseline_history)
            except Exception:
                if previous_overrides:
                    board["design_decision_overrides"] = previous_overrides
                else:
                    board.pop("design_decision_overrides", None)
                if previous_refinement is not None:
                    board["design_refinement"] = previous_refinement
                else:
                    board.pop("design_refinement", None)
                if previous_review is not None:
                    board["semantic_review"] = previous_review
                else:
                    board.pop("semantic_review", None)
                if previous_acceptance is not None:
                    board["semantic_risk_acceptance"] = previous_acceptance
                else:
                    board.pop("semantic_risk_acceptance", None)
                self.store.save(run)
                raise

    def semantic_review(self, run_id: str) -> dict:
        """生成设计规格并调用真实 agent 语义评审；不修改 B01 的基线哈希。"""
        from .phase_bridge import apply_semantic_review, r1_to_design_spec

        with self._lock:
            run = self.store.get(run_id)
            board = run["blackboard"]
            design_spec = r1_to_design_spec(run, self.baseline_history)
            previous_review = board.get("semantic_review")
            if isinstance(previous_review, dict) and previous_review:
                # 新一轮评审必须能看到上一轮风险，逐项判断是否真正关闭。
                design_spec["design_review"]["semantic_review"] = previous_review
                design_spec["design_review"]["semantic_status"] = str(
                    previous_review.get("semantic_status")
                    or previous_review.get("status")
                    or "PENDING_AGENT_REVIEW"
                )
            review = self.agents.semantic_review(
                design_spec, list(board.get("user_context") or [])
            )
            updated = apply_semantic_review(design_spec, review)
            run["blackboard"]["semantic_review"] = review
            run["blackboard"].pop("semantic_risk_acceptance", None)
            self._record(run, "DESIGN_SEMANTIC_REVIEWED", {
                "semantic_status": updated["design_review"]["semantic_status"],
                "review_source": review.get("review_source"),
            })
            return updated

    def accept_semantic_risks(self, run_id: str, payload: dict) -> dict:
        """用户逐条接受语义评审风险；绑定当前语义评审与 R1 哈希，变更后自动失效。"""
        from .phase_bridge import apply_semantic_review, r1_to_design_spec

        if not isinstance(payload, dict):
            raise WorkflowError("接受语义风险的请求体必须是对象。", 400)
        reason = str(payload.get("reason") or "").strip() or "用户确认接受当前语义风险"
        with self._lock:
            run = self.store.get(run_id)
            board = run["blackboard"]
            r1 = board.get("r1") or {}
            if run.get("status") != "COMPLETED" or r1.get("status") != "CONFIRMED":
                raise InvalidTransition("只有已完成并发布 R1 的运行才能确认语义风险。", 409)
            semantic = board.get("semantic_review")
            if not isinstance(semantic, dict) or not semantic:
                raise WorkflowError("当前运行还没有语义评审结果。", 409)
            status = str(semantic.get("semantic_status") or semantic.get("status") or "PENDING_AGENT_REVIEW")
            if status == "PASSED":
                raise WorkflowError("语义评审已通过，无需接受风险。", 409)
            risk_ids = semantic_risk_ids(semantic)
            if not risk_ids:
                raise WorkflowError("当前语义评审没有列出的风险项。", 409)
            requested = payload.get("risk_ids")
            if not isinstance(requested, list) or not requested:
                raise WorkflowError("请至少选择一条要接受的语义风险。", 400)
            requested_ids = list(dict.fromkeys(str(item) for item in requested))
            unknown = sorted(set(requested_ids) - set(risk_ids))
            if unknown:
                raise WorkflowError("未知语义风险编号：" + ", ".join(unknown), 400)
            existing = board.get("semantic_risk_acceptance")
            accepted: set[str] = set()
            if isinstance(existing, dict) and (
                existing.get("reviewed_sha256") == semantic.get("reviewed_sha256")
                and existing.get("r1_sha256") == r1.get("sha256")
            ):
                accepted = {str(item) for item in existing.get("accepted_risk_ids") or []}
            accepted.update(requested_ids)
            accepted_ids = [risk_id for risk_id in risk_ids if risk_id in accepted]
            remaining = [risk_id for risk_id in risk_ids if risk_id not in accepted]
            risks = list(semantic.get("risks") or [])
            acceptance = {
                "accepted_risk_ids": accepted_ids,
                "remaining_risk_ids": remaining,
                "reason": reason,
                "decided_by": "user",
                "decided_at": now_iso(),
                "reviewed_sha256": semantic.get("reviewed_sha256"),
                "r1_sha256": r1.get("sha256"),
                "risk_count": len(risks),
            }
            board["semantic_risk_acceptance"] = acceptance
            self._record(run, "SEMANTIC_RISKS_ACCEPTED", {
                "accepted_risk_ids": accepted_ids,
                "remaining_risk_ids": remaining,
                "reason": reason,
                "decided_by": "user",
                "reviewed_sha256": semantic.get("reviewed_sha256"),
                "r1_sha256": r1.get("sha256"),
                "risk_count": len(risks),
            })
            spec = apply_semantic_review(r1_to_design_spec(run, self.baseline_history), semantic)
            return {
                "design_spec": spec,
                "acceptance": acceptance,
                "completion_check": evaluate_completion(run),
            }

    @staticmethod
    def _intervention_summary(event: dict) -> dict | None:
        event_type = str(event.get("type") or "")
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        base = {"sequence": event.get("sequence"), "time": event.get("time"), "type": event_type}
        if event_type == "DISCUSSION_ISSUE_DISPOSED":
            dispositions = payload.get("dispositions") or []
            return {
                **base,
                "actor": "user",
                "title": "处置讨论问题",
                "detail": "；".join(
                    f"{item.get('issue_id')} {item.get('action')}（{item.get('from_status')} → {item.get('to_status')}）"
                    for item in dispositions if isinstance(item, dict)
                ),
                "reason": "",
                "payload": payload,
            }
        mapping = {
            "DISCUSSION_ISSUES_CONTINUED": ("user", "提交问题处置并继续讨论", "processed"),
            "DISCUSSION_ISSUES_RESOLVED": ("user", "处置后进入下一阶段", "processed"),
            "DISCUSSION_ISSUES_BLOCKED": ("user", "处置后仍有阻断本期的问题", "blocking_issue_ids"),
            "DISCUSSION_REVISION_REJECTED": ("agent-review", "修改方案未通过复核", "rejected"),
            "DISCUSSION_APPENDED": ("user", "追加讨论批次", "append"),
            "MAX_ROUNDS_UPDATED": ("user", "调整讨论轮数上限", None),
            "PRD_USER_EDITED": ("user", "编辑 PRD", "decision_id"),
            "DESIGN_DECISION_OVERRIDDEN": ("user", "覆盖消歧裁决", "decision_id"),
            "DESIGN_DECISION_RESET": ("user", "恢复默认消歧裁决", "decision_id"),
            "SEMANTIC_RISKS_ACCEPTED": ("user", "接受语义评审风险", "accepted_risk_ids"),
        }
        if event_type not in mapping:
            return None
        actor, title, key = mapping[event_type]
        detail = ""
        if event_type == "DISCUSSION_APPENDED":
            append = payload.get("append") or {}
            detail = (
                f"追加 {append.get('rounds')} 轮（上限变为 {append.get('new_max_rounds')}）："
                f"{append.get('reason') or payload.get('reason') or ''}"
            )
        elif event_type == "MAX_ROUNDS_UPDATED":
            detail = f"上限 {payload.get('previous')} → {payload.get('max_rounds')}"
        elif event_type == "PRD_USER_EDITED":
            detail = f"PRD 版本 r{payload.get('from_revision')} → r{payload.get('to_revision')}；旧细化与语义评审失效"
        elif event_type in ("DESIGN_DECISION_OVERRIDDEN", "DESIGN_DECISION_RESET"):
            detail = f"裁决 {payload.get('decision_id')}"
        elif event_type == "SEMANTIC_RISKS_ACCEPTED":
            detail = (
                f"接受 {len(payload.get('accepted_risk_ids') or [])} 条风险"
                f"（剩余 {len(payload.get('remaining_risk_ids') or [])} 条）"
            )
        elif key:
            value = payload.get(key)
            if isinstance(value, list):
                detail = ", ".join(str(item) for item in value)
            elif isinstance(value, dict):
                detail = "；".join(f"{k}={v}" for k, v in value.items())
            else:
                detail = str(value or "")
        reason = ""
        if event_type in ("DESIGN_DECISION_OVERRIDDEN", "DESIGN_DECISION_RESET",
                          "SEMANTIC_RISKS_ACCEPTED", "DISCUSSION_APPENDED"):
            reason = str(payload.get("reason") or "")
        return {**base, "actor": actor, "title": title, "detail": detail, "reason": reason, "payload": payload}

    def intervention_log(self, run_id: str) -> dict:
        with self._lock:
            run = self.store.get(run_id)
            entries = []
            for event in run.get("events") or []:
                summary = self._intervention_summary(event)
                if summary is not None:
                    entries.append(summary)
            return {"run_id": run_id, "interventions": entries}

    def list_messages(self, run_id: str) -> list[str]:
        if self.conversation is None:
            return []
        return self.conversation.list(run_id, limit=-1)

    @staticmethod
    def _visual_snapshot(board: dict) -> dict:
        return {
            "claims": [dict(item) for item in board.get("claims", [])],
            "objections": [dict(item) for item in board.get("objections", [])],
            "stances": [dict(item) for item in board.get("stances", [])],
        }

    def _record_visual_change(self, run: dict, action: str, before: dict, reason: str) -> None:
        board = run["blackboard"]
        after = self._visual_snapshot(board)
        entry = {
            "change_id": f"V{len(board['visual_history']) + 1:03d}",
            "sequence": len(run["events"]) + 1,
            "action": action,
            "time": now_iso(),
            "reason": reason,
            "before": before,
            "after": after,
            "added_claims": [item["claim_id"] for item in after["claims"] if item["claim_id"] not in {x["claim_id"] for x in before["claims"]}],
            "removed_claims": [item["claim_id"] for item in before["claims"] if item["claim_id"] not in {x["claim_id"] for x in after["claims"]}],
            "added_objections": [item["objection_id"] for item in after["objections"] if item["objection_id"] not in {x["objection_id"] for x in before["objections"]}],
            "removed_objections": [item["objection_id"] for item in before["objections"] if item["objection_id"] not in {x["objection_id"] for x in after["objections"]}],
        }
        board["visual_history"].append(entry)
        self._record(run, "VISUAL_DIFF_RECORDED", {
            "change_id": entry["change_id"], "action": action,
            "added_claims": entry["added_claims"], "removed_claims": entry["removed_claims"],
            "added_objections": entry["added_objections"], "removed_objections": entry["removed_objections"],
            "reason": reason,
        })

    def _record_scorecard(self, run: dict, stage: str, verdict: dict) -> None:
        board = run["blackboard"]
        open_count = int(verdict.get("open_count") or 0)
        high_count = int(verdict.get("high_count") or 0)
        evidence = [
            f"开放异议 {open_count} 项",
            f"高影响异议 {high_count} 项",
            f"立场分布 {verdict.get('stance_counts', {})}",
        ]
        scorecard = [
            {"dimension": "证据充分性", "score": max(0, 5 - high_count), "reason": "；".join(evidence), "stage": stage},
            {"dimension": "角色共识", "score": 5 if verdict.get("can_proceed") else max(1, 3 - open_count), "reason": str(verdict.get("reason") or ""), "stage": stage},
            {"dimension": "风险处理", "score": 5 if open_count == 0 else max(1, 4 - open_count), "reason": "开放异议 entered、responded、resolved 状态均可追溯。", "stage": stage},
        ]
        board["scorecard"].extend(scorecard)
        self._record(run, "SCORECARD_RECORDED", {"stage": stage, "dimensions": [item["dimension"] for item in scorecard]})

    @staticmethod
    def _record_observation(name: str, payload: dict) -> None:
        try:
            from b03_implementation.observation import record  # type: ignore
            record(name, payload)
        except ImportError:
            pass

    def _apply_roundtable_message(self, run: dict, message: dict) -> None:
        """在阶段边界应用圆桌指令；只写黑板，不推进状态。"""
        board = run["blackboard"]
        content = str(message.get("content") or "").strip()
        action = str(message.get("action") or "")
        prefix = re.match(r"^\[圆桌:([a-z_]+)\]\s*", content)
        if prefix:
            action = prefix.group(1)
            content = content[prefix.end():].strip()
        if action not in ROUNDTABLE_ACTIONS:
            raise WorkflowError(f"未知圆桌指令：{action}")
        target = str(message.get("target_role") or "质疑者")
        if target not in ROLES:
            target = "质疑者"
        ref_id = message.get("ref_id")
        claim = next((item for item in board["claims"] if item["claim_id"] == ref_id), None)
        claim_id = ref_id or (board["claims"][0]["claim_id"] if board["claims"] else "")
        opponent = message.get("opponent_role") if action == "debate" else None

        def reply(role: str, other: dict | None = None) -> dict:
            try:
                return self.agents.roundtable_reply(
                    board, role, action=action, content=content, claim=claim, opponent_reply=other
                )
            except WorkflowError as error:
                return {"role": role, "error": str(error)}

        responses = [reply(target)]
        if opponent:
            first_reply = responses[0] if "reply" in responses[0] else None
            responses.append(reply(opponent, first_reply))

        if action == "call_on":
            board["stances"].append({
                "role": target,
                "stance": "Conditional",
                "reason": f"圆桌点名发言：{content}",
            })
            event_type = "ROUNDTABLE_CALL_ON"
        elif action == "follow_up":
            board["open_questions"].append(f"[圆桌追问->{target}] {content}")
            event_type = "ROUNDTABLE_FOLLOW_UP"
        elif action == "demand_evidence":
            board["objections"].append({
                "objection_id": f"O{len(board['objections']) + 1:03d}",
                "raised_by": target,
                "target_id": claim_id,
                "category": "fact",
                "content": f"圆桌索取证据：{content}",
                "severity": "high",
                "evidence": "证据尚未提供，不能视为已验证。",
                "status": "open",
                "round": run["round"],
                "response": None,
                "resolution_ref": None,
            })
            event_type = "ROUNDTABLE_DEMAND_EVIDENCE"
        else:
            open_objection = next(
                (item for item in board["objections"] if item["status"] == "open"),
                None,
            )
            board["stances"].append({
                "role": target,
                "stance": "Disagree",
                "reason": f"圆桌辩论：{content}",
                "objection_ref": open_objection["objection_id"] if open_objection else None,
            })
            if opponent:
                board["stances"].append({
                    "role": opponent,
                    "stance": "Conditional",
                    "reason": f"圆桌辩论回应：{responses[1].get('reply', '回复失败')}",
                    "objection_ref": open_objection["objection_id"] if open_objection else None,
                })
            event_type = "ROUNDTABLE_DEBATE"

        self._record(run, event_type, {
            "message_id": message.get("message_id"),
            "action": action,
            "target_role": target,
            "opponent_role": opponent,
            "ref_id": ref_id,
            "content": content,
            "responses": responses,
        })
        self._record_observation("roundtable_applied", {
            "run_id": run["run_id"], "action": action, "target_role": target,
        })

    def _artifact_target(self, run: dict) -> str:
        board = run["blackboard"]
        r1 = board.get("r1") or {}
        if r1.get("r1_id"):
            return str(r1["r1_id"])
        return f"BL-{run['run_id']}"

    def _writeback_feedback(self, run: dict, content: str, decision_id: str) -> dict:
        board = run["blackboard"]
        draft = board.get("requirements_draft")
        change = {
            "decision_id": decision_id,
            "content": content,
            "applied_to": self._artifact_target(run),
            "applied_at": now_iso(),
        }
        if isinstance(draft, dict):
            constraints = list(draft.get("constraints") or [])
            constraints.append(f"用户意见写回：{content}（{decision_id}）")
            draft["constraints"] = constraints
            change["writeback"] = "requirements_draft.constraints"
        else:
            change["writeback"] = "blackboard.user_context"
        board.setdefault("feedback_writebacks", []).append(change)
        return change

    @staticmethod
    def _response_to_feedback(content: str) -> str:
        return (
            f"已收到用户意见“{content}”。该意见已写入阶段边界上下文，"
            "相关异议仍由 Agent 根据方案与验证条件复核。"
        )

    def _consume_user_messages(self, run: dict) -> None:
        if self.conversation is None:
            return
        pending = self.conversation.pending(run["run_id"])
        if not pending:
            return
        board = run["blackboard"]
        context = list(board.get("user_context") or [])
        board["user_context"] = context
        consumed = []
        applied_target = self._artifact_target(run)
        for message in pending:
            kind = message.get("kind")
            if kind == "user":
                content = str(message.get("content") or "").strip()
                if not content:
                    continue
                decision_id = f"D{len(board['decisions']) + 1:03d}"
                response = self._response_to_feedback(content)
                writeback = self._writeback_feedback(run, content, decision_id)
                board["decisions"].append({
                    "decision_id": decision_id,
                    "content": content,
                    "response": response,
                    "writeback": writeback["writeback"],
                    "applied_to": applied_target,
                    "time": now_iso(),
                    "decided_by": "user:insert",
                    "source_message_id": message["message_id"],
                })
                context.append(content)
                # A checkpoint reply addresses exactly the prompt shown above
                # its form. Keep the answer as a decision and in the PRD scope.
                question, marker, answer = content.partition("\n我的补充：")
                if marker and question.startswith("澄清问题：") and answer.strip():
                    prompt = question.removeprefix("澄清问题：").strip()
                    for owner in (board, board.get("requirements_draft") or {}):
                        for target in (owner, owner.get("scope") or {}):
                            if prompt in (target.get("open_questions") or []):
                                target["open_questions"] = [q for q in target["open_questions"] if q != prompt]
            elif kind == "roundtable":
                self._apply_roundtable_message(run, message)
                context.append(str(message.get("content") or ""))
            self.conversation.mark_consumed(message["message_id"], applied_target)
            consumed.append(message["message_id"])
        self._record(run, "MESSAGES_CONSUMED", {
            "message_ids": consumed,
            "applied_to": applied_target,
            "stage": run["stage"],
        })
        self._record_observation("messages_consumed", {"run_id": run["run_id"], "message_ids": consumed})

    @staticmethod
    def _skip_target(stage: str, mode: str) -> str | None:
        if mode == "simplified":
            if stage == "PROPOSAL_REVIEW":
                return "HUMAN_CONFIRMATION"
            if stage == "HUMAN_CONFIRMATION":
                return "COMPLETED"
        if mode == "minimal":
            if stage == "CRITIQUE":
                return "EVALUATE"
            if stage == "EVALUATE":
                return "PROPOSAL_REVIEW"
            if stage == "PROPOSAL_REVIEW":
                return "HUMAN_CONFIRMATION"
            if stage == "HUMAN_CONFIRMATION":
                return "COMPLETED"
        return None

    def _finalize_fast_mode_r1(self, run: dict) -> None:
        """简化/极简模式跳过讨论阶段，但终态仍必须发布可被阶段二消费的 R1。"""
        board = run["blackboard"]
        if board.get("r1"):
            return
        if not board.get("requirements_draft"):
            board["requirements_draft"] = self.requirements.prepare_draft(board)
        if not self._signoffs_valid(board.get("signoffs") or []):
            board["signoffs"] = self.agents.review_proposal(
                board, list(board.get("user_context") or [])
            )
        self._consensus_confirm(run, list(ROLES))

    def _complete(self, run: dict, event: str, next_stage: str, payload: dict) -> None:
        previous = run["stage"]
        mode = run.get("mode", "full")
        target = next_stage
        skipped: list[str] = []
        while True:
            following = self._skip_target(target, mode)
            if not following:
                break
            skipped.append(target)
            target = following
        if skipped:
            self._record(run, "STAGE_SKIPPED", {
                "from": previous, "skipped": skipped, "to": target, "mode": mode,
            })
        if target == "COMPLETED" and mode != "full":
            self._finalize_fast_mode_r1(run)
            if not run["blackboard"].get("r1"):
                # 快速模式签核期间收到了新说明，保留下一次推进的入口。
                return
        run["stage"] = target
        if target == "PROPOSAL_REVIEW":
            self._prepare_review(run)
        run["status"] = "COMPLETED" if target == "COMPLETED" else "READY"
        self._record(run, event, {**payload, "from": previous, "to": target})

    @staticmethod
    def _validate_claims(claims: list) -> None:
        if not isinstance(claims, list) or {item.get("role") for item in claims} != set(ROLES) or len(claims) != len(ROLES):
            raise AgentExecutionError("B04 输出未包含四个不同角色的独立观点。")
        for claim in claims:
            if not all(claim.get(field) for field in ("claim", "reason", "evidence", "impact")):
                raise AgentExecutionError(f"角色 {claim.get('role', '未知')} 的观点缺少理由、证据或影响。")

    def _apply_critique(self, run: dict, result: dict) -> list[str]:
        board = run["blackboard"]
        claims = {item["claim_id"] for item in board["claims"]}

        def objection_key(item: dict) -> tuple:
            return (item["raised_by"], item["target_id"], item["category"], item["severity"], "".join(item["content"].split()))

        closed_evidence = {
            (objection_key(item), "".join(str(item.get("evidence") or "").split()))
            for item in board["objections"] if item["status"] in ("resolved", "deferred")
        }
        active_statuses = ("open", "responded", "pending_review")
        existing_by_key = {
            objection_key(item): item
            for item in board["objections"]
            if item.get("status") in active_statuses
        }
        for objection in result.get("objections", []):
            if not all(objection.get(field) for field in ("raised_by", "target_id", "category", "content", "severity", "evidence", "status")):
                raise AgentExecutionError("批判结果缺少异议对象、理由、证据或状态。")
            if objection["target_id"] not in claims:
                raise AgentExecutionError("异议指向了不存在的观点。")
            if objection["severity"] not in ("low", "medium", "high") or objection["category"] not in ("fact", "value", "tradeoff"):
                raise AgentExecutionError("异议分类或严重级别不合法。")
            key = objection_key(objection)
            if key in existing_by_key:
                # 同一问题在多轮重复提出时归并到同一编号，并保留新增证据与轮次。
                target = existing_by_key[key]
                history = target.setdefault("evidence_history", [])
                entry = {"round": run["round"], "evidence": objection["evidence"]}
                if entry not in history:
                    history.append(entry)
                rounds = target.setdefault("rounds_seen", [target.get("round")])
                if run["round"] not in rounds:
                    rounds.append(run["round"])
                continue
            if (key, "".join(str(objection["evidence"]).split())) in closed_evidence:
                continue
            created = {
                **objection, "objection_id": f"O{len(board['objections']) + 1:03d}",
                "round": run["round"], "response": None, "resolution_ref": None,
                "evidence_history": [{"round": run["round"], "evidence": objection["evidence"]}],
                "rounds_seen": [run["round"]],
            }
            board["objections"].append(created)
            existing_by_key[key] = created
        board["stances"] = result.get("stances", [])
        if {item.get("role") for item in board["stances"]} != set(ROLES):
            raise AgentExecutionError("本轮立场记录未覆盖四个角色。")
        return self._apply_objection_resolutions(run, result)

    def _apply_objection_resolutions(self, run: dict, result: dict) -> list[str]:
        board = run["blackboard"]
        open_items = {item["objection_id"]: item for item in board["objections"] if item["status"] == "open"}
        accepted = set(open_items).intersection(result.get("resolved_ids", []))
        reasons = result.get("resolution_reasons", {})
        scope = board.get("discussion_scope")
        addressed = []
        if scope:
            accepted = {ref for ref in accepted if isinstance(reasons.get(ref), str) and reasons[ref].strip()}
            for group in scope["decisions"]:
                refs = group["objection_ids"]
                if not accepted.issuperset(refs):
                    continue
                deferred = group["disposition"] == "defer"
                decision_id = f"D{len(board['decisions']) + 1:03d}"
                board["decisions"].append({
                    "decision_id": decision_id, "kind": "scope_deferred" if deferred else "scope_adopted",
                    "content": group["change"], "verification_needed": group["check"], "objection_refs": refs,
                    "decided_by": "agent:scope_review", "round": run["round"],
                })
                for ref in refs:
                    item = open_items[ref]
                    item["status"] = "responded" if deferred else "resolved"
                    item["resolution_ref"] = decision_id
                    item["response"] = reasons[ref]
                    if deferred:
                        item["verification_needed"] = group["check"]
                    item["resolution"] = self._objection_resolution(
                        "deferred" if deferred else "resolved",
                        reasons[ref],
                        decided_by="agent:critique",
                        decision_id=decision_id,
                        verification=group["check"] if deferred else "",
                        evidence_refs=[ref],
                    )
                    addressed.append(ref)
            if addressed:
                board["proposal_draft"] = ""
        else:
            for ref, item in open_items.items():
                if ref in accepted:
                    item["status"] = "resolved"
                    reason = reasons.get(ref) or "本地规则已完成本轮演示复核。"
                    item["response"] = reason
                    item["resolution"] = self._objection_resolution(
                        "resolved",
                        reason,
                        decided_by="agent:critique",
                        evidence_refs=[ref],
                    )
                    addressed.append(ref)
        return addressed

    def _evaluate_discussion(self, run: dict) -> None:
        board = run["blackboard"]
        previous = self._previous_open_count(run)
        critique = next((event["payload"] for event in reversed(run["events"]) if event["type"] == "CRITIQUE_COMPLETED"), {})
        verdict = self.evaluator.evaluate_discussion(
            board, run["round"], previous, len(critique.get("addressed_objections") or []),
        )
        run["latest_consensus"] = verdict
        self._record_scorecard(run, "DISCUSSION", verdict)
        self._record(run, "CONSENSUS_EVALUATED", verdict)
        if run["scenario"] == "normal" and verdict["open_count"]:
            self._prepare_objection_guidance(run)
        budget = self._budget(run)
        signature = self._progress_signature(run)
        history = budget.setdefault("progress_history", [])
        same_as_previous = bool(history) and history[-1].get("signature") == signature
        budget["no_progress_rounds"] = int(budget.get("no_progress_rounds") or 0) + 1 if same_as_previous else 0
        history.append({
            "round": run["round"],
            "signature": signature,
            "open_count": verdict["open_count"],
            "no_progress_rounds": budget["no_progress_rounds"],
            "at": now_iso(),
        })
        if verdict["needs_human"] and run["scenario"] == "value_conflict" and all(
            item.get("generation_source") == "local-offline-fallback" and item["category"] == "value"
            for item in board["objections"] if item["status"] == "open"
        ):
            self._auto_debate(run)
        elif verdict["open_count"] and board.get("discussion_scope") and not critique.get("addressed_objections"):
            reason = "统一方案仍有异议。补充首版范围或已有证据后可继续复审。"
            self._set_stop(run, "REVIEW_STOPPED", reason)
            issue_ids = self._sync_discussion_issues(run)
            self._record(run, "DISCUSSION_REVIEW_STOPPED", {
                "reason": reason,
                "stop_reason": "REVIEW_STOPPED",
                "open_count": verdict["open_count"],
                "issues": issue_ids,
            })
        elif verdict["conditional_convergence"]:
            # 四位角色均已条件同意、无高影响阻断、开放数持续下降：再跑一轮不会改变结论。
            # 剩余异议如实转成「待验证」而非「已解决」，随 R1 带入验证计划。
            deferred = self._defer_open_objections(run)
            self._clear_stop(run)
            self._complete(run, "DISCUSSION_CONVERGED", "PROPOSAL_REVIEW", {
                "reason": verdict["conditional_reason"], "conditional": True, "deferred": deferred,
            })
        elif verdict["open_count"] and not critique.get("addressed_objections") and self._scope_unavailable_this_round(run):
            # 本轮没能形成统一方案，各角色只能各自为政地重复提异议；再跑一轮不会改变结果。
            # 立即停下，要求用户补充首版范围或证据，而不是空转到达 BUDGET_STOPPED。
            reason = "未能整合出统一的首版方案，继续批判无法收敛。补充首版范围或已有证据后可继续。"
            self._set_stop(run, "SCOPE_STOPPED", reason)
            issue_ids = self._sync_discussion_issues(run)
            self._record(run, "DISCUSSION_SCOPE_STOPPED", {
                "reason": reason,
                "stop_reason": "SCOPE_STOPPED",
                "open_count": verdict["open_count"],
                "issues": issue_ids,
            })
        elif verdict["open_count"] > 0 and int(budget.get("no_progress_rounds") or 0) >= MAX_NO_PROGRESS_ROUNDS:
            reason = f"连续 {MAX_NO_PROGRESS_ROUNDS} 轮没有新增证据、方案或状态变化，已暂停自动讨论。"
            self._set_stop(run, "NO_PROGRESS", reason)
            issue_ids = self._sync_discussion_issues(run)
            issues = board.get("discussion_issues") or []
            blockers = [
                {
                    "issue_id": item.get("issue_id"),
                    "objection_id": item.get("objection_id"),
                    "severity": item.get("severity"),
                    "content": item.get("content"),
                    "suggestion": (
                        (item.get("guidance") or {}).get("proposal")
                        or (item.get("guidance") or {}).get("plain_summary")
                        or item.get("verification")
                    ),
                }
                for item in issues if item.get("status") != "resolved"
            ]
            self._record(run, "NO_PROGRESS_STOPPED", {
                "reason": reason,
                "stop_reason": "NO_PROGRESS",
                "open_count": verdict["open_count"],
                "issues": issue_ids,
                "blockers": blockers,
                "available_actions": ["revise", "accept", "defer", "append"],
            })
        elif verdict["open_count"] > 0 and (blocker := self._round_budget_blocker(run)):
            code, reason = blocker
            self._set_stop(run, code, reason)
            issue_ids = self._sync_discussion_issues(run)
            self._record(run, "BUDGET_STOPPED", {
                "reason": reason,
                "stop_reason": code,
                "open_count": verdict["open_count"],
                "issues": issue_ids,
            })
        elif verdict["open_count"] > 0 and run["round"] < run["max_rounds"]:
            self._advance_round(run)
            run["stage"] = "CRITIQUE"
            run["status"] = "READY"
            self._clear_stop(run)
            self._record(run, "CRITIQUE_LOOP", {"from": "EVALUATE", "to": "CRITIQUE", "next_round": run["round"]})
        elif verdict["open_count"] > 0:
            reason = "达到最大轮数仍有开放异议；停止不等于达成共识。"
            self._set_stop(run, "ROUND_BUDGET_EXHAUSTED", reason)
            issue_ids = self._sync_discussion_issues(run)
            self._record(run, "BUDGET_STOPPED", {
                "reason": reason,
                "stop_reason": "ROUND_BUDGET_EXHAUSTED",
                "open_count": verdict["open_count"],
                "issues": issue_ids,
            })
        else:
            self._clear_stop(run)
            self._complete(run, "DISCUSSION_CONVERGED", "PROPOSAL_REVIEW", {"reason": verdict["reason"]})

    ACTIVE_ISSUE_STATUSES = ("pending", "in_review", "pending_review")

    @staticmethod
    def _issue_status_for_objection(status: str, fallback: str = "pending") -> str:
        return {
            "open": "pending",
            "pending": "pending",
            "responded": "deferred",
            "in_review": "in_review",
            "pending_review": "pending_review",
            "resolved": "resolved",
            "rejected": "resolved",
            "deferred": "deferred",
            "accepted_risk": "accepted_risk",
        }.get(str(status or ""), fallback)

    def _build_discussion_issues(self, run: dict, previous: list[dict] | None = None) -> list[dict]:
        board = run["blackboard"]
        stored = previous if previous is not None else board.get("discussion_issues") or []
        existing = {
            item.get("objection_id"): dict(item)
            for item in stored if isinstance(item, dict) and item.get("objection_id")
        }
        highest = 0
        for item in existing.values():
            suffix = str(item.get("issue_id") or "").split("-")[-1]
            if suffix.isdigit():
                highest = max(highest, int(suffix))
        issues: list[dict] = []
        seen: set[str] = set()
        for objection in board.get("objections") or []:
            if not isinstance(objection, dict):
                continue
            objection_id = str(objection.get("objection_id") or "")
            if not objection_id or objection_id in seen:
                continue
            seen.add(objection_id)
            status = self._issue_status_for_objection(objection.get("status"))
            existing_issue = existing.get(objection_id)
            if existing_issue is None and status == "resolved":
                continue
            if existing_issue is None:
                highest += 1
                existing_issue = {
                    "issue_id": f"ISS-{highest:03d}",
                    "objection_id": objection_id,
                    "source": "objection",
                    "original_content": objection.get("content") or "",
                    "content": objection.get("content") or "",
                    "resolution": "",
                    "edited_content": "",
                    "resolved_by": "",
                    "status": status,
                    "issue_version": 1,
                    "history": [],
                }
            issue = existing_issue
            # 兼容旧记录：把旧的 open/responded 等状态映射到新状态并保留原值。
            stored_status = issue.get("status")
            if stored_status in ("open", "responded"):
                issue["legacy_status"] = stored_status
                issue["legacy_source"] = "旧记录状态映射"
                issue["status"] = self._issue_status_for_objection(stored_status)
            elif stored_status == "pending_review":
                issue["status"] = "pending_review"
            elif stored_status in ("accepted_risk", "deferred") and objection.get("status") in ("open", "responded"):
                issue["status"] = stored_status
            else:
                issue["status"] = status
            guidance = objection.get("guidance") or issue.get("guidance") or {}
            issue.update({
                "issue_id": str(issue.get("issue_id") or f"ISS-{highest:03d}"),
                "objection_id": objection_id,
                "source": issue.get("source") or "objection",
                "category": objection.get("category") or issue.get("category") or "",
                "severity": objection.get("severity") or issue.get("severity") or "",
                "raised_by": objection.get("raised_by") or issue.get("raised_by") or "",
                "target_id": objection.get("target_id") or issue.get("target_id") or "",
                "req_refs": list(issue.get("req_refs") or objection.get("req_refs") or []),
                "content": objection.get("content") or issue.get("content") or "",
                "evidence": objection.get("evidence") or issue.get("evidence") or "",
                "evidence_history": list(objection.get("evidence_history") or issue.get("evidence_history") or []),
                "rounds_seen": list(objection.get("rounds_seen") or issue.get("rounds_seen") or [objection.get("round") or run.get("round", 0)]),
                "round": objection.get("round") or issue.get("round") or run.get("round", 0),
                "guidance": json.loads(json.dumps(guidance, ensure_ascii=False)) if guidance else None,
                "suggestion": guidance.get("proposal") or guidance.get("plain_summary") or issue.get("suggestion") or "",
                "verification": issue.get("verification") or guidance.get("check") or guidance.get("proposal") or "",
            })
            if issue.get("legacy_status") == "open":
                issue["legacy_status"] = "open"
            issue.setdefault("original_content", issue.get("content") or "")
            issue.setdefault("resolution", "")
            issue.setdefault("edited_content", "")
            issue.setdefault("resolved_by", "")
            issue.setdefault("issue_version", 1)
            issue.setdefault("history", [])
            issues.append(issue)
        for objection_id, issue in existing.items():
            if objection_id not in seen:
                issues.append(issue)
        return issues

    def _sync_discussion_issues(self, run: dict) -> list[str]:
        board = run["blackboard"]
        issues = self._build_discussion_issues(run, board.get("discussion_issues"))
        for issue in issues:
            issue["updated_at"] = now_iso()
        board["discussion_issues"] = issues
        return [
            item["issue_id"] for item in issues
            if item.get("status") in self.ACTIVE_ISSUE_STATUSES
            or (item.get("status") == "deferred" and item.get("blocking"))
        ]

    def completion_check(self, run_id: str, *, persist: bool = False) -> dict:
        with self._lock:
            run = self.get(run_id)
            report = evaluate_completion(run)
            if persist:
                run["blackboard"]["completion_check"] = report
                self.store.save(run)
            return report

    def append_discussion_api(self, run_id: str, payload: dict) -> dict:
        return self.append_discussion(run_id, payload)

    def list_discussion_issues(self, run_id: str) -> dict:
        with self._lock:
            run = self.store.get(run_id)
            stored = run["blackboard"].get("discussion_issues")
            issues = self._build_discussion_issues(run, stored)
            return {
                "run_id": run_id,
                "issues": issues,
                "open_count": sum(1 for item in issues if item.get("status") in self.ACTIVE_ISSUE_STATUSES or (item.get("status") == "deferred" and item.get("blocking"))),
                "round": run.get("round", 0),
                "max_rounds": run.get("max_rounds", 0),
                "budget": self.budget_view(run),
                "stop_reason": self._budget(run).get("stop_reason"),
            }

    def update_max_rounds(self, run_id: str, max_rounds: Any) -> dict:
        with self._lock:
            run = self.store.get(run_id)
            try:
                value = int(max_rounds)
            except (TypeError, ValueError) as error:
                raise WorkflowError("最大批判轮数必须是整数。") from error
            if not 1 <= value <= MAX_CRITIQUE_ROUNDS:
                raise WorkflowError(f"最大批判轮数必须在 1—{MAX_CRITIQUE_ROUNDS} 之间。")
            if run["blackboard"].get("r1") or run["status"] == "COMPLETED":
                raise InvalidTransition("已发布 R1 的讨论不能再修改轮数上限。", 409)
            if run["status"] == "RUNNING":
                raise InvalidTransition("讨论正在运行，请等待本阶段结束后再修改轮数上限。", 409)
            budget = self._budget(run)
            if budget.get("appends"):
                raise WorkflowError("该讨论已追加过批次，请使用追加讨论入口。", 409)
            if value < int(run.get("round") or 0):
                raise WorkflowError("轮数上限不能低于当前已进行的轮次。", 409)
            previous = run.get("max_rounds")
            run["max_rounds"] = value
            budget["batch_round_limit"] = value
            self._record(run, "MAX_ROUNDS_UPDATED", {"previous": previous, "max_rounds": value})
            return run

    def continue_with_issues(self, run_id: str, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WorkflowError("处理问题清单的请求体必须是对象。", 400)
        with self._lock:
            run = self.store.get(run_id)
            board = run["blackboard"]
            expected = str(payload.get("expected_event_id") or "")
            entries = payload.get("issues")
            issues = board.get("discussion_issues") if isinstance(board.get("discussion_issues"), list) else []
            by_id = {item.get("issue_id"): item for item in issues if isinstance(item, dict)}
            last_event_id = run["events"][-1]["event_id"] if run["events"] else ""
            if expected and expected != last_event_id and isinstance(entries, list) and entries:
                requested_ids = [str(entry.get("issue_id") or "") for entry in entries if isinstance(entry, dict)]
                if requested_ids and all(
                    by_id.get(issue_id, {}).get("last_request_event_id") == expected
                    and by_id.get(issue_id, {}).get("status") != "pending"
                    for issue_id in requested_ids
                ):
                    # 重复提交同一次处置：只生效一次，返回当前运行状态。
                    return run
            if board.get("r1") or run["status"] == "COMPLETED":
                raise InvalidTransition("讨论已完成并发布 R1，不能再处理问题清单。", 409)
            if run["status"] != "STOPPED":
                raise InvalidTransition("只有已停止的需求讨论才能处理问题清单并继续。", 409)
            if not isinstance(entries, list) or not entries:
                raise WorkflowError("请至少选择一条问题进行处理。", 400)
            if not issues:
                self._sync_discussion_issues(run)
                issues = board.get("discussion_issues") or []
                by_id = {item.get("issue_id"): item for item in issues if isinstance(item, dict)}
            if expected and expected != last_event_id:
                raise InvalidTransition("讨论状态已更新，请重新查看后再试。", 409)

            normalized: list[dict[str, Any]] = []
            seen: set[str] = set()
            for index, entry in enumerate(entries, 1):
                if not isinstance(entry, dict):
                    raise WorkflowError(f"第 {index} 条问题处理格式不正确。", 400)
                issue_id = str(entry.get("issue_id") or "").strip()
                if not issue_id or issue_id in seen:
                    raise WorkflowError("问题编号不能为空或重复。", 400)
                seen.add(issue_id)
                issue = by_id.get(issue_id)
                if issue is None:
                    raise WorkflowError(f"未找到问题 {issue_id}。", 404)
                if issue.get("status") not in self.ACTIVE_ISSUE_STATUSES and not (
                    issue.get("status") == "deferred" and issue.get("blocking")
                ):
                    raise WorkflowError(f"问题 {issue_id} 当前不是待处理状态，无需重复处理。", 409)
                if "expected_version" in entry and str(entry.get("expected_version")) != str(issue.get("issue_version") or 1):
                    raise WorkflowError(f"问题 {issue_id} 已被更新，请刷新后再处理。", 409)
                raw_action = str(entry.get("action") or entry.get("disposition") or "resolved").strip()
                action = {"edit": "revise", "resolved": "resolved", "deferred": "defer", "accept": "accept",
                          "revise": "revise", "defer": "defer"}.get(raw_action)
                if action is None:
                    raise WorkflowError("问题处理方式必须是 revise、accept、defer（或兼容的 edit/resolved/deferred）。", 400)
                content = str(entry.get("content") or entry.get("edited_content") or entry.get("proposed_change") or "").strip()
                resolution = str(entry.get("resolution") or entry.get("reason") or "").strip()
                verification = str(entry.get("verification") or entry.get("acceptance") or "").strip()
                impact = str(entry.get("impact") or "").strip()
                reviewer = str(entry.get("reviewer") or "").strip() or None
                blocking = bool(entry.get("blocking", False))
                if action == "revise":
                    if not content:
                        raise WorkflowError(f"修改方案必须填写具体修改内容（{issue_id}）。", 400)
                elif action in ("accept", "defer") and not resolution:
                    raise WorkflowError(f"处理问题 {issue_id} 必须填写理由或处置说明。", 400)
                elif action == "resolved" and not resolution and not content:
                    raise WorkflowError(f"处理问题 {issue_id} 必须填写处置说明。", 400)
                normalized.append({
                    "issue_id": issue_id,
                    "action": action,
                    "content": content,
                    "resolution": resolution or content,
                    "verification": verification,
                    "impact": impact,
                    "reviewer": reviewer,
                    "blocking": blocking,
                })

            objections_by_id = {
                item.get("objection_id"): item
                for item in board.get("objections") or [] if isinstance(item, dict)
            }
            remaining_open = {
                oid for oid, item in objections_by_id.items()
                if isinstance(oid, str) and item.get("status") == "open"
            }
            for entry in normalized:
                if entry["action"] == "revise":
                    continue
                issue = by_id[entry["issue_id"]]
                if entry["action"] == "defer" and entry["blocking"]:
                    continue
                remaining_open.discard(str(issue.get("objection_id") or ""))
            if remaining_open or any(entry["action"] == "defer" and entry["blocking"] for entry in normalized):
                if int(run.get("round") or 0) >= int(self._budget(run).get("cumulative_round_limit") or MAX_CUMULATIVE_ROUNDS):
                    raise WorkflowError(
                        f"已达到累计讨论轮数上限（{self._budget(run).get('cumulative_round_limit')} 轮），"
                        "请把剩余问题标记为已解决或接受保留后再继续。",
                        409,
                    )

            action_labels = {
                "resolved": "已解决", "revise": "修改方案", "accept": "接受保留",
                "defer": "暂不处理",
            }
            request_event_id = expected or last_event_id
            disposition_log: list[dict[str, Any]] = []
            revision_rejections: list[dict[str, Any]] = []
            for entry in normalized:
                issue = by_id[entry["issue_id"]]
                objection_id = str(issue.get("objection_id") or "")
                objection = objections_by_id.get(objection_id)
                decision_id = f"D{len(board.get('decisions') or []) + 1:03d}"
                issue.setdefault("history", [])
                from_status = issue.get("status")
                issue["issue_version"] = int(issue.get("issue_version") or 1) + 1
                issue["last_request_event_id"] = request_event_id
                issue["updated_at"] = now_iso()
                review_result = None
                if entry["action"] == "revise":
                    issue["original_content"] = issue.get("original_content") or issue.get("content") or ""
                    issue["proposed_change"] = entry["content"]
                    issue["edited_content"] = entry["content"]
                    issue["content"] = entry["content"]
                    issue["status"] = "pending_review"
                    issue["reviewer"] = entry["reviewer"] or issue.get("raised_by") or "产品经理"
                    if objection is not None:
                        objection["content"] = entry["content"]
                        objection["status"] = "pending_review"
                        objection["response"] = f"用户提交修改方案，等待 {issue['reviewer']} 复核：{entry['content']}"
                    review_result = self.agents.review_issue_revision(board, issue, reviewer=entry["reviewer"])
                    issue["last_review"] = review_result
                    issue["reviewed_at"] = review_result.get("reviewed_at")
                    issue["reviewer"] = review_result.get("reviewer")
                    issue["reviewer_substituted"] = bool(review_result.get("reviewer_substituted"))
                    if review_result.get("decision") == "approved":
                        issue["status"] = "resolved"
                        issue["resolution"] = f"修改方案复核通过：{entry['content']}"
                        issue["resolution_ref"] = decision_id
                        issue["resolved_by"] = review_result.get("reviewer") or "agent:review"
                        review_note = f"{issue['resolved_by']} 复核通过：{review_result.get('reason')}"
                        if objection is not None:
                            objection["status"] = "resolved"
                            objection["resolution_ref"] = decision_id
                            objection["response"] = f"用户修改方案并经{issue['resolved_by']}复核通过：{entry['content']}（{review_result.get('reason')}）"
                            objection["resolution"] = self._objection_resolution(
                                "resolved", objection["response"], decided_by=f"review:{issue['resolved_by']}",
                                decision_id=decision_id,
                                verification="；".join(review_result.get("conditions") or []),
                                evidence_refs=[objection_id, decision_id],
                            )
                        decision_kind = "user_issue_revised"
                        decision_content = f"{entry['content']}（{review_note}）"
                        verification = "；".join(review_result.get("conditions") or [])
                        note = (
                            f"问题 {entry['issue_id']}（{objection_id or '无异议编号'}）修改方案："
                            f"{entry['content']}；{review_note}"
                        )
                    else:
                        issue["status"] = "pending"
                        issue["review_reason"] = review_result.get("reason") or "复核未通过"
                        if objection is not None:
                            objection["status"] = "open"
                            objection["content"] = entry["content"]
                            objection["response"] = (
                                f"用户修改方案未通过{issue['reviewer']}复核：{issue['review_reason']}"
                            )
                        decision_kind = "user_issue_revision_rejected"
                        decision_content = f"{entry['content']}（复核未通过：{issue['review_reason']}）"
                        verification = ""
                        note = f"问题 {entry['issue_id']} 修改方案未通过复核：{issue['review_reason']}"
                        revision_rejections.append({
                            "issue_id": entry["issue_id"],
                            "reviewer": issue.get("reviewer"),
                            "reason": issue["review_reason"],
                        })
                elif entry["action"] == "accept":
                    issue["status"] = "accepted_risk"
                    issue["resolution"] = entry["resolution"]
                    issue["resolution_ref"] = decision_id
                    issue["resolved_by"] = "user"
                    issue["accepted_by"] = "user"
                    issue["impact"] = entry["impact"]
                    if entry["verification"]:
                        issue["verification"] = entry["verification"]
                    issue["blocking"] = False
                    if objection is not None:
                        objection["status"] = "accepted_risk"
                        objection["resolution_ref"] = decision_id
                        objection["response"] = f"用户接受保留：{entry['resolution']}"
                        if entry["impact"]:
                            objection["impact"] = entry["impact"]
                        objection["resolution"] = self._objection_resolution(
                            "accepted_risk", objection["response"], decided_by="user:issue-editor",
                            decision_id=decision_id,
                            verification=entry["verification"] or issue.get("verification") or "",
                            evidence_refs=[objection_id, decision_id],
                            affected_req_ids=list(issue.get("req_refs") or []),
                        )
                    decision_kind = "user_issue_accepted_risk"
                    decision_content = entry["resolution"]
                    verification = entry["verification"] or issue.get("verification") or ""
                    note = f"问题 {entry['issue_id']}（{objection_id or '无异议编号'}）接受保留：{decision_content}"
                    if entry["impact"]:
                        note += f"；影响范围：{entry['impact']}"
                elif entry["action"] == "defer":
                    status = "deferred"
                    issue["status"] = status
                    issue["resolution"] = entry["resolution"]
                    issue["resolution_ref"] = decision_id
                    issue["resolved_by"] = "user"
                    issue["blocking"] = entry["blocking"]
                    if entry["verification"]:
                        issue["verification"] = entry["verification"]
                    if objection is not None:
                        objection["status"] = status
                        objection["resolution_ref"] = decision_id
                        objection["response"] = (
                            f"用户暂不处理{'（阻断本期）' if entry['blocking'] else ''}：{entry['resolution']}"
                        )
                        objection["verification_needed"] = (
                            entry["verification"] or issue.get("verification") or entry["resolution"]
                        )
                        objection["resolution"] = self._objection_resolution(
                            "deferred" if not entry["blocking"] else "open",
                            objection["response"], decided_by="user:issue-editor",
                            decision_id=decision_id, verification=objection["verification_needed"],
                            evidence_refs=[objection_id, decision_id],
                            affected_req_ids=list(issue.get("req_refs") or []),
                        )
                    decision_kind = "user_issue_deferred"
                    decision_content = entry["resolution"]
                    verification = entry["verification"] or issue.get("verification") or ""
                    note = f"问题 {entry['issue_id']}（{objection_id or '无异议编号'}）暂不处理：{decision_content}"
                else:
                    status = "resolved"
                    issue["status"] = status
                    issue["resolution"] = entry["resolution"]
                    issue["resolution_ref"] = decision_id
                    issue["resolved_by"] = "user"
                    issue["blocking"] = False
                    if entry["verification"]:
                        issue["verification"] = entry["verification"]
                    if objection is not None:
                        objection["status"] = status
                        objection["resolution_ref"] = decision_id
                        objection["response"] = f"用户标记为已解决：{entry['resolution']}"
                        objection["resolution"] = self._objection_resolution(
                            "resolved", objection["response"], decided_by="user:issue-editor",
                            decision_id=decision_id,
                            verification=entry["verification"] or issue.get("verification") or "",
                            evidence_refs=[objection_id, decision_id],
                            affected_req_ids=list(issue.get("req_refs") or []),
                        )
                    decision_kind = "user_issue_resolved"
                    decision_content = entry["resolution"]
                    verification = entry["verification"] or issue.get("verification") or ""
                    note = f"问题 {entry['issue_id']}（{objection_id or '无异议编号'}）已解决：{decision_content}"
                issue["history"].append({
                    "at": now_iso(),
                    "action": entry["action"],
                    "action_label": action_labels[entry["action"]],
                    "by": "user",
                    "from_status": from_status,
                    "to_status": issue.get("status"),
                    "reason": entry["resolution"] if entry["action"] != "revise" else entry["content"],
                    "impact": entry.get("impact") or "",
                    "blocking": entry.get("blocking", False),
                    "review": review_result,
                    "request_event_id": request_event_id,
                })
                board.setdefault("decisions", []).append({
                    "decision_id": decision_id,
                    "kind": decision_kind,
                    "issue_id": entry["issue_id"],
                    "objection_refs": [objection_id] if objection_id else [],
                    "content": decision_content,
                    "verification_needed": verification,
                    "decided_by": "user:issue-editor",
                    "round": run["round"],
                    "time": now_iso(),
                })
                if note:
                    if verification:
                        note += f"；上线前核实：{verification}"
                    board.setdefault("user_context", []).append(note)
                disposition_log.append({
                    "issue_id": entry["issue_id"],
                    "action": entry["action"],
                    "from_status": from_status,
                    "to_status": issue.get("status"),
                    "blocking": entry.get("blocking", False),
                    "review": review_result,
                })
            board["discussion_issues"] = issues
            self._record(run, "DISCUSSION_ISSUE_DISPOSED", {
                "request_event_id": request_event_id,
                "dispositions": disposition_log,
            })
            if revision_rejections:
                # 修改方案未通过复核：保持待处理并停下来，让用户看到原因后继续修改。
                reason = "；".join(
                    f"{item['issue_id']} 未通过 {item['reviewer']} 复核：{item['reason']}"
                    for item in revision_rejections
                )
                self._set_stop(run, "REVISION_REJECTED", reason)
                issue_ids = self._sync_discussion_issues(run)
                board["discussion_issues"] = issues
                self._record(run, "DISCUSSION_REVISION_REJECTED", {
                    "reason": reason,
                    "stop_reason": "REVISION_REJECTED",
                    "rejected": revision_rejections,
                    "issues": issue_ids,
                })
                return run

            open_objections = [
                item for item in board.get("objections") or []
                if item.get("status") in ("open", "pending_review")
            ]
            blocking_issues = [
                item for item in issues
                if item.get("status") in self.ACTIVE_ISSUE_STATUSES
                or (item.get("status") == "deferred" and item.get("blocking"))
            ]
            processed_ids = [entry["issue_id"] for entry in normalized]
            if not open_objections and not blocking_issues:
                if run["stage"] == "EVALUATE":
                    self._clear_stop(run)
                    self._complete(run, "DISCUSSION_ISSUES_RESOLVED", "PROPOSAL_REVIEW", {
                        "reason": "用户处理问题清单后已无开放异议。",
                        "processed": processed_ids,
                    })
                else:
                    run["status"] = "READY"
                    self._clear_stop(run)
                    self._record(run, "DISCUSSION_ISSUES_RESOLVED", {
                        "reason": "用户处理问题清单后已无开放异议。",
                        "processed": processed_ids,
                    })
                return run if payload.get("resume_only") is True else self.run_until_control_point(run_id)
            if not open_objections and blocking_issues:
                reason = "仍有标记为阻断本期的暂不处理问题，需先处理或取消阻断。"
                self._set_stop(run, "BLOCKING_ISSUES_REMAIN", reason)
                self._sync_discussion_issues(run)
                self._record(run, "DISCUSSION_ISSUES_BLOCKED", {
                    "reason": reason,
                    "stop_reason": "BLOCKING_ISSUES_REMAIN",
                    "processed": processed_ids,
                    "blocking_issue_ids": [item.get("issue_id") for item in blocking_issues],
                })
                return run

            # 仍有开放异议：未用完当前批次则推进到下一轮；否则按用户显式继续追加 1 轮批次。
            if int(run.get("round") or 0) >= int(run.get("max_rounds") or 0):
                self._append_budget(run, rounds=1, reason=f"用户处置问题后继续讨论：{', '.join(processed_ids)}")
            self._advance_round(run)
            run["max_rounds"] = max(int(run.get("max_rounds") or 0), int(run["round"]))
            board.pop("discussion_scope", None)
            run["stage"] = "CRITIQUE"
            run["status"] = "READY"
            self._clear_stop(run)
            self._record(run, "DISCUSSION_ISSUES_CONTINUED", {
                "round": run["round"],
                "max_rounds": run["max_rounds"],
                "processed": processed_ids,
                "actions": {entry["issue_id"]: entry["action"] for entry in normalized},
                "open_count": len(open_objections),
                "budget": self.budget_view(run),
            })
            return run if payload.get("resume_only") is True else self.run_until_control_point(run_id)

    def _append_budget(self, run: dict, *, rounds: int, reason: str) -> dict:
        budget = self._budget(run)
        rounds = int(rounds)
        if not 1 <= rounds <= int(budget.get("max_batch_rounds") or MAX_CRITIQUE_ROUNDS):
            raise WorkflowError(
                f"每次追加轮数必须在 1—{budget.get('max_batch_rounds') or MAX_CRITIQUE_ROUNDS} 之间。", 400,
            )
        if not str(reason or "").strip():
            raise WorkflowError("追加讨论必须填写理由。", 400)
        previous_max = int(run.get("max_rounds") or 0)
        new_max = previous_max + rounds
        cumulative_limit = int(budget.get("cumulative_round_limit") or MAX_CUMULATIVE_ROUNDS)
        if new_max > cumulative_limit:
            raise WorkflowError(
                f"追加后总轮数上限 {new_max} 超过累计讨论轮数上限 {cumulative_limit}；不能无休止追加。",
                409,
            )
        append_record = {
            "batch_index": int(budget.get("batch_index") or 1) + 1,
            "previous_batch_limit": int(budget.get("batch_round_limit") or 0),
            "previous_batch_used": int(budget.get("batch_rounds_used") or 0),
            "rounds": rounds,
            "new_max_rounds": new_max,
            "cumulative_rounds_used": int(run.get("round") or 0),
            "reason": str(reason).strip(),
            "appended_at": now_iso(),
            "model_calls_used": self._model_call_count(run.get("run_id") or ""),
            "elapsed_seconds": self._elapsed_seconds(run),
        }
        budget["batch_index"] = append_record["batch_index"]
        budget["batch_round_limit"] = rounds
        budget["batch_rounds_used"] = 0
        budget.setdefault("appends", []).append(append_record)
        run["max_rounds"] = new_max
        return append_record

    def append_discussion(self, run_id: str, payload: dict) -> dict:
        """用户显式追加讨论批次；不隐式修改原批次上限和消耗记录。"""
        if not isinstance(payload, dict):
            raise WorkflowError("追加讨论的请求体必须是对象。", 400)
        with self._lock:
            run = self.store.get(run_id)
            board = run["blackboard"]
            if board.get("r1") or run["status"] == "COMPLETED":
                raise InvalidTransition("讨论已完成并发布 R1，不能追加讨论。", 409)
            if run["status"] != "STOPPED":
                raise InvalidTransition("只有已停止的需求讨论才能追加新批次。", 409)
            expected = str(payload.get("expected_event_id") or "")
            last_event_id = run["events"][-1]["event_id"] if run["events"] else ""
            if expected and expected != last_event_id:
                budget = self._budget(run)
                appends = budget.get("appends") or []
                if appends and appends[-1].get("request_event_id") == expected and appends[-1].get("reason") == str(payload.get("reason") or "").strip() and appends[-1].get("rounds") == int(payload.get("rounds") or 1):
                    return run
                raise InvalidTransition("讨论状态已更新，请重新查看后再试。", 409)
            rounds = payload.get("rounds")
            try:
                rounds = int(rounds if rounds is not None else 1)
            except (TypeError, ValueError) as error:
                raise WorkflowError("追加轮数必须是整数。", 400) from error
            reason = str(payload.get("reason") or "").strip()
            if not reason:
                raise WorkflowError("追加讨论必须填写理由。", 400)
            append_record = self._append_budget(run, rounds=rounds, reason=reason)
            append_record["request_event_id"] = expected or last_event_id
            budget = self._budget(run)
            has_open = any(item.get("status") == "open" for item in board.get("objections") or [])
            if has_open or run["stage"] != "PROPOSAL_REVIEW":
                self._advance_round(run)
                run["max_rounds"] = max(int(run.get("max_rounds") or 0), int(run["round"]))
                board.pop("discussion_scope", None)
                run["stage"] = "CRITIQUE"
                run["status"] = "READY"
            else:
                run["status"] = "READY"
            self._clear_stop(run)
            budget["no_progress_rounds"] = 0
            self._record(run, "DISCUSSION_APPENDED", {
                "append": append_record,
                "round": run["round"],
                "max_rounds": run["max_rounds"],
                "reason": reason,
                "budget": self.budget_view(run),
            })
            return run if payload.get("resume_only") is True else self.run_until_control_point(run_id)

    @staticmethod
    def _previous_open_count(run: dict) -> int | None:
        """上一轮 ``CONSENSUS_EVALUATED`` 时的开放异议数；没有则 None。"""
        evaluated = [event for event in run["events"] if event["type"] == "CONSENSUS_EVALUATED"]
        return evaluated[-1]["payload"]["open_count"] if evaluated else None

    def _defer_open_objections(self, run: dict) -> list[str]:
        """把剩余开放异议标为 ``deferred``：带条件放行、随 R1 进入验证计划，不冒充已解决。"""
        board = run["blackboard"]
        decision_id = f"D{len(board['decisions']) + 1:03d}"
        deferred = [
            item for item in board["objections"]
            if item["status"] == "open"
        ]
        for item in deferred:
            guidance = item.get("guidance") or {}
            item["status"] = "deferred"
            item["resolution_ref"] = decision_id
            item["response"] = "有条件收敛：角色均已条件同意，转为待验证项。"
            item["verification_needed"] = guidance.get("check") or guidance.get("proposal") or item["content"]
            item["resolution"] = self._objection_resolution(
                "deferred",
                item["response"],
                decided_by="evaluator:conditional_convergence",
                decision_id=decision_id,
                verification=item["verification_needed"],
                evidence_refs=[item["objection_id"]],
            )
        board["decisions"].append({
            "decision_id": decision_id, "kind": "conditional_convergence",
            "content": f"有条件收敛：{len(deferred)} 项开放异议转为待验证项，不阻断进入 Proposal 审阅。",
            "verification_needed": "；".join(item["verification_needed"] for item in deferred),
            "objection_refs": [item["objection_id"] for item in deferred],
            "decided_by": "evaluator:conditional_convergence", "round": run["round"],
        })
        return [item["objection_id"] for item in deferred]

    @staticmethod
    def _last_scope_unavailable(run: dict) -> dict | None:
        """最近一次 ``DISCUSSION_SCOPE_UNAVAILABLE`` 的 payload，没有则 None。"""
        return next(
            (event["payload"] for event in reversed(run["events"]) if event["type"] == "DISCUSSION_SCOPE_UNAVAILABLE"),
            None,
        )

    @classmethod
    def _stopped_on_scope(cls, run: dict) -> bool:
        """最后一次停下是否因为整合失败。"""
        return run["events"][-1]["type"] == "DISCUSSION_SCOPE_STOPPED"

    @classmethod
    def _scope_transient(cls, run: dict) -> bool:
        """整合失败是否属于暂时性故障（连接/模型报错），重试可能成功。"""
        return cls._stopped_on_scope(run) and bool((cls._last_scope_unavailable(run) or {}).get("transient"))

    @classmethod
    def _scope_rejected(cls, run: dict) -> bool:
        """整合是否被确定性拒绝（结构无效/编号不存在）；同样输入重试不会改变结果。"""
        return cls._stopped_on_scope(run) and not bool((cls._last_scope_unavailable(run) or {}).get("transient"))

    @staticmethod
    def _consecutive_transient_scope_failures(run: dict) -> int:
        """从最近一次停下往回数，连续因暂时性故障停下的次数。"""
        count = 0
        for event in reversed(run["events"]):
            if event["type"] == "DISCUSSION_SCOPE_UNAVAILABLE":
                if event["payload"].get("transient"):
                    count += 1
                    continue
                break
            if event["type"] in ("DISCUSSION_SCOPE_PROPOSED", "DISCUSSION_CONVERGED", "DISCUSSION_REVIEW_STOPPED"):
                break
        return count

    @staticmethod
    def _scope_unavailable_this_round(run: dict) -> bool:
        """最近一轮批判是否因整合失败而退化为各角色各自为政。

        只看本轮 ``STAGE_STARTED{CRITIQUE}`` 之后的事件；此前轮次的失败不影响判断。
        """
        for event in reversed(run["events"]):
            if event["type"] == "STAGE_STARTED" and event["payload"].get("stage") == "CRITIQUE":
                return False
            if event["type"] == "DISCUSSION_SCOPE_UNAVAILABLE":
                return True
        return False

    def _prepare_discussion_scope(self, run: dict) -> None:
        board = run["blackboard"]
        objections = [item for item in board["objections"] if item["status"] == "open"]
        if not objections:
            return
        self._prepare_objection_guidance(run)
        inputs = canonical_hash({
            "objection_ids": [item["objection_id"] for item in objections],
            "user_context": board.get("user_context", []),
        })
        if (board.get("discussion_scope") or {}).get("input_hash") == inputs:
            return
        consolidated = self.agents.consolidate_objections(board, objections)
        board.pop("discussion_scope", None)
        if "unavailable" in consolidated:
            # 整合失败不阻断讨论，但必须可见：否则会静默退化为各角色各自为政，
            # 异议只增不减，最终 BUDGET_STOPPED 而无人知道原因。
            self._record(run, "DISCUSSION_SCOPE_UNAVAILABLE", {
                "reason": consolidated["unavailable"], "open_count": len(objections),
                "transient": bool(consolidated.get("transient")),
            })
            return
        scope = {"scope": consolidated["scope"], "decisions": consolidated["decisions"]}
        board["discussion_scope"] = {**scope, "input_hash": inputs}
        self._record(run, "DISCUSSION_SCOPE_PROPOSED", {
            **scope,
            "rejected": consolidated.get("rejected", 0),
            "covering": sum(len(item["objection_ids"]) for item in scope["decisions"]),
            "open_count": len(objections),
        })

    def _prepare_objection_guidance(self, run: dict) -> None:
        board = run["blackboard"]
        objections = [
            item for item in board["objections"]
            if item["status"] == "open" and not item.get("guidance")
        ]
        if not objections:
            return
        objections.sort(key=lambda item: item["severity"] != "high")
        critic_replies = [
            reply["reply"] for event in reversed(run["events"])
            if event["type"].startswith("ROUNDTABLE_")
            for reply in event["payload"].get("responses", [])
            if reply.get("role") == "质疑者" and reply.get("reply")
        ][:3]
        for start in range(0, len(objections), 8):
            batch = objections[start:start + 8]
            suggestions = self.agents.suggest_objection_responses(board, batch, critic_replies)
            for item in batch:
                item["guidance"] = suggestions[item["objection_id"]]
        self._record(run, "OBJECTION_GUIDANCE_PREPARED", {
            "suggestions": [
                {"objection_id": item["objection_id"], **item["guidance"]} for item in objections
            ],
        })

    def _auto_debate(self, run: dict) -> None:
        """高影响分歧由非提出者角色辩论并显式记录取舍，不等待人工裁决。"""
        board = run["blackboard"]
        high_items = [
            item for item in board["objections"]
            if item["status"] == "open" and item["severity"] == "high"
        ]
        if not high_items:
            self._complete(run, "DISCUSSION_CONVERGED", "PROPOSAL_REVIEW", {"reason": "高影响异议已回应。"})
            return

        decision_id = "DEC-" + uuid4().hex[:8].upper()
        before_debate = len(board["stances"])
        for item in high_items:
            responders = [role for role in ROLES if role != item["raised_by"]][:2]
            for role in responders:
                stance = "Conditional" if item["category"] == "value" else "Agree"
                reason = (
                    f"针对 {item['raised_by']} 提出的高影响{item['category']}异议，"
                    f"{role} 给出 {stance} 立场：保留取舍并进入可执行需求。"
                )
                board["stances"].append({
                    "role": role,
                    "stance": stance,
                    "reason": reason,
                    "objection_ref": item["objection_id"],
                })
            item["status"] = "responded"
            item["response"] = "非提出者角色已自动辩论并回应；取舍写入 decisions。"
            item["resolution_ref"] = decision_id
            guidance = item.get("guidance") or {}
            item["resolution"] = self._objection_resolution(
                "deferred" if item.get("category") == "fact" else "accepted_risk",
                item["response"],
                decided_by="agent:auto",
                decision_id=decision_id,
                verification=str(guidance.get("check") or "由 R1 验收条件与后续任务复核"),
                evidence_refs=[item.get("objection_id") or "", decision_id],
            )

        board["decisions"].append({
            "decision_id": decision_id,
            "kind": "tradeoff",
            "content": "高影响分歧未由人工裁决；agent 角色已辩论并显式记录取舍。",
            "decided_by": "agent:auto",
            "round": run["round"],
            "objection_ids": [item["objection_id"] for item in high_items],
        })
        self._record(run, "AUTO_DEBATE", {
            "decision_id": decision_id,
            "objection_ids": [item["objection_id"] for item in high_items],
            "stances": board["stances"][before_debate:],
        })
        self._complete(
            run,
            "DISCUSSION_CONVERGED",
            "PROPOSAL_REVIEW",
            {"reason": "高影响分歧已由角色自动辩论并记录取舍。"},
        )

    def _uses_model(self) -> bool:
        return any(client.enabled() for client in (
            getattr(self.agents, "llm_client", None), getattr(self.requirements, "llm_client", None)
        ) if client is not None)

    def _prepare_review(self, run: dict, *, refresh: bool = False, offline_snapshot: bool = False) -> None:
        board = run["blackboard"]
        if (board.get("requirements_draft") or {}).get("generation_source") == "user-edit":
            return
        extra_context = list(board.get("user_context") or [])
        if offline_snapshot:
            from .requirement_templates import local_proposal
            board["proposal_draft"] = json.dumps(
                local_proposal(board["idea"], board.get("constraints", ""), extra_context), ensure_ascii=False
            )
            board.setdefault("generation_sources", {})["proposal_draft"] = "local-offline-fallback"
            draft = self.requirements._prepare_locally(board)
        else:
            if refresh or not board.get("proposal_draft"):
                board["proposal_draft"] = self.agents.draft_proposal(board, extra_context)
                self._record(run, "PROPOSAL_DRAFTED", {
                    "length": len(board["proposal_draft"]), "proposal": board["proposal_draft"],
                })
            draft = self.requirements.prepare_draft(board)
        if draft.get("generation_source") == "local-heuristic" and not draft.get("needs_detail"):
            # The proposed operations answer the generic scope prompt. Never
            # discard real questions, user objections or deferred checks.
            prompt = default_scope_question(board["idea"])
            for owner in (board, draft, draft["scope"]):
                owner["open_questions"] = [q for q in owner.get("open_questions", []) if q != prompt]
        board["requirements_draft"] = draft

    def _review_proposal(self, run: dict) -> None:
        board = run["blackboard"]
        extra_context = list(board.get("user_context") or [])
        if not board.get("proposal_draft"):
            board["proposal_draft"] = self.agents.draft_proposal(board, extra_context)
            self._record(run, "PROPOSAL_DRAFTED", {
                "length": len(board["proposal_draft"]), "proposal": board["proposal_draft"],
            })
        board["signoffs"] = self.agents.review_proposal(board, extra_context)
        if {item.get("role") for item in board["signoffs"]} != set(ROLES):
            raise AgentExecutionError("Proposal 审阅未覆盖四个角色。")
        verdict = self.evaluator.evaluate_proposal(board)
        run["latest_consensus"] = verdict
        self._record_scorecard(run, "PROPOSAL_REVIEW", verdict)
        self._record(run, "PROPOSAL_REVIEW_EVALUATED", {**verdict, "signoffs": board["signoffs"]})
        budget = self._budget(run)
        if verdict["needs_human"]:
            run["revision_attempts"] = int(run.get("revision_attempts", 0)) + 1
            budget["proposal_revisions_used"] = int(budget.get("proposal_revisions_used") or 0) + 1
            revision_limit = int(budget.get("proposal_revision_limit") or MAX_PROPOSAL_REVISIONS)
            if run["revision_attempts"] > revision_limit:
                reason = f"Proposal 自动修订次数达到上限（{revision_limit} 次）。"
                self._set_stop(run, "PROPOSAL_REVISION_LIMIT", reason)
                issue_ids = self._sync_discussion_issues(run)
                self._record(run, "REVIEW_STOPPED", {
                    "reason": reason,
                    "stop_reason": "PROPOSAL_REVISION_LIMIT",
                    "revision_attempts": run["revision_attempts"],
                    "issues": issue_ids,
                })
                return
            if int(run.get("round") or 0) >= int(run.get("max_rounds") or 0):
                reason = "Proposal 仍需修订，但已没有剩余讨论轮数预算。"
                self._set_stop(run, "ROUND_BUDGET_EXHAUSTED", reason)
                issue_ids = self._sync_discussion_issues(run)
                self._record(run, "REVIEW_STOPPED", {
                    "reason": reason,
                    "stop_reason": "ROUND_BUDGET_EXHAUSTED",
                    "revision_attempts": run["revision_attempts"],
                    "issues": issue_ids,
                })
                return
            board["proposal_draft"] = self.agents.draft_proposal(board, extra_context)
            self._record(run, "PROPOSAL_AUTO_REVISION", {
                "attempt": run["revision_attempts"],
                "reason": verdict["reason"],
                "proposal": board["proposal_draft"],
                "budget": self.budget_view(run),
            })
            self._advance_round(run)
            run["stage"] = "CRITIQUE"
            run["status"] = "READY"
            self._clear_stop(run)
        elif not verdict["can_proceed"] and run["round"] < run["max_rounds"]:
            self._advance_round(run)
            run["stage"] = "CRITIQUE"
            run["status"] = "READY"
            self._clear_stop(run)
            self._record(run, "PROPOSAL_REVISION_LOOP", {"next_round": run["round"]})
        elif not verdict["can_proceed"]:
            reason = "Proposal 未通过且修订预算已用尽。"
            self._set_stop(run, "ROUND_BUDGET_EXHAUSTED", reason)
            issue_ids = self._sync_discussion_issues(run)
            self._record(run, "REVIEW_STOPPED", {
                "reason": reason,
                "stop_reason": "ROUND_BUDGET_EXHAUSTED",
                "issues": issue_ids,
            })
        else:
            self._clear_stop(run)
            self._consensus_confirm(run)

    def resolve_human_decision(self, run_id: str, decision: str) -> dict:
        """兼容入口：外部文本只追加为一条阶段边界消息，不改变状态。"""
        message = self.add_message(run_id, decision)
        self._record_observation("legacy_human_decision_as_message", {"message_id": message["message_id"]})
        return self.store.get(run_id)

    @staticmethod
    def _signoffs_valid(signoffs: list) -> bool:
        if not isinstance(signoffs, list):
            return False
        items = [item for item in signoffs if isinstance(item, dict)]
        if len(items) != len(signoffs) or {item.get("role") for item in items} != set(ROLES):
            return False
        return all(
            item.get("stance") in ("Agree", "Conditional")
            and bool(str(item.get("reason") or "").strip())
            for item in items
        )

    def _reopen_proposal(self, run: dict, reason: str) -> None:
        board = run["blackboard"]
        previous = {"proposal": board.get("proposal_draft"), "signoffs": board.get("signoffs", [])}
        board["proposal_draft"] = ""
        board["signoffs"] = []
        if (board.get("requirements_draft") or {}).get("generation_source") != "user-edit":
            board["requirements_draft"] = None
        if run["stage"] == "HUMAN_CONFIRMATION":
            run["stage"] = "PROPOSAL_REVIEW"
        run["status"] = "READY"
        self._record(run, "PROPOSAL_RECONSIDERED", {**previous, "reason": reason})

    def _consensus_confirm(self, run: dict, roles: list[str] | None = None) -> None:
        selected = list(roles) if roles else list(ROLES)
        if set(selected) != set(ROLES):
            raise WorkflowError("R1 共识确认必须覆盖全部四个 agent 角色。")
        board = run["blackboard"]
        extra_context = list(board.get("user_context") or [])
        signoffs = board.get("signoffs") or []
        if not self._signoffs_valid(signoffs):
            board["signoffs"] = self.agents.review_proposal(board, extra_context)
            self._record(run, "R1_CONSENSUS_REVIEW", {"roles": list(ROLES), "signoffs": board["signoffs"]})
        if not self._signoffs_valid(board["signoffs"]):
            raise AgentExecutionError("四个角色未能形成可发布共识；未决分歧不得伪装为通过。")
        # 只在最后检查队列和发布时与消息入队互斥。模型调用期间仍能提交说明。
        with self._history_lock:
            if self.conversation is not None and self.conversation.pending_count(run["run_id"]):
                self._reopen_proposal(run, "评审期间收到新消息，下一次推进将读取消息并重新评审。")
                return
            draft_document = board.get("requirements_draft") or {}
            accepted_risks = merge_accepted_risks(
                accepted_risks_from_objections(board.get("objections") or []),
                accepted_risks_from_signoffs(board["signoffs"]),
            )
            quality = evaluate_spec_quality(
                requirements=list(draft_document.get("requirements") or []),
                scope=draft_document.get("scope") or {},
                open_questions=board.get("open_questions") or [],
                objections=board.get("objections") or [],
                signoffs=board["signoffs"],
                accepted_risks=accepted_risks,
            )
            board["spec_quality"] = quality
            if not quality["passed"]:
                self._record(run, "SPEC_QUALITY_FAILED", quality)
                raise WorkflowError(
                    "规格质量门未通过：" + ", ".join(quality["failed_checks"]),
                    422,
                )
            draft = {
                **draft_document,
                "signoffs": board["signoffs"],
                "accepted_risks": accepted_risks,
                "spec_quality": quality,
            }
            self._sync_discussion_issues(run)
            preliminary = evaluate_completion({**run, "blackboard": {**board, "requirements_draft": draft}})
            if not preliminary["ready"]:
                self._record(run, "COMPLETION_CHECK_FAILED", preliminary)
                raise WorkflowError(
                    "需求完成检查未通过：" + "；".join(item.get("message", "") for item in preliminary["blockers"]),
                    422,
                )
            board["r1"] = self.requirements.publish(draft, selected)
            if board.get("prd_revision"):
                board["prd_revision"] = int(board["prd_revision"]) + 1
            run["stage"] = "COMPLETED"
            run["status"] = "COMPLETED"
            completion = evaluate_completion(run)
            board["completion_check"] = completion
            self._record(run, "R1_PUBLISHED", {
                "version": "R1",
                "confirmed_by": selected,
                "spec_quality_passed": quality["passed"],
                "accepted_risks": len(board["r1"].get("accepted_risks") or []),
                "completion_ready": completion["ready"],
                "binding": completion["binding"],
            })

    @staticmethod
    def _text_list(value, field_name: str) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, (str, list)) or (isinstance(value, list) and any(not isinstance(item, str) for item in value)):
            raise WorkflowError(f"{field_name} 必须是文本或文本列表。")
        return specification_texts(value)

    def development_snapshot(self, discussion_run_id):
        """将完成检查、设计规格和讨论归档绑定到同一次读取。"""
        from .prd_brief import capture, freeze
        with self._lock:
            run = self.get(discussion_run_id)
            completion = self.completion_check(discussion_run_id)
            if not completion["ready"]:
                raise WorkflowError(
                    "需求讨论尚未满足进入开发的条件：" + "；".join(item.get("message", "") for item in completion["blockers"]),
                    409,
                )
            r1 = run["blackboard"].get("r1") or {}
            if r1.get("status") != "CONFIRMED":
                raise WorkflowError("需求尚未确认发布 R1，不能创建开发任务。", 409)
            binding = completion.get("binding") or {}
            if binding.get("r1_sha256") and binding.get("r1_sha256") != r1.get("sha256"):
                raise WorkflowError("需求确认版本已过期，请重新确认后再创建开发任务。", 409)
            run, spec = self.design_snapshot(discussion_run_id)
            assert spec is not None
            archive = capture(run, self.list_messages(discussion_run_id))
            source = spec["phase1_source"]
            if archive["r1_sha256"] != source["r1_sha256"]:
                raise WorkflowError("需求版本变化，请重新确认。", 409)
            return spec, {**source, "prd_revision": archive["revision"],
                          "archive_sha256": freeze(self.store, archive)}

    def discussion_archive(self, run_id, revision):
        from .prd_brief import read_archive
        if type(revision) is not int or revision < 0:
            raise WorkflowError("请指定有效的需求文档版本。", 400)
        with self._lock:
            run = self.store.get(run_id)
            return read_archive(self.store, run, revision, lambda: self.list_messages(run_id))

    def update_prd(self, run_id: str, payload: dict) -> dict:
        """用户编辑生成新 PRD 版本；expected_revision 防止静默覆盖他人的修改。"""
        with self._lock:
            run = self.get(run_id)
            board = run["blackboard"]
            current_revision = current_prd_revision(run)
            try:
                expected_revision = int(payload.get("expected_revision"))
            except (TypeError, ValueError) as error:
                raise WorkflowError("保存 PRD 必须携带 expected_revision。") from error
            if expected_revision != current_revision:
                raise WorkflowError(
                    f"PRD 已更新为 r{current_revision}，请刷新后重新合并修改。",
                    409,
                )

            overview = payload.get("overview") or {}
            if not isinstance(overview, dict):
                raise WorkflowError("PRD overview 必须是对象。")
            title = str(payload.get("title") or "").strip()
            if len(title) < 3:
                raise WorkflowError("项目名称或想法至少需要 3 个字符。")
            requirements = payload.get("requirements")
            if not isinstance(requirements, list) or not requirements:
                raise WorkflowError("PRD 至少需要一条需求。")

            previous_r1 = board.get("r1") or {}
            previous_draft = board.get("requirements_draft") or {}
            existing_requirements = {
                entry["req_id"]: entry for entry in (previous_r1 or previous_draft).get("requirements", [])
            }
            normalized = []
            seen_ids = set()
            for index, item in enumerate(requirements, 1):
                if not isinstance(item, dict):
                    raise WorkflowError(f"第 {index} 条需求格式不正确。")
                req_id = str(item.get("req_id") or "").strip()
                description = str(item.get("description") or "").strip()
                acceptance = self._text_list(item.get("acceptance"), "验收条件")
                if not req_id or req_id in seen_ids:
                    raise WorkflowError("需求编号不能为空或重复。")
                if not description:
                    raise WorkflowError(f"{req_id} 缺少需求描述。")
                if not acceptance:
                    raise WorkflowError(f"{req_id} 至少需要一条验收条件。")
                seen_ids.add(req_id)
                details = RequirementGateway.normalize_requirement_details({**existing_requirements.get(req_id, {}), **item})
                normalized.append({
                    "req_id": req_id,
                    "description": description,
                    "priority": str(item.get("priority") or "P1").strip(),
                    "acceptance": acceptance,
                    "constraints": self._text_list(item.get("constraints"), "需求约束"),
                    "verification": str(item.get("verification") or details.get("verification") or "acceptance").strip(),
                    "status": str(item.get("status") or ("CONFIRMED" if board.get("r1") else "IN_REVIEW")),
                    **details,
                })

            if previous_r1 and self.baseline_history is not None:
                from .phase_bridge import r1_to_design_spec

                r1_to_design_spec(run, self.baseline_history)

            # 首次编辑旧运行时，先补上编辑前快照，再追加新版本。
            history = board.setdefault("prd_versions", [])
            before = prd_snapshot(run)
            if not any(
                int(item.get("revision") or 0) == current_revision
                and item.get("r1_id") == before.get("r1_id")
                for item in history
            ):
                history.append(before)

            from .prd_brief import capture, freeze
            prior_archive = capture(run, self.list_messages(run_id))
            edited_at = now_iso()
            decision_id = f"D{len(board.get('decisions') or []) + 1:03d}"
            note = str(payload.get("note") or "用户在 PRD 编辑器中保存").strip()[:500]
            board.setdefault("decisions", []).append({
                "decision_id": decision_id,
                "content": note or "保存 PRD 修订",
                "decided_by": "user:prd-editor",
                "writeback": "blackboard.r1" if board.get("r1") else "blackboard.requirements_draft",
                "applied_to": f"PRD-r{current_revision + 1}",
                "time": edited_at,
            })
            run["idea"] = title
            run["constraints"] = str(overview.get("constraints") or "").strip()
            board["idea"] = title
            board["constraints"] = run["constraints"]
            board["problem"] = str(overview.get("problem") or "").strip()
            board["assumptions"] = self._text_list(overview.get("assumptions"), "关键假设")
            proposal = payload.get("proposal")
            board["proposal_draft"] = (
                json.dumps(proposal, ensure_ascii=False) if isinstance(proposal, dict) else str(proposal or "").strip()
            )
            if "open_questions" in payload:
                board["open_questions"] = self._text_list(payload.get("open_questions"), "开放问题")

            scope = dict((previous_r1 or previous_draft).get("scope") or {})
            if "open_questions" in payload:
                scope["open_questions"] = list(board["open_questions"])
            if not scope.get("goals"):
                scope["goals"] = [f"交付 {title} 的首版可验收能力"]
            if not scope.get("target_users"):
                scope["target_users"] = list(dict.fromkeys(
                    item["actor"] for item in normalized if isinstance(item.get("actor"), str) and item["actor"].strip()
                )) or ["目标用户"]
            if not scope.get("out_of_scope"):
                scope["out_of_scope"] = ["未在 goals、requirements 与 constraints 中明确列出的扩展功能"]
            for item in normalized:
                if not str(item.get("actor") or "").strip():
                    item["actor"] = scope["target_users"][0]
                if str(item.get("verification") or "") not in ("acceptance", "test", "contract", "manual"):
                    item["verification"] = "acceptance"
            decision_refs = list(previous_r1.get("decision_refs") or previous_draft.get("decision_refs") or [])
            decision_refs.append(decision_id)
            board["prd_revision"] = current_revision + 1
            if previous_r1:
                confirmed = [{**item, "status": "CONFIRMED"} for item in normalized]
                accepted_risks = merge_accepted_risks(
                    list(previous_r1.get("accepted_risks") or []),
                    accepted_risks_from_objections(board.get("objections") or []),
                    accepted_risks_from_signoffs(board.get("signoffs") or []),
                )
                quality = evaluate_spec_quality(
                    requirements=confirmed,
                    scope=scope,
                    open_questions=board.get("open_questions") or [],
                    objections=board.get("objections") or [],
                    signoffs=board.get("signoffs") or [],
                    accepted_risks=accepted_risks,
                )
                if not quality["passed"]:
                    self._record(run, "SPEC_QUALITY_FAILED", quality)
                    raise WorkflowError(
                        "规格质量门未通过：" + ", ".join(quality["failed_checks"]),
                        422,
                    )
                r1_content = {
                    "version": "R1",
                    "requirements": confirmed,
                    "generation_source": "user-edit",
                    "decision_refs": decision_refs,
                    "accepted_risks": accepted_risks,
                    "spec_quality": quality,
                }
                if scope:
                    r1_content["scope"] = scope
                r1_sha256 = r1_content_hash(r1_content)
                board["r1"] = {
                    **r1_content,
                    "r1_id": f"R1-{r1_sha256[:12]}",
                    "revision": int(previous_r1.get("revision") or 1) + 1,
                    "parent_r1_id": previous_r1.get("r1_id"),
                    "sha256": r1_sha256,
                    "status": "CONFIRMED",
                    "agent_generation_source": previous_r1.get("agent_generation_source") or previous_r1.get("generation_source"),
                    "confirmed_by": ["user"],
                    "agent_confirmed_by": list(previous_r1.get("agent_confirmed_by") or previous_r1.get("confirmed_by") or []),
                    "edited_at": edited_at,
                    "edit_note": note,
                }
                board["requirements_draft"] = {
                    "version": "R-draft", "status": "CONFIRMED", "generation_source": "user-edit",
                    "requirements": confirmed, "decision_refs": decision_refs, "scope": scope,
                }
            else:
                board["requirements_draft"] = {
                    "version": "R-draft", "status": "IN_REVIEW", "generation_source": "user-edit",
                    "revision": current_revision + 1, "requirements": normalized,
                    "decision_refs": decision_refs, "scope": scope,
                }

            if board.get("discussion_issues"):
                self._sync_discussion_issues(run)
            completion = evaluate_completion(run)
            if previous_r1 and not completion["ready"]:
                self._record(run, "COMPLETION_CHECK_FAILED", completion)
                raise WorkflowError(
                    "需求完成检查未通过：" + "；".join(item.get("message", "") for item in completion["blockers"]),
                    422,
                )
            board["completion_check"] = completion

            # 内容变化后，旧设计细化与语义签核不能继续冒充当前版本证据。
            board.pop("design_refinement", None)
            board.pop("semantic_review", None)
            board.pop("semantic_risk_acceptance", None)
            prior = next(v for v in history if v.get("revision") == current_revision and v.get("r1_id") == before["r1_id"])
            prior["archive_sha256"] = freeze(self.store, prior_archive)
            history.append(prd_snapshot(run, note=note, edited_at=edited_at))
            self._record(run, "PRD_USER_EDITED", {
                "from_revision": current_revision,
                "to_revision": current_revision + 1,
                "decision_id": decision_id,
                "r1_id": (board.get("r1") or {}).get("r1_id"),
                "invalidated": ["design_refinement", "semantic_review", "semantic_risk_acceptance"],
            })
            return run

    def confirm_requirements(self, run_id: str, roles: list[str] | None = None) -> dict:
        with self._lock:
            run = self.store.get(run_id)
            board = run["blackboard"]
            if run["status"] == "COMPLETED" and board.get("r1"):
                return run
            if run["stage"] != "HUMAN_CONFIRMATION" or run["status"] not in ("READY", "WAITING_HUMAN"):
                raise InvalidTransition("需求确认门槛不可跳过：当前尚未进入 agent 共识确认阶段。")
            self._consensus_confirm(run, roles)
            return run

    def pause(self, run_id: str) -> dict:
        with self._lock:
            run = self.store.get(run_id)
            if run["status"] != "READY":
                raise InvalidTransition("只有处于阶段间 READY 状态的运行可以暂停；进行中的角色调用不会被假装取消。")
            run["pause_requested"] = True
            run["status"] = "PAUSED"
            self._record(run, "RUN_PAUSED", {"checkpoint": run["stage"]})
            return run

    def resume(self, run_id: str) -> dict:
        with self._lock:
            run = self.store.get(run_id)
            if run["status"] != "PAUSED":
                raise InvalidTransition("当前运行未暂停。")
            run["pause_requested"] = False
            run["status"] = "READY"
            self._record(run, "RUN_RESUMED", {"checkpoint": run["stage"]})
            return run

    def _has_new_discussion_context(self, run: dict) -> bool:
        known = {*run["blackboard"].get("user_context", []), ""}
        pending = self.conversation.pending(run["run_id"]) if self.conversation is not None else []
        return any(item.get("kind") == "user" and str(item.get("content") or "").strip() not in known for item in pending)

    def recover(self, run_id: str, expected_event_id: str, *, resume_only: bool = False) -> dict:
        with self._lock:
            run = self.store.get(run_id)
            if expected_event_id != run["events"][-1]["event_id"]:
                raise InvalidTransition("讨论状态已更新，请重新查看后再试。", 409)
            if run["scenario"] != "normal" or run["blackboard"].get("r1"):
                raise InvalidTransition("当前讨论不能恢复。", 409)
            if run["status"] == "BLOCKED":
                run["status"] = "READY"
                failure = run["failure"]
                run["failure"] = None
                self._record(run, "DISCUSSION_STAGE_RETRIED", {"previous_failure": failure})
                return run if resume_only else self.run_until_control_point(run_id)
            if self._can_reconsider_proposal(run):
                if not self._has_new_discussion_context(run):
                    raise InvalidTransition("请针对未同意的评审意见补充新的范围或证据，再修订方案。", 409)
                run["revision_attempts"] = 0
                self._reopen_proposal(run, "已收到针对评审意见的补充，重新修订方案。")
                return run if resume_only else self.run_until_control_point(run_id)
            if not self._can_review_open_objections(run):
                raise InvalidTransition("当前阶段没有可用的复议轮次。", 409)
            # 暂时性故障（连接/模型报错）重试即可，不算重复复议；但连续失败有上限，
            # 避免 LLM 持续不可用时用户陷入无限重试。
            transient_retries = self._consecutive_transient_scope_failures(run)
            if not (self._scope_transient(run) and transient_retries <= MAX_TRANSIENT_SCOPE_RETRIES):
                needs_new_context = (
                    any(
                        event["type"] == "DISCUSSION_RECONSIDERED" and event["payload"].get("scope_review")
                        for event in run["events"]
                    )
                    or self._scope_rejected(run)
                    or self._scope_transient(run)
                )
                if needs_new_context and not self._has_new_discussion_context(run):
                    if self._scope_transient(run):
                        raise InvalidTransition(
                            "整合模型连续多次不可用。请检查模型配置后再试，或补充首版范围或已有证据继续。", 409,
                        )
                    raise InvalidTransition("请先补充新的首版范围或已有证据，再复审同一组异议。", 409)
            run["blackboard"].pop("discussion_scope", None)
            if int(run.get("round") or 0) >= int(run.get("max_rounds") or 0):
                self._append_budget(run, rounds=1, reason="恢复复议（兼容入口，追加 1 轮）")
            self._advance_round(run)
            run["max_rounds"] = max(int(run.get("max_rounds") or 0), int(run["round"]))
            run["status"] = "READY"
            run["stage"] = "CRITIQUE"
            self._clear_stop(run)
            self._record(run, "DISCUSSION_RECONSIDERED", {
                "round": run["round"], "max_rounds": run["max_rounds"], "scope_review": True,
                "budget": self.budget_view(run),
            })
            return run if resume_only else self.run_until_control_point(run_id)

    def replay(self, run_id: str) -> dict:
        run = self.store.get(run_id)
        expected = list(range(1, len(run["events"]) + 1))
        sequences = [event["sequence"] for event in run["events"]]
        state = {"stage": None, "status": None, "round": 0}
        timeline = []
        for event in run["events"]:
            state.update(event["after"])
            timeline.append({"sequence": event["sequence"], "event_id": event["event_id"], "type": event["type"], **event["after"]})
        passed = sequences == expected and state == {"stage": run["stage"], "status": run["status"], "round": run["round"]}
        return {"passed": passed, "event_count": len(timeline), "replayed_state": state, "checkpoint_state": {"stage": run["stage"], "status": run["status"], "round": run["round"]}, "timeline": timeline}
