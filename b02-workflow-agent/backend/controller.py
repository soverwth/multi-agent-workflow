from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from uuid import uuid4

from .adapters import ROLES, ConsensusEvaluator, LocalAgentGateway, RequirementGateway, r1_content_hash, specification_texts
from .contract_consistency import find_issues, repair
from .errors import AgentExecutionError, InvalidTransition, WorkflowError
from .history import OBSERVATION_TABLES, delete_history_record
from .prd import current_prd_revision, prd_snapshot
from .store import BlackboardStore
from workflow_runtime.canonical import canonical_hash

ROUNDTABLE_ACTIONS = ("call_on", "follow_up", "demand_evidence", "debate")
MAX_CRITIQUE_ROUNDS = 5
# 整合模型连续暂时性故障时允许的直接重试次数；超过后要求补充信息或检查模型配置。
MAX_TRANSIENT_SCOPE_RETRIES = 2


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

    def create_run(
        self,
        idea: str,
        constraints: str = "",
        scenario: str = "normal",
        max_rounds: int = 2,
        mode: str = "full",
    ) -> dict:
        idea = idea.strip()
        if len(idea) < 3:
            raise WorkflowError("请输入至少 3 个字符的项目想法。")
        if scenario not in ("normal", "value_conflict", "budget_exhaustion", "agent_failure"):
            raise WorkflowError("未知演示场景。")
        max_rounds = int(max_rounds)
        if not 1 <= max_rounds <= MAX_CRITIQUE_ROUNDS:
            raise WorkflowError("最大批判轮数必须在 1—5 之间。")
        if mode not in ("full", "simplified", "minimal"):
            raise WorkflowError("mode 必须是 full、simplified 或 minimal。")
        run = {
            "run_id": "RUN-" + uuid4().hex[:10].upper(), "idea": idea, "constraints": constraints.strip(),
            "scenario": scenario, "mode": mode, "max_rounds": max_rounds, "round": 0,
            "revision_attempts": 0,
            "stage": "INTAKE", "status": "READY", "pause_requested": False,
            "created_at": now_iso(), "updated_at": now_iso(), "events": [],
            "blackboard": {
                "idea": idea, "constraints": constraints.strip(), "problem": "", "assumptions": [],
                "claims": [], "clusters": [], "objections": [], "stances": [], "decisions": [],
                "open_questions": [], "proposal_draft": "", "signoffs": [],
                "user_context": [], "requirements_draft": None, "r1": None,
                "visual_history": [], "scorecard": [], "clarification_history": [],
            },
            "latest_consensus": None, "failure": None,
        }
        # 模型调用工件需要能追溯到讨论运行；该元数据不参与业务决策。
        run["blackboard"]["run_id"] = run["run_id"]
        self._record(run, "RUN_CREATED", {"scenario": scenario, "max_rounds": max_rounds})
        return run

    def get(self, run_id: str) -> dict:
        return self.store.get(run_id)

    def design_snapshot(self, run_id: str, *, require_spec: bool = True) -> tuple[dict, dict | None]:
        from .phase_bridge import r1_to_design_spec

        with self._history_lock:
            run = self.store.get(run_id)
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
            run = self.store.get(run_id)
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
                self._execute_current_stage(run)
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

    def _execute_current_stage(self, run: dict) -> None:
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
            run["round"] = 1
            self._record(run, "ROUND_STARTED", {"round": 1})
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
                    raise AgentExecutionError(f"设计契约细化未通过结构校验：{failed}")
                updated = r1_to_design_spec(run, self.baseline_history)
            except Exception:
                if previous is None:
                    board.pop("design_refinement", None)
                else:
                    board["design_refinement"] = previous
                raise
            board.pop("semantic_review", None)
            self._record(run, "DESIGN_REFINED", {
                "baseline_id": updated["baseline"]["baseline_id"],
                "revision": updated["baseline"]["revision"],
                "parent_baseline_id": updated["baseline"]["parent_baseline_id"],
                "sha256": updated["baseline"]["sha256"],
                "generation_source": refinement["generation_source"],
            })
            return updated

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
            self._record(run, "DESIGN_SEMANTIC_REVIEWED", {
                "semantic_status": updated["design_review"]["semantic_status"],
                "review_source": review.get("review_source"),
            })
            return updated

    def list_messages(self, run_id: str) -> list[dict]:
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

        seen = {objection_key(item) for item in board["objections"] if item["status"] in ("open", "responded")}
        closed_evidence = {
            (objection_key(item), "".join(str(item.get("evidence") or "").split()))
            for item in board["objections"] if item["status"] in ("resolved", "deferred")
        }
        for objection in result.get("objections", []):
            if not all(objection.get(field) for field in ("raised_by", "target_id", "category", "content", "severity", "evidence", "status")):
                raise AgentExecutionError("批判结果缺少异议对象、理由、证据或状态。")
            if objection["target_id"] not in claims:
                raise AgentExecutionError("异议指向了不存在的观点。")
            if objection["severity"] not in ("low", "medium", "high") or objection["category"] not in ("fact", "value", "tradeoff"):
                raise AgentExecutionError("异议分类或严重级别不合法。")
            key = objection_key(objection)
            if key in seen or (key, "".join(str(objection["evidence"]).split())) in closed_evidence:
                continue
            seen.add(key)
            board["objections"].append({
                **objection, "objection_id": f"O{len(board['objections']) + 1:03d}",
                "round": run["round"], "response": None, "resolution_ref": None,
            })
        board["stances"] = result.get("stances", [])
        if {item.get("role") for item in board["stances"]} != set(ROLES):
            raise AgentExecutionError("本轮立场记录未覆盖四个角色。")
        return self._apply_objection_resolutions(run, result)

    @staticmethod
    def _apply_objection_resolutions(run: dict, result: dict) -> list[str]:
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
                    addressed.append(ref)
            if addressed:
                board["proposal_draft"] = ""
        else:
            for ref, item in open_items.items():
                if ref in accepted:
                    item["status"] = "resolved"
                    item["response"] = reasons.get(ref) or "本地规则已完成本轮演示复核。"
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
        if verdict["needs_human"] and run["scenario"] == "value_conflict" and all(
            item.get("generation_source") == "local-offline-fallback" and item["category"] == "value"
            for item in board["objections"] if item["status"] == "open"
        ):
            self._auto_debate(run)
        elif verdict["open_count"] and board.get("discussion_scope") and not critique.get("addressed_objections"):
            run["status"] = "STOPPED"
            self._record(run, "DISCUSSION_REVIEW_STOPPED", {
                "reason": "统一方案仍有异议。补充首版范围或已有证据后可继续复审。",
                "open_count": verdict["open_count"],
            })
        elif verdict["conditional_convergence"]:
            # 四位角色均已条件同意、无高影响阻断、开放数持续下降：再跑一轮不会改变结论。
            # 剩余异议如实转成「待验证」而非「已解决」，随 R1 带入验证计划。
            deferred = self._defer_open_objections(run)
            self._complete(run, "DISCUSSION_CONVERGED", "PROPOSAL_REVIEW", {
                "reason": verdict["conditional_reason"], "conditional": True, "deferred": deferred,
            })
        elif verdict["open_count"] and not critique.get("addressed_objections") and self._scope_unavailable_this_round(run):
            # 本轮没能形成统一方案，各角色只能各自为政地重复提异议；再跑一轮不会改变结果。
            # 立即停下，要求用户补充首版范围或证据，而不是空转到达 BUDGET_STOPPED。
            run["status"] = "STOPPED"
            self._record(run, "DISCUSSION_SCOPE_STOPPED", {
                "reason": "未能整合出统一的首版方案，继续批判无法收敛。补充首版范围或已有证据后可继续。",
                "open_count": verdict["open_count"],
            })
        elif verdict["open_count"] > 0 and run["round"] < run["max_rounds"]:
            run["round"] += 1
            run["stage"] = "CRITIQUE"
            run["status"] = "READY"
            self._record(run, "CRITIQUE_LOOP", {"from": "EVALUATE", "to": "CRITIQUE", "next_round": run["round"]})
        elif verdict["open_count"] > 0:
            run["status"] = "STOPPED"
            self._record(run, "BUDGET_STOPPED", {"reason": "达到最大轮数仍有开放异议；停止不等于达成共识。", "open_count": verdict["open_count"]})
        else:
            self._complete(run, "DISCUSSION_CONVERGED", "PROPOSAL_REVIEW", {"reason": verdict["reason"]})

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

        board["decisions"].append({
            "decision_id": decision_id,
            "kind": "tradeoff",
            "content": "高影响分歧未由人工裁决；agent 角色已辩论并显式记录取舍。",
            "decided_by": "agent:auto",
            "round": run["round"],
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

    def _review_proposal(self, run: dict) -> None:
        board = run["blackboard"]
        extra_context = list(board.get("user_context") or [])
        if not board["proposal_draft"]:
            board["proposal_draft"] = self.agents.draft_proposal(board, extra_context)
            self._record(run, "PROPOSAL_DRAFTED", {
                "length": len(board["proposal_draft"]), "proposal": board["proposal_draft"],
            })
        draft = board.get("requirements_draft") or {}
        if draft.get("generation_source") != "user-edit":
            board["requirements_draft"] = self.requirements.prepare_draft(board)
        board["signoffs"] = self.agents.review_proposal(board, extra_context)
        if {item.get("role") for item in board["signoffs"]} != set(ROLES):
            raise AgentExecutionError("Proposal 审阅未覆盖四个角色。")
        verdict = self.evaluator.evaluate_proposal(board)
        run["latest_consensus"] = verdict
        self._record_scorecard(run, "PROPOSAL_REVIEW", verdict)
        self._record(run, "PROPOSAL_REVIEW_EVALUATED", {**verdict, "signoffs": board["signoffs"]})
        if verdict["needs_human"]:
            run["revision_attempts"] = int(run.get("revision_attempts", 0)) + 1
            if run["revision_attempts"] > 3:
                run["status"] = "STOPPED"
                self._record(run, "REVIEW_STOPPED", {
                    "reason": "方案多次修订后仍未获得四位评审的一致意见。",
                    "revision_attempts": run["revision_attempts"],
                })
                return
            board["proposal_draft"] = self.agents.draft_proposal(board, extra_context)
            self._record(run, "PROPOSAL_AUTO_REVISION", {
                "attempt": run["revision_attempts"],
                "reason": verdict["reason"],
                "proposal": board["proposal_draft"],
            })
            run["round"] += 1
            run["stage"] = "CRITIQUE"
            run["status"] = "READY"
        elif not verdict["can_proceed"] and run["round"] < run["max_rounds"]:
            run["round"] += 1
            run["stage"] = "CRITIQUE"
            run["status"] = "READY"
            self._record(run, "PROPOSAL_REVISION_LOOP", {"next_round": run["round"]})
        elif not verdict["can_proceed"]:
            run["status"] = "STOPPED"
            self._record(run, "REVIEW_STOPPED", {"reason": "Proposal 未通过且修订预算已用尽。"})
        else:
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
            draft = {**board["requirements_draft"], "signoffs": board["signoffs"]}
            board["r1"] = self.requirements.publish(draft, selected)
            if board.get("prd_revision"):
                board["prd_revision"] = int(board["prd_revision"]) + 1
            run["stage"] = "COMPLETED"
            run["status"] = "COMPLETED"
            self._record(run, "R1_PUBLISHED", {"version": "R1", "confirmed_by": selected})

    @staticmethod
    def _text_list(value, field_name: str) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, (str, list)) or (isinstance(value, list) and any(not isinstance(item, str) for item in value)):
            raise WorkflowError(f"{field_name} 必须是文本或文本列表。")
        return specification_texts(value)

    def update_prd(self, run_id: str, payload: dict) -> dict:
        """用户编辑生成新 PRD 版本；expected_revision 防止静默覆盖他人的修改。"""
        with self._lock:
            run = self.store.get(run_id)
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
            decision_refs = list(previous_r1.get("decision_refs") or previous_draft.get("decision_refs") or [])
            decision_refs.append(decision_id)
            board["prd_revision"] = current_revision + 1
            if previous_r1:
                confirmed = [{**item, "status": "CONFIRMED"} for item in normalized]
                r1_content = {
                    "version": "R1",
                    "requirements": confirmed,
                    "generation_source": "user-edit",
                    "decision_refs": decision_refs,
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

            # 内容变化后，旧设计细化与语义签核不能继续冒充当前版本证据。
            board.pop("design_refinement", None)
            board.pop("semantic_review", None)
            history.append(prd_snapshot(run, note=note, edited_at=edited_at))
            self._record(run, "PRD_USER_EDITED", {
                "from_revision": current_revision,
                "to_revision": current_revision + 1,
                "decision_id": decision_id,
                "r1_id": (board.get("r1") or {}).get("r1_id"),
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
            run["round"] += 1
            run["max_rounds"] = max(run["max_rounds"], run["round"])
            run["status"] = "READY"
            run["stage"] = "CRITIQUE"
            self._record(run, "DISCUSSION_RECONSIDERED", {
                "round": run["round"], "max_rounds": run["max_rounds"], "scope_review": True,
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
