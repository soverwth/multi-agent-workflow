from __future__ import annotations

import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from workflow_runtime.canonical import canonical_hash, decision_override_payload, design_review_hash
from workflow_runtime.design_sections import normalize_design_sections, reviewable_design

from .errors import AgentExecutionError, WorkflowError
from .llm import OpenAICompatibleClient
from .requirement_templates import local_requirements
from .spec_quality import accepted_risks_from_signoffs, merge_accepted_risks, objection_is_closed

ROLES = ("产品经理", "用户研究员", "技术架构师", "质疑者")


class LocalAgentGateway:
    """可插拔角色网关；只有未配置模型时才使用明确标记的离线规则。"""

    def __init__(self, llm_client: OpenAICompatibleClient | None = None):
        self.llm_client = llm_client or OpenAICompatibleClient()

    @staticmethod
    def _source(blackboard: dict | None, key: str, source: str) -> str:
        if isinstance(blackboard, dict):
            sources = blackboard.setdefault("generation_sources", {})
            sources[key] = source
        return source

    def _complete(self, *, system: str, user: dict, context: dict) -> dict:
        if not context.get("run_id"):
            raise AgentExecutionError("模型调用缺少 run_id，无法建立可追溯工件。")
        return self.llm_client.complete_json(
            system=system,
            user=json.dumps(user, ensure_ascii=False),
            context=context,
        )

    @staticmethod
    def _parallel_roles(call):
        """四个角色分别调用；任一真实调用失败都向上抛出，不伪造其余结果。"""
        with ThreadPoolExecutor(max_workers=len(ROLES)) as pool:
            return list(pool.map(call, ROLES))

    def _dynamic_questions(self, idea: str, constraints: str, extra_context: list[str]) -> list[str]:
        text = f"{idea} {constraints} {' '.join(extra_context)}".lower()
        questions: list[str] = []
        if any(token in text for token in ("失物", "招领", "物品", "认领")):
            questions.append("失物信息需要记录哪些地点、时间和图片字段，哪些字段允许公开？")
            questions.append("认领流程是否需要人工核验身份，还是仅需提交申请和理由？")
        if any(token in text for token in ("预约", "设备", "借用", "会议室", "实验室")):
            questions.append("预约冲突按时间重叠还是资源占用判定？")
            questions.append("取消预约是否需要审批以及是否保留历史记录？")
        if any(token in text for token in ("聊天", "社交", "消息", "通讯")):
            questions.append("消息是否需要端到端私密性，还是仅做会话级权限控制？")
        if any(token in text for token in ("成本", "预算", "性能", "隐私", "权限")):
            questions.append("你提到的约束中，哪一个是本轮不可妥协的验收条件？")
        if not questions:
            questions.append(f"对于“{idea}”，本轮最小可发布范围必须包含哪三类用户操作？")
        if extra_context:
            questions.append(f"已消费用户回答“{extra_context[-1]}”，还需确认该回答改变了哪项验收条件？")
        return list(dict.fromkeys(questions))[:4]

    def frame(
        self,
        idea: str,
        constraints: str,
        extra_context: list[str] | None = None,
        run_id: str = "",
    ) -> dict:
        answers = list(extra_context or [])
        if self.llm_client.enabled():
            result = self._complete(
                system=(
                    "你是需求分析 Agent。请围绕用户想法生成有针对性的澄清问题，"
                    "问题要依据想法、约束和已回答内容而变化，不要输出固定模板。"
                    "只输出 JSON: problem, assumptions, open_questions, needs_more_context。"
                    "open_questions 必须是纯问题字符串数组。若需求已足够明确，返回空数组并将 needs_more_context 设为 false。"
                ),
                user={"idea": idea, "constraints": constraints, "answers": answers},
                context={"run_id": run_id, "node_id": "INTAKE", "role": "产品经理"},
            )
            raw_questions = result.get("open_questions")
            if not isinstance(raw_questions, list):
                raise AgentExecutionError("模型澄清结果的 open_questions 必须是数组。")
            questions = []
            for item in raw_questions:
                question = item.get("question") if isinstance(item, dict) else item
                if isinstance(question, str) and question.strip():
                    questions.append(question.strip())
            if not questions and (raw_questions or result.get("needs_more_context") is not False):
                raise AgentExecutionError("模型未给出澄清问题。")
            return {
                "problem": str(result.get("problem") or f"围绕“{idea}”形成可评审的 MVP 建设方案。"),
                "assumptions": [str(item) for item in result.get("assumptions", [])] or ["目标用户与真实使用频率尚待验证"],
                "open_questions": questions[:4],
                "needs_more_context": bool(result.get("needs_more_context", bool(answers) and len(answers) < 2)),
                "generation_source": "llm",
            }
        return {
            "problem": f"围绕“{idea}”形成可评审的 MVP 建设方案。",
            "assumptions": ["目标用户与真实使用频率尚待验证", "团队优先实现可验证的最小流程"],
            "open_questions": self._dynamic_questions(idea, constraints, answers),
            "needs_more_context": bool(answers) and len(answers) < 2,
            "generation_source": "local-offline-fallback",
        }

    def independent(
        self,
        idea: str,
        constraints: str,
        scenario: str,
        extra_context: list[str] | None = None,
        run_id: str = "",
    ) -> list[dict]:
        if scenario == "agent_failure":
            raise AgentExecutionError("B04 角色调用失败：已模拟模型超时，未生成任何观点。")
        if self.llm_client.enabled():
            def one_role(role: str) -> dict:
                result = self._complete(
                    system=(
                        f"你是{role}，现在执行独立发散。你只能依据输入形成本角色观点，"
                        "不得代替其他角色作答，也不得假设已看过其他角色答案。"
                        "只输出 JSON: claim, reason, evidence, assumptions, impact。"
                    ),
                    user={"idea": idea, "constraints": constraints, "user_context": extra_context or []},
                    context={"run_id": run_id, "node_id": "DIVERGE", "role": role},
                )
                normalized = {
                    "role": role,
                    "claim": str(result.get("claim") or "").strip(),
                    "reason": str(result.get("reason") or "").strip(),
                    "evidence": str(result.get("evidence") or "").strip(),
                    "assumptions": [str(item) for item in result.get("assumptions", [])],
                    "impact": str(result.get("impact") or "").strip(),
                    "generation_source": "llm",
                }
                if not all(normalized.get(field) for field in ("claim", "reason", "evidence", "impact")):
                    raise AgentExecutionError(f"{role} 的独立观点缺少理由、证据或影响。")
                return normalized

            return self._parallel_roles(one_role)
        content = {
            "产品经理": "先把核心价值、MVP 范围和非目标写清楚，避免未经评审持续扩张功能。",
            "用户研究员": "目标用户、场景频率和痛点真实性仍需要用户证据，不能把角色推测写成事实。",
            "技术架构师": "采用明确接口和可替换适配器实现基础流程，优先控制依赖、成本与可测试性。",
            "质疑者": "需要主动检查隐私、权限、失败路径和范围假设，防止多个角色互相附和形成假共识。",
        }
        return [{
            "role": role, "claim": content[role],
            "reason": (
                f"该观点只来自{role}的专业职责，首轮未读取其他角色答案。"
                + (f" 已纳入 {len(extra_context or [])} 条阶段边界用户补充。" if extra_context else "")
            ),
            "evidence": "当前仅有用户输入，无外部事实证据。",
            "assumptions": ["输入想法具有进一步评审价值"],
            "impact": "影响 Proposal 的范围、风险与验证计划。",
            "generation_source": "local-offline-fallback",
        } for role in ROLES]

    def roundtable_reply(
        self,
        blackboard: dict,
        role: str,
        *,
        action: str,
        content: str,
        claim: dict | None,
        opponent_reply: dict | None = None,
    ) -> dict:
        if self.llm_client.enabled():
            result = self._complete(
                system=(
                    f"你是{role}，请回应圆桌请求。如有另一角色的回应，具体说明你的赞同或反对依据。"
                    "先用日常语言说清担忧和下一步。技术设计由负责的 Agent 拟定；只向用户询问必须由其决定的产品偏好。"
                    "使用需求与已有观点，缺少证据时明确指出。只返回 JSON 对象，字段 reply 是简洁的中文回应。"
                ),
                user={
                    "idea": blackboard.get("idea"),
                    "constraints": blackboard.get("constraints"),
                    "user_context": blackboard.get("user_context", []),
                    "action": action,
                    "request": content,
                    "referenced_claim": claim,
                    "opponent_reply": opponent_reply,
                },
                context={"run_id": blackboard["run_id"], "node_id": "ROUNDTABLE", "role": role},
            )
            reply = result.get("reply")
            if not isinstance(reply, str) or not reply.strip():
                raise AgentExecutionError(f"{role} 的圆桌回复为空。")
            return {"role": role, "reply": reply.strip(), "generation_source": "llm"}

        guidance = {
            "产品经理": "先明确受影响的用户路径和首期验收条件。",
            "用户研究员": "从目标用户收集使用反馈，并记录不符合预期的场景。",
            "技术架构师": "至少列出正常路径、失败路径和可复验的接口约束。",
            "质疑者": "先找一个可复现的反例，检查隐私、权限和失败处理是否成立。",
        }
        subject = claim["claim"] if claim else blackboard["idea"]
        opening = (
            f"另一位角色从{opponent_reply['role']}的角度回应了这个议题。"
            if opponent_reply else ""
        )
        return {
            "role": role,
            "reply": f"{opening}针对「{subject}」，{guidance[role]}",
            "generation_source": "local-offline-fallback",
        }

    def suggest_objection_responses(
        self, blackboard: dict, objections: list[dict], critic_replies: list[str],
    ) -> dict[str, dict]:
        """拟定可复核的候选方案，异议状态由后续评审决定。"""
        suggestions = {}
        if self.llm_client.enabled():
            try:
                result = self._complete(
                    system=(
                        "你是技术架构师，为用户看不懂或无法回答的异议拟方案。只输出 JSON 对象 {suggestions: [...]}，"
                        "每项含 objection_id、plain_summary、proposal、check。按输入原样引用编号。"
                        "plain_summary 用一句白话解释为什么要处理此事；proposal 给一个可试的具体做法，说明影响与边界；"
                        "check 写清上线前由团队核实什么、如何核实。优先遵守最新用户约束。"
                        "没有证据或适用规则待确认时，优先提供隔离的演示方案，明确哪些能力暂缓开放。"
                        "不可替用户改变硬约束、要求用户自行设计、虚构测试证据或给出合规结论。每个字段最多 140 字。"
                    ),
                    user={
                        "idea": blackboard.get("idea"),
                        "constraints": blackboard.get("constraints"),
                        "user_context": blackboard.get("user_context", []),
                        "objections": objections,
                        "critic_replies": critic_replies,
                    },
                    context={"run_id": blackboard["run_id"], "node_id": "OBJECTION_GUIDANCE", "role": "技术架构师", "max_tokens": 3000},
                )
            except AgentExecutionError:
                # 指引不可用时保留未验证状态，下一轮仍可读取异议与本地验证建议。
                result = {}
            raw = result.get("suggestions")
            expected = {item["objection_id"] for item in objections}
            if isinstance(raw, list):
                for item in raw:
                    if not isinstance(item, dict):
                        continue
                    objection_id = str(item.get("objection_id"))
                    fields = {key: item.get(key) for key in ("plain_summary", "proposal", "check")}
                    if objection_id in expected and all(isinstance(value, str) and value.strip() for value in fields.values()):
                        suggestions[objection_id] = {
                            **{key: value.strip() for key, value in fields.items()}, "generation_source": "llm",
                        }
        for item in objections:
            objection_id = item["objection_id"]
            if objection_id not in suggestions:
                suggestions[objection_id] = self._local_objection_guidance(item)
        return suggestions

    @staticmethod
    def _local_objection_guidance(objection: dict) -> dict:
        content = objection["content"]
        if "年龄" in content or "未成年" in content:
            summary = "需要确认怎样判断用户是否达到年龄要求，以及怎样留下可追溯的记录。"
            proposal = "先用测试账号模拟通过、未通过和查询失败，演示时无需上传身份证。正式方案可评估只接收核验结果或回执。"
            check = "团队上线前核对适用的实名要求、回执是否足以举证，以及记录保留多久、谁能查看。"
        elif any(term in content for term in ("实名", "身份核验", "身份证")):
            summary = "需要确认平台在哪些环节核对身份，以及会保留哪些记录。"
            proposal = "先用测试账号模拟身份核验和失败路径，待核实的实名功能留在演示范围外。"
            check = "团队上线前核实适用要求、保留字段、查询权限和删除时机。"
        elif objection["category"] == "fact":
            summary = "团队需要用可复查的证据核对这个判断。"
            proposal = "先把这个判断当成待验证假设，用最小测试或样例数据走一遍受影响的流程。"
            check = "团队记录测试步骤和观察结果；证据齐全后再判断是否采用。"
        else:
            summary = "团队需要决定首期做哪些事，以及范围缩小后是否仍能达到目标。"
            proposal = "先验证不依赖这项取舍的核心流程，把本项涉及的能力暂留在候选范围。"
            check = "团队列出受影响的功能与失败情况，通过可观察的验收条件复核范围。"
        return {"plain_summary": summary, "proposal": proposal, "check": check, "generation_source": "local-offline-fallback"}

    def consolidate_objections(self, blackboard: dict, objections: list[dict]) -> dict:
        """给所有角色同一份待审范围。只有后续复核可以处置异议。

        返回 ``{"scope", "decisions"}`` 或 ``{"unavailable": <原因>, "transient": bool}``。
        整合失败不阻断讨论，但原因必须可见，不能静默退化为各角色各自为政。
        ``transient=True`` 表示连接/模型故障，重试可能成功；否则为确定性失败，需要新输入。
        """
        if not self.llm_client.enabled():
            return {"unavailable": "模型未启用，无法整合首版方案。", "transient": True}
        try:
            result = self._complete(
                system=(
                    "你是首版方案整合者。综合开放异议，给出一份统一的可交付范围和一套验收口径。"
                    "遵守明确的用户要求，同一问题的不同表述归到同一组。用输入中真实存在的异议编号。"
                    '只输出 JSON 对象 {"scope":"首版范围","decisions":[{"objection_ids":["O001"],'
                    '"disposition":"adopt","change":"具体做法","check":"验收或上线前验证条件"}]}。'
                    "adopt 用于有明确可执行做法和验收口径的设计取舍。"
                    "defer 表示把缺证据、缺外部批准或无法实测的能力明确移出首版，写清首版替代做法及正式开放前的验证。"
                    "如果缺少的证据是这个首版核心功能本身所必需，且无法在保留用户要求的前提下隔离，就省略该项，继续保留异议。"
                    "保留用户明确要求、已接受的决定和已提供的证据，禁止编造试点结果、第三方授权或合规结论。"
                    "建议中的数字是拟定口径。把相互冲突的数字统一为一个目标，并明确如何测量以及未达标时怎么办。"
                ),
                user={
                    "idea": blackboard.get("idea"),
                    "constraints": blackboard.get("constraints"),
                    "user_context": blackboard.get("user_context", []),
                    "decisions": blackboard.get("decisions", []),
                    "objections": objections,
                },
                context={"run_id": blackboard["run_id"], "node_id": "DISCUSSION_SCOPE", "role": "方案整合者", "max_tokens": 3200},
            )
        except AgentExecutionError as error:
            return {"unavailable": f"整合模型调用失败：{error}", "transient": True}
        scope = result.get("scope")
        raw_decisions = result.get("decisions")
        if not isinstance(scope, str) or not scope.strip() or not isinstance(raw_decisions, list):
            return {"unavailable": "整合结果缺少 scope 或 decisions。"}

        available = {item["objection_id"] for item in objections}
        decisions = []
        rejected = 0
        for item in raw_decisions:
            if not isinstance(item, dict) or item.get("disposition") not in ("adopt", "defer"):
                rejected += 1
                continue
            ids = item.get("objection_ids")
            change, check = item.get("change"), item.get("check")
            if not isinstance(ids, list) or not ids or not all(isinstance(ref, str) and ref in available for ref in ids):
                rejected += 1
                continue
            if not all(isinstance(value, str) and value.strip() for value in (change, check)):
                rejected += 1
                continue
            available.difference_update(ids)
            decisions.append({
                "objection_ids": list(dict.fromkeys(ids)), "disposition": item["disposition"],
                "change": change.strip(), "check": check.strip(),
            })
        if not decisions:
            return {"unavailable": f"整合结果中 {rejected} 项决定均引用了不存在的异议编号或字段不完整。"}
        return {"scope": scope.strip(), "decisions": decisions, "rejected": rejected}
    def critique(self, blackboard: dict, round_number: int, scenario: str, extra_context: list[str] | None = None) -> dict:
        if self.llm_client.enabled():
            valid_ids = {item["claim_id"] for item in blackboard.get("claims", [])}
            existing_objections = {
                item["objection_id"]: item for item in blackboard.get("objections", [])
            }
            scope = blackboard.get("discussion_scope")
            scoped_ids = {ref for item in (scope or {}).get("decisions", []) for ref in item["objection_ids"]}
            user = {
                "idea": blackboard.get("idea", ""),
                "constraints": blackboard.get("constraints", ""),
                "claims": blackboard.get("claims", []),
                "objections": blackboard.get("objections", []),
                "discussion_scope": scope,
                "decisions": blackboard.get("decisions", []),
                "round": round_number,
                "scenario": scenario,
                "user_context": extra_context or [],
            }
            input_hash = canonical_hash(user)
            checkpoint = blackboard.get("critique_checkpoint") or {}
            completed = checkpoint["roles"] if checkpoint.get("input_hash") == input_hash else {}

            def normalize(role: str, result: dict) -> dict:
                raw_objections = result.get("objections")
                resolved_ids = result.get("resolved_ids")
                reasons = result.get("resolution_reasons")
                stance = result.get("stance")
                # 缺少结案信息时保留既有异议；新增异议和本角色立场仍必须明确给出。
                if resolved_ids is None:
                    resolved_ids = []
                if reasons is None or reasons == []:
                    reasons = {}
                if isinstance(stance, str):
                    stance = {"stance": stance, "reason": result.get("reason")}
                for name, value, expected, label in (
                    ("objections", raw_objections, list, "数组"),
                    ("resolved_ids", resolved_ids, list, "数组"),
                    ("resolution_reasons", reasons, dict, "对象"),
                    ("stance", stance, dict, "对象"),
                ):
                    if not isinstance(value, expected):
                        raise AgentExecutionError(f"{role} 的评审结果中 {name} 必须是{label}。")
                objections = []
                for item in raw_objections:
                    if not isinstance(item, dict):
                        raise AgentExecutionError(f"{role} 返回了非对象异议。")
                    same_issue = item.get("same_issue_as")
                    previous = existing_objections.get(same_issue.strip()) if isinstance(same_issue, str) else None
                    if previous is not None:
                        evidence = "".join(str(item.get("evidence") or "").split())
                        old_evidence = "".join(str(previous.get("evidence") or "").split())
                        if previous.get("status") in ("open", "responded") or not evidence or evidence == old_evidence:
                            continue
                    normalized = {
                        "raised_by": role,
                        "target_id": str(item.get("target_id") or ""),
                        "category": str(item.get("category") or ""),
                        "content": str(item.get("content") or "").strip(),
                        "severity": str(item.get("severity") or ""),
                        "evidence": str(item.get("evidence") or "").strip(),
                        "status": str(item.get("status", "open")),
                        "generation_source": "llm",
                    }
                    if (
                        normalized["target_id"] not in valid_ids
                        or normalized["category"] not in ("fact", "value", "tradeoff")
                        or normalized["severity"] not in ("low", "medium", "high")
                        or normalized["status"] != "open"
                        or not normalized["content"]
                        or not normalized["evidence"]
                    ):
                        raise AgentExecutionError(f"{role} 返回了无效异议。")
                    objections.append(normalized)
                resolutions = {}
                for objection_id in map(str, resolved_ids):
                    item = existing_objections.get(objection_id, {})
                    reason = reasons.get(objection_id)
                    if (
                        item.get("raised_by") == role
                        and item.get("status") == "open"
                        and (objection_id in scoped_ids or (
                            scenario != "normal" and (item.get("guidance") or {}).get("generation_source") == "llm"
                        ))
                        and stance.get("stance") in ("Agree", "Conditional")
                        and isinstance(reason, str) and reason.strip()
                    ):
                        resolutions[objection_id] = f"{role}复核：{reason.strip()}"
                normalized_stance = {
                    "role": role,
                    "stance": str(stance.get("stance") or ""),
                    "reason": stance["reason"].strip() if isinstance(stance.get("reason"), str) else "",
                    "generation_source": "llm",
                }
                if normalized_stance["stance"] not in ("Agree", "Conditional", "Disagree", "Pending") or not normalized_stance["reason"]:
                    raise AgentExecutionError(f"{role} 的批判立场或理由无效。")
                return {"objections": objections, "resolutions": resolutions, "stance": normalized_stance}

            def one_role(role: str) -> dict:
                system = (
                    f"你是{role}，现在执行第 {round_number} 轮结构化批判。只能代表本角色。"
                    "以用户的 idea、constraints 和最新 user_context 为准；核对已记入 decisions 的取舍。"
                    "新增异议前，先确认原始约束、已采纳决定和当前方案都未给出一致、可验收的答案。"
                    "优先复核自己尚未关闭的异议与技术架构师的 guidance。先判断是否回应了真正的阻断问题；"
                    "已有具体做法和可执行的验证条件可以解决设计问题，待测试不等于已经验证。"
                    "缺少外部事实、合规依据或圆桌索取的证据时保持开放；证据已提供时在复核理由中写明来源。"
                    "不得把猜测、转述或其他角色的异议判为已关闭。"
                    "重复问题使用 same_issue_as 引用历史编号，包括已经处置的异议。"
                    "当前方案引入新阻断，或新证据足以改变既有结论时，请提出异议并写明依据。"
                    "若输入包含 discussion_scope，所有角色审核同一方案。只在明确同意所列具体决定且保留用户硬约束时，才把自己的编号放入 resolved_ids。"
                    "defer 仅表示同意该能力留在首版以外，外部证据仍须在正式开放前验证。该能力对首版不可缺时继续保留异议。"
                    "resolution_reasons 写清认可的取舍、可用的验收条件和仍缺的证据。"
                    '只输出一个 JSON 对象，严格沿用以下字段和类型：'
                    '{"objections":[],"resolved_ids":[],"resolution_reasons":{},'
                    '"stance":{"stance":"Conditional","reason":"在这里写本角色的实际理由"}}。'
                    "objections 最多 2 项，每项含 target_id/category/content/severity/evidence/status；"
                    "content 不超过 120 字，evidence 不超过 100 字。category 为 fact/value/tradeoff，"
                    "severity 为 low/medium/high，status 为 open。"
                    "resolved_ids 为数组，每项是本角色可关闭的 objection_id；resolution_reasons 为编号到具体复核理由的对象。"
                    "stance 含 stance/reason，stance 只能 Agree/Conditional/Disagree/Pending，reason 不超过 120 字。"
                    "没有新增异议或可关闭项时，对应字段用空数组、空对象。"
                )
                context = {
                    "run_id": str(blackboard.get("run_id") or ""),
                    "node_id": "CRITIQUE", "role": role, "max_tokens": 3000,
                }
                result = self._complete(system=system, user=user, context=context)
                try:
                    return normalize(role, result)
                except AgentExecutionError as error:
                    try:
                        repaired = self._complete(
                            system=system + "这次是格式修正。根据 schema_error 修正字段和值。保留符合要求的异议、立场和证据。",
                            user={**user, "schema_error": str(error), "previous_result": result},
                            context=context,
                        )
                        return normalize(role, repaired)
                    except AgentExecutionError as repair_error:
                        raise AgentExecutionError(f"自动修正评审格式后仍未完成。{repair_error}") from repair_error

            def review_role(role: str) -> dict | AgentExecutionError:
                if role in completed:
                    return completed[role]
                try:
                    return one_role(role)
                except AgentExecutionError as error:
                    return error

            results = self._parallel_roles(review_role)
            failures = [result for result in results if isinstance(result, AgentExecutionError)]
            if failures:
                blackboard["critique_checkpoint"] = {
                    "input_hash": input_hash,
                    "roles": {role: result for role, result in zip(ROLES, results) if isinstance(result, dict)},
                }
                raise failures[0]
            blackboard.pop("critique_checkpoint", None)
            resolutions = {key: value for result in results for key, value in result["resolutions"].items()}
            return {
                "objections": [item for result in results for item in result["objections"]],
                "resolved_ids": list(resolutions),
                "resolution_reasons": resolutions,
                "stances": [result["stance"] for result in results],
            }
        if blackboard.get("critique_checkpoint") or any(
            claim.get("generation_source") == "llm" for claim in blackboard.get("claims", [])
        ):
            raise AgentExecutionError("本轮评审需要连接大模型。请检查模型配置后继续。")
        objections = blackboard["objections"]
        stances = []
        new_objections = []
        if round_number > 1 and scenario == "normal":
            unresolved = [item for item in objections if item["status"] in ("open", "responded")]
            resolved_ids = [item["objection_id"] for item in unresolved if item.get("generation_source") == "local-offline-fallback"]
            if len(resolved_ids) < len(unresolved):
                stance, reason = "Conditional", "仍有需要真实证据或角色复核的异议。"
            else:
                stance, reason = "Agree", "本地演示异议已复核。"
            stances = [{"role": role, "stance": stance, "reason": reason} for role in ROLES]
            return {"objections": [], "resolved_ids": resolved_ids, "stances": stances}
        else:
            claims = blackboard["claims"]
            if scenario == "value_conflict":
                new_objections.append({
                    "raised_by": "质疑者", "target_id": claims[0]["claim_id"], "category": "value",
                    "content": "功能完整性与隐私、成本之间存在需要显式取舍的价值冲突，不能由模型投票代替。",
                    "severity": "high", "evidence": "当前规格没有给出团队的价值优先级。", "status": "open",
                })
            elif scenario == "budget_exhaustion":
                new_objections.append({
                    "raised_by": "质疑者", "target_id": claims[0]["claim_id"], "category": "tradeoff",
                    "content": f"第 {round_number} 轮仍出现新的范围与成本权衡，需要进一步证据。",
                    "severity": "medium", "evidence": "尚无新调研证据。", "status": "open",
                })
            else:
                new_objections.extend([
                    {
                        "raised_by": "质疑者", "target_id": claims[0]["claim_id"], "category": "fact",
                        "content": "核心价值成立所需的用户证据尚未提供，需要把未知项保留到报告。",
                        "severity": "medium", "evidence": "当前没有用户访谈或检索证据。", "status": "open",
                    },
                    {
                        "raised_by": "技术架构师", "target_id": claims[-1]["claim_id"], "category": "tradeoff",
                        "content": "需要明确基础版的失败处理和实现边界，否则验收成本不可估计。",
                        "severity": "medium", "evidence": "设计约束中尚未列出完整失败矩阵。", "status": "open",
                    },
                ])
            stances = [{"role": role, "stance": "Disagree" if role == "质疑者" else "Conditional", "reason": "需要回应本轮具体异议并补充验证条件。"} for role in ROLES]
        for item in new_objections:
            item["generation_source"] = "local-offline-fallback"
        for item in stances:
            item["generation_source"] = "local-offline-fallback"
        return {"objections": new_objections, "resolved_ids": [], "stances": stances}

    def draft_proposal(self, blackboard: dict, extra_context: list[str] | None = None) -> str:
        if self.llm_client.enabled():
            def validate_proposal(result: dict) -> str | None:
                proposal = result.get("proposal")
                if not isinstance(proposal, str) or len(proposal.strip()) < 80:
                    return "模型 Proposal 的 proposal 必须是覆盖所需评审内容的 Markdown 字符串，正文至少 80 字。"
                return None

            result = self._complete_with_compact_retry(
                system=(
                    "你是 Proposal 起草 Agent。基于观点、异议、用户补充起草方案。"
                    '只输出 {"proposal":"方案正文"}。proposal 必须是 Markdown 字符串，换行写成 JSON 转义。'
                    "正文至少 80 字，用简短段落概述背景、目标、MVP、风险与验证计划，优先写可执行的规则。"
                    "把已复核方案的 guidance.check 写入验证计划；保持待核实条件与原型范围，不能把设计评审写成已实测或已获准上线。"
                ),
                user={
                    "idea": blackboard.get("idea", ""),
                    "constraints": blackboard.get("constraints", ""),
                    "claims": blackboard.get("claims", []),
                    "objections": blackboard.get("objections", []),
                    "decisions": blackboard.get("decisions", []),
                    "discussion_scope": blackboard.get("discussion_scope"),
                    "user_context": extra_context or [],
                },
                context={
                    "run_id": str(blackboard.get("run_id") or ""),
                    "node_id": "PROPOSAL_REVIEW", "role": "方案整合者",
                },
                compact_instruction="只用一个简短 Markdown 字符串写入 proposal，保留原型范围、明确取舍和待执行验证。",
                validate_result=validate_proposal,
            )
            self._source(blackboard, "proposal_draft", "llm")
            return result["proposal"].strip() + "\n\n<!-- generation_source: llm -->"
        self._source(blackboard, "proposal_draft", "local-offline-fallback")
        supplement = ""
        if extra_context:
            supplement = "\n\n## 阶段边界用户补充\n" + "\n".join(f"- {item}" for item in extra_context)
        return (
            f"# Proposal：{blackboard['idea']}\n\n"
            "## 背景与问题\n形成范围明确、可验证、保留分歧的最小建设方案。\n\n"
            "## 目标用户与价值\n目标用户及使用频率仍需验证；首期价值以可观察的核心流程为准。\n\n"
            "## MVP 范围与非目标\n仅纳入经评审的核心能力；证据不足或未经确认的功能不进入基线。\n\n"
            "## 技术方案概要\n使用职责明确的角色适配器、结构化黑板和受控 Workflow；模型输出不代替质量证据。\n\n"
            "## 风险与成功指标\n重点检查隐私、权限、成本、失败路径；以规定用例和人工评审记录作为阶段证据。"
            + supplement
        )

    def review_proposal(self, blackboard: dict, extra_context: list[str] | None = None) -> list[dict]:
        if self.llm_client.enabled():
            def one_role(role: str) -> dict:
                result = self._complete(
                    system=(
                        f"你是{role}，现在独立审阅 Proposal。只能代表本角色给出立场，"
                        "必须阅读方案、未决异议和决定，不能替其他角色签名。"
                        "同时审查需求草案的参与者、正常与异常流程、约束及可观察的验收条件，确认首期范围可验证。"
                        "若需求违反用户约束，依赖延期能力，或声称待核实的事项已经通过，应明确拒绝。"
                        "只输出 JSON: stance, reason；stance 只能 Agree/Conditional/Disagree/Pending。"
                    ),
                    user={
                        "idea": blackboard.get("idea", ""),
                        "constraints": blackboard.get("constraints", ""),
                        "proposal": blackboard.get("proposal_draft", ""),
                        "requirements_draft": blackboard.get("requirements_draft"),
                        "objections": blackboard.get("objections", []),
                        "decisions": blackboard.get("decisions", []),
                        "user_context": extra_context or [],
                    },
                    context={
                        "run_id": str(blackboard.get("run_id") or ""),
                        "node_id": "PROPOSAL_REVIEW", "role": role,
                    },
                )
                normalized = {
                    "role": role,
                    "stance": str(result.get("stance") or ""),
                    "reason": str(result.get("reason") or "").strip(),
                    "generation_source": "llm",
                }
                if normalized["stance"] not in ("Agree", "Conditional", "Disagree", "Pending") or not normalized["reason"]:
                    raise AgentExecutionError(f"{role} 的 Proposal 审阅立场或理由无效。")
                return normalized

            return self._parallel_roles(one_role)
        unresolved_high = any(item["status"] == "open" and item["severity"] == "high" for item in blackboard["objections"])
        return [{
            "role": role,
            "stance": "Pending" if unresolved_high else "Agree",
            "reason": "仍有高影响异议，暂不审阅通过。" if unresolved_high else "已阅读 Proposal、未决项和保留分歧，同意提交 agent 共识确认。",
            "generation_source": "local-offline-fallback",
        } for role in ROLES]


    @staticmethod
    def _scope_request_field_bounds(contract: dict[str, Any]) -> dict[str, Any]:
        """把请求边界绑定到具体操作，避免同名查询筛选与写字段互相覆盖。"""
        raw_bounds = contract.get("field_bounds")
        if not isinstance(raw_bounds, dict):
            raise AgentExecutionError("设计契约细化的 field_bounds 必须是对象。")
        scoped: dict[str, Any] = {}
        used: set[str] = set()
        for operation in contract.get("operations") or []:
            if not isinstance(operation, dict) or not str(operation.get("op_id") or "").strip():
                raise AgentExecutionError("设计契约细化的操作缺少 op_id。")
            op_id = str(operation["op_id"])
            for field in operation.get("request_fields") or []:
                if not isinstance(field, dict):
                    raise AgentExecutionError(f"{op_id} 的请求字段必须是对象。")
                name = str(field.get("name") or "")
                bound_ref = f"{op_id}.request.{name}"
                # 同时接受模型原样返回的 op_id.request.field 与未限定字段名。
                # 若两者同时出现，内容必须一致，否则不能猜测应该采用哪一份。
                original_ref = f"{operation.get('model_op_id')}.request.{name}"
                candidates = list(dict.fromkeys(
                    key for key in (bound_ref, name, original_ref) if key in raw_bounds
                ))
                if not candidates:
                    continue
                values = [raw_bounds[key] for key in candidates]
                if any(not isinstance(value, dict) for value in values):
                    raise AgentExecutionError(f"field_bounds.{name} 必须是对象。")
                if any(value != values[0] for value in values[1:]):
                    raise AgentExecutionError(f"{bound_ref} 的限定与未限定定义冲突。")
                if bound_ref in scoped:
                    raise AgentExecutionError(f"{op_id} 存在重复请求字段 {name}。")
                bound = json.loads(json.dumps(values[0], ensure_ascii=False))
                if field.get("required") is not None:
                    bound["required"] = field["required"]
                bound["operation_ref"] = op_id
                scoped[bound_ref] = bound
                field["bound_ref"] = bound_ref
                used.update(candidates)
        unused = sorted(set(raw_bounds) - used)
        if unused:
            raise AgentExecutionError(
                "field_bounds 未关联任何操作请求字段: " + ", ".join(unused)
            )
        return scoped

    def _complete_with_compact_retry(
        self,
        *,
        compact_instruction: str = (
            "本次只输出满足本批验收所需的最小完整契约；操作、字段、实体和边界均不得复述其他需求，"
            "不写解释性长文，summary 不超过 80 字；不得为缩短输出而省略本批必需操作、"
            "错误语义、有限状态枚举或旧风险修复。"
        ),
        validate_result: Callable[[dict], str | None] | None = None,
        **request: Any,
    ) -> dict:
        """输出截断、非法 JSON 或字段格式不符时，尝试一次紧凑重试。"""
        try:
            result = self._complete(**request)
        except AgentExecutionError as error:
            message = str(error)
            if "max_tokens" not in message and "不是合法 JSON" not in message:
                raise
            retry_reason = "上一响应达到 max_tokens 或不是合法 JSON，请生成紧凑且完整的 JSON。"
        else:
            retry_reason = validate_result(result) if validate_result else None
            if retry_reason is None:
                return result
        recovered = self._complete(
            system=request["system"] + "【输出预算恢复】根据反馈修正上次输出。"
            + compact_instruction + "输出前自行检查所有括号、引号与逗号。",
            user={**request["user"], "output_budget_recovery": retry_reason},
            context=request["context"],
        )
        if validate_result and (error := validate_result(recovered)):
            raise AgentExecutionError(f"自动重试后仍未获得有效输出。{error}")
        return recovered

    def _reconcile_duplicate_entities(
        self, design_spec: dict, merged: dict[str, Any], previous: dict,
    ) -> None:
        """同名实体单独做一次真实合并，避免跨批字段互斥；需求追溯集合不得缩小。"""
        groups: dict[str, list[dict]] = {}
        for entity in merged["data_model"]:
            if isinstance(entity, dict) and entity.get("entity"):
                groups.setdefault(str(entity["entity"]), []).append(entity)
        for name, definitions in groups.items():
            if len(definitions) < 2:
                continue
            req_refs = list(dict.fromkeys(
                str(ref) for item in definitions for ref in item.get("req_refs") or []
            ))
            field_names = {
                str(field.get("name")) for item in definitions
                for field in item.get("fields") or []
                if isinstance(field, dict) and field.get("name")
            }
            def merge_entity(missing_fields: list[str] | None = None) -> dict:
                recovery = bool(missing_fields)
                return self._complete_with_compact_retry(
                    system=(
                        "你是方案整合者，正在执行设计契约细化中的同名实体合并。"
                        "把 definitions 合并成唯一、可实施的实体；保留所有验收所需字段，统一主键、字段名、"
                        "状态枚举、关系和索引，不得让两个版本并存。字段类型或取值必须一致，"
                        "有限状态使用 bounds.enum；同名操作与审计记录必须引用此唯一实体。"
                        "只输出紧凑 JSON: {entity:{entity,req_refs,fields,relations,indexes}}, summary。"
                        + (
                            "【字段完整性恢复】上一次合并遗漏了 missing_fields 列出的原字段。"
                            "本次必须保留 definitions 中全部字段的并集，不得只返回常用字段或省略恢复字段。"
                            if recovery else ""
                        )
                    ),
                    user={
                        "entity_name": name,
                        "definitions": definitions,
                        "requirements": [
                            item for item in design_spec.get("requirements") or []
                            if str(item.get("req_id")) in req_refs
                        ],
                        "previous_semantic_risks": [
                            risk for risk in previous.get("risks") or [] if name in str(risk)
                        ],
                        **({"missing_fields": missing_fields} if recovery else {}),
                    },
                    context={
                        "run_id": str((design_spec.get("phase1_source") or {}).get("run_id") or ""),
                        "node_id": "DESIGN_ENTITY_RECONCILIATION", "role": "方案整合者",
                        "max_tokens": 4096,
                    },
                )

            entity = merge_entity().get("entity")
            if not isinstance(entity, dict) or entity.get("entity") != name:
                raise AgentExecutionError(f"同名实体 {name} 的合并结果无效。")
            merged_names = {
                str(field.get("name")) for field in entity.get("fields") or []
                if isinstance(field, dict) and field.get("name")
            }
            if not field_names <= merged_names:
                missing = sorted(field_names - merged_names)
                entity = merge_entity(missing).get("entity")
                if not isinstance(entity, dict) or entity.get("entity") != name:
                    raise AgentExecutionError(f"同名实体 {name} 的字段恢复结果无效。")
                merged_names = {
                    str(field.get("name")) for field in entity.get("fields") or []
                    if isinstance(field, dict) and field.get("name")
                }
            if not field_names <= merged_names:
                # 恢复调用仍漏字段时，保留原始模型定义，而不是丢弃验收字段或反复烧调用。
                # 合并后的实体、关系与状态语义仍来自真实合并结果；补齐动作显式登记。
                if not isinstance(entity.get("fields"), list):
                    raise AgentExecutionError(f"同名实体 {name} 的 fields 不是数组。")
                original_fields = {
                    str(field.get("name")): field for item in definitions
                    for field in item.get("fields") or []
                    if isinstance(field, dict) and field.get("name")
                }
                recovered = sorted(field_names - merged_names)
                for field_name in recovered:
                    entity["fields"].append(dict(original_fields[field_name]))
                entity["field_recovery"] = {
                    "source": "original_model_definitions",
                    "fields": recovered,
                }
            entity["req_refs"] = req_refs
            first = merged["data_model"].index(definitions[0])
            merged["data_model"] = [
                item for item in merged["data_model"]
                if not isinstance(item, dict) or item.get("entity") != name
            ]
            merged["data_model"].insert(first, entity)

    def review_issue_revision(
        self,
        blackboard: dict,
        issue: dict,
        *,
        reviewer: str | None = None,
    ) -> dict:
        """由原提出角色（或指定替代复核者）复核用户提交的方案修改。"""
        original_role = str(issue.get("raised_by") or "")
        requested = str(reviewer or "").strip()
        chosen = original_role if original_role in ROLES else (requested if requested in ROLES else "产品经理")
        substituted = chosen != original_role
        proposed = str(issue.get("proposed_change") or issue.get("edited_content") or issue.get("content") or "").strip()
        reviewed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if self.llm_client.enabled():
            result = self._complete(
                system=(
                    f"你是{chosen}，正在复核用户对讨论问题的方案修改。只能代表本角色判断修改是否真正回应了"
                    "原问题且不会引入新的实现分叉或验收缺口。仅当修改给出了明确、可执行、可验收的处理时才 approve；"
                    "只回复“同意”、含糊表态或没有改变原约束时必须 reject。"
                    "只输出 JSON: decision(approved/rejected), reason, conditions(可选字符串数组)。"
                ),
                user={
                    "run_id": str(blackboard.get("run_id") or ""),
                    "issue": {
                        "issue_id": issue.get("issue_id"),
                        "raised_by": original_role,
                        "severity": issue.get("severity"),
                        "content": issue.get("content"),
                        "evidence": issue.get("evidence"),
                        "suggestion": issue.get("suggestion") or issue.get("guidance"),
                    },
                    "proposed_change": proposed,
                    "constraints": blackboard.get("constraints", ""),
                    "user_context": blackboard.get("user_context", []),
                },
                context={
                    "run_id": str(blackboard.get("run_id") or ""),
                    "node_id": "ISSUE_REVISION_REVIEW",
                    "role": chosen,
                    "max_tokens": 800,
                },
            )
            decision = str(result.get("decision") or "").strip().lower()
            reason = str(result.get("reason") or "").strip()
            if decision not in ("approved", "rejected") or not reason:
                raise AgentExecutionError(f"{chosen} 的问题复核结果不完整。")
            conditions = result.get("conditions")
            return {
                "decision": decision,
                "reason": reason,
                "reviewer": chosen,
                "reviewer_substituted": substituted,
                "review_source": "llm",
                "conditions": [str(item) for item in conditions] if isinstance(conditions, list) else [],
                "reviewed_at": reviewed_at,
            }
        substantive = len(proposed) >= 4 and proposed not in {"同意", "好的", "可以", "行", "按此处理"}
        return {
            "decision": "approved" if substantive else "rejected",
            "reason": (
                "本地规则复核通过：修改方案包含明确的变更内容。"
                if substantive else "本地规则复核未通过：修改方案过于简略，需要说明具体变更。"
            ),
            "reviewer": chosen,
            "reviewer_substituted": substituted,
            "review_source": "local-rule",
            "conditions": [],
            "reviewed_at": reviewed_at,
        }

    def refine_design(self, design_spec: dict, extra_context: list[str] | None = None) -> dict:
        """分批细化契约并确定性合并，避免长 JSON 在单次响应中被截断。"""
        if not self.llm_client.enabled():
            raise AgentExecutionError("模型未启用，不能生成真实设计契约细化。")
        run_id = str((design_spec.get("phase1_source") or {}).get("run_id") or "")
        previous = (design_spec.get("design_review") or {}).get("semantic_review") or {}
        requirements = list(design_spec.get("requirements") or [])
        if not requirements:
            raise AgentExecutionError("设计契约细化缺少需求。")
        merged: dict[str, Any] = {
            "operations": [], "errors": {}, "field_bounds": {},
            "response_envelope": {}, "data_model": [], "nonfunctional": [],
        }
        summaries: list[str] = []
        operation_ids: set[str] = set()
        # 普通细化两条一批；带旧语义缺陷时逐条修订，为错误、状态与跨实体约束预留输出空间。
        batch_size = 1 if previous.get("risks") else 2
        current = design_spec.get("contract") or {}
        design_review = design_spec.get("design_review") or {}
        design_entries = design_spec.get("design_entries") or [
            {"design_id": f"DS-{item['req_id']}", "req_refs": [item["req_id"]]} for item in requirements
        ]
        for start in range(0, len(requirements), batch_size):
            batch = requirements[start:start + batch_size]
            batch_req_ids = {str(item.get("req_id") or "") for item in batch}
            current_operations = [
                item for item in current.get("operations") or []
                if isinstance(item, dict) and batch_req_ids & {str(ref) for ref in item.get("req_refs") or []}
            ]
            current_op_ids = {str(item.get("op_id") or "") for item in current_operations}
            current_bounds = {
                name: value for name, value in (current.get("field_bounds") or {}).items()
                if name.split(".request.", 1)[0] in current_op_ids
                or any(field.get("name") == name for op in current_operations for field in op.get("request_fields") or [])
            }
            current_view = {
                "operations": current_operations,
                "errors": current.get("errors") or {},
                "field_bounds": current_bounds,
                "response_envelope": current.get("response_envelope") or {},
                "data_model": [
                    item for item in current.get("data_model") or []
                    if isinstance(item, dict) and batch_req_ids & {str(ref) for ref in item.get("req_refs") or []}
                ],
                "nonfunctional": current.get("nonfunctional") or [],
            }
            # 从上一轮真实风险提取本需求必须补登记的操作，避免跨批引用连续多轮悬空。
            risk_operation_ids = set(re.findall(
                r"OP-R\d+(?:-[A-Z0-9]+)*",
                json.dumps(previous.get("risks") or [], ensure_ascii=False),
            ))
            required_new_operation_ids = sorted(
                op_id for op_id in risk_operation_ids - operation_ids - current_op_ids
                if any(
                    re.fullmatch(rf"OP-{re.escape(req_id)}(?:-[A-Z0-9]+)*", op_id)
                    for req_id in batch_req_ids
                )
            )
            project_design = {}
            design_prompt = ""
            if start + len(batch) == len(requirements):
                project_design = {"project_design": {
                    "scope_and_proposal": design_spec.get("design_context") or {},
                    "requirements": [
                        {key: item.get(key) for key in ("req_id", "title", "description", "main_flow", "constraints")}
                        for item in requirements
                    ],
                    "design_entries": [
                        {key: item.get(key) for key in ("design_id", "req_refs")} for item in design_entries
                    ],
                    "earlier_operations": [
                        {key: item.get(key) for key in ("op_id", "method", "path", "req_refs")}
                        for item in merged["operations"]
                    ],
                    "current_design_sections": design_spec.get("design_sections") or {},
                }}
                design_prompt = (
                    "有 project_design 时，追加全项目 design_sections 对象。只选用适用章节："
                    "architecture（组件、职责与依赖）、technology（选型与理由）、modules（模块职责、输入输出、"
                    "实现规则）、flows（业务主流程、异常、状态转换）、ui（页面及交互反馈）、"
                    "security（角色权限与数据保护）、deployment（运行与部署约束）、decisions（设计决策与待验证项）。"
                    "各章节值为 [{title,details,design_refs}]。details 是精简的可执行描述字符串数组；"
                    "modules、flows、ui 必须引用 project_design 中的设计条目编号。"
                    "其余章节可用空 design_refs 表示全局约束。优先补充架构、技术选型和模块实现，"
                    "依据确认需求与相关方案，保留仍适用的既有设计，明确依赖、边界和待决项。"
                    "对契约已定义的错误和状态使用引用，禁止写入无依据的技术、页面、权限或实测结果。"
                    "若系统无需 UI 或部署细节，省略对应章节。design_sections 可跨需求，contract 仍只处理本批。"
                )
            result = self._complete_with_compact_retry(
                system=(
                    "你是方案整合者，现在执行设计契约细化。只处理输入 requirements 列出的需求，"
                    "不得修改需求含义或 req_id，不得为其他需求生成操作。"
                    "current_contract 只含本批相关旧定义，shared_definitions 只供引用与复用；"
                    "输出仅含本批新增或修订内容，不得复述、包装修改其他需求，也不得复制上述输入对象。"
                    "除关闭 previous_semantic_risks 必需的变化外，保留 current_contract 已有操作、字段与语义，"
                    "不得整批重写或引入无关改名。required_new_operation_ids 是评审发现缺失且属于本批的操作，"
                    "必须使用完全相同的 op_id 登记到 operations，不得只在 notes 或其他操作中提及。"
                    "design_decisions 是确定性消歧给出的已裁决口径，必须落实到契约；若与原需求措辞冲突，"
                    "以 design_decisions 为准并在 semantics 中说明裁决依据；unresolved_disambiguation 不得忽略，"
                    "无法唯一确定时必须保留显式的待确认分支，而不是自行猜测。"
                    "每个 req_id 至少一个操作；GET 查询必须定义具体筛选请求字段和列表响应字段；"
                    "写操作必须定义具体业务字段、状态、错误响应和鉴权语义；隐私、授权、审计、状态机、"
                    "文件上传等需求必须在 operations、field_bounds、data_model、nonfunctional 中有对应设计。"
                    "previous_semantic_risks 与 previous_semantic_signoffs 是上一轮真实评审发现的待关闭缺陷；"
                    "凡涉及本批需求或共享定义，必须在输出中逐项消除歧义，不得原样重复问题或仅写说明而不改契约。"
                    "区分页面导航与 API 响应，明确成功、失败、无权限、撤回、限流及审计语义；"
                    "同一业务条件在全部相关操作中必须使用相同 HTTP 状态与错误码，不得并列多个互斥映射；"
                    "操作引用的全部错误码必须登记到 errors，且 errors 中的状态码与操作语义一致。"
                    "若需求同时限定校内实名用户与公开列表，公开仅指实名用户可见的脱敏列表，不是匿名公开；"
                    "不得把实名鉴权本身误判为需求冲突。鉴权、限流与审计必须写明判定顺序。"
                    "联系方式默认隐藏但允许发布者显式授权时，private 表示无授权不可见而非永久禁止授权；"
                    "active 授权可按发布者选择的范围生效，未授权、过期、撤回与 blocked 分支必须唯一确定。"
                    "掩码字段必须给出确定性派生算法与输入输出样例，不得只写 masked 或规则待定。"
                    "若本批操作的 path 或请求字段引用某实体 id，必须提供该实体的创建操作，或在 data 中明确"
                    "指向 current_contract/shared_definitions 已有的创建 op_id；只写前置假设或只提供查询/状态变更不合格。"
                    "同一实体的创建、读取、更新、治理与完成状态必须闭合；多个字段表达同一状态时须指定唯一权威来源和映射。"
                    "敏感信息规则覆盖本批全部自由文本、联系方式与文件元数据；同一错误码不得用于无法区分的冲突条件。"
                    "status/state/visibility 等有限取值字段必须在对应字段 bounds.enum 中列全取值，"
                    "并与操作状态码、错误码、data_model 和验收条件一致；空 bounds 不能代替有限状态约束。"
                    "非功能需求必须写明可验证的测量方法、负载条件与阈值来源，不得以健康或架构自述接口代替实测；"
                    "设计阶段尚未执行测量时，必须把证据状态标为 planned_not_run，并列出待产出的独立报告、"
                    "内容哈希、测量时间和负载，禁止虚构报告编号或实测数值；已有实测才允许引用真实证据。"
                    "设计阈值与实测值必须分字段；planned_not_run 时实测值字段 required=false 且返回 null 或省略，"
                    "不得返回占位数值，measured 时才要求实测值、content_sha256 与 measured_at。"
                    "禁止 payload/value 泛化字段，禁止 source=default；字段边界只能来自 requirement、"
                    "acceptance 或 design。shared_definitions 是前序批次已经确定的共享定义；"
                    "相同 op_id 不得重复，相同错误码和响应信封必须原样复用；同名实体必须复用同一规范定义，"
                    "不得重复定义或使用不一致字段名，跨批关联必须引用已有实体与字段。field_bounds 只描述请求字段；"
                    "required 以各 operation.request_fields 为准，同名字段在查询与写操作中可以是不同必填性，"
                    "系统会按 op_id.request.field 分别登记并写入 bound_ref，不得为消除差异而篡改 required。"
                    "只输出紧凑 JSON: contract{operations,errors,field_bounds,"
                    "response_envelope,data_model,nonfunctional}, summary。每个 operation 包含 op_id,name,"
                    "method,path,authenticated,req_refs,request_fields,response_fields,required,status,data；"
                    "operation 的请求/响应字段包含 name,type,required,bounds,source；field_bounds 的每个值"
                    "直接包含 type,required,source 以及 min_length/max_length 等约束，不要再嵌套 bounds；"
                    "data_model 每项包含 entity,req_refs,fields,relations,indexes。response_envelope 固定为 "
                    "{data:'object|null',error:{code:'string',message:'string'},meta:{}}。"
                    "当输入 two_part_output=true 时，本次只生成 operations/errors/field_bounds/response_envelope，"
                    "data_model 和 nonfunctional 必须返回空数组，由紧随其后的独立调用生成。"
                    "不要输出 contract_version 或 Markdown。"
                    + design_prompt
                ),
                user={
                    "title": design_spec.get("title"),
                    "requirements": batch,
                    **project_design,
                    "two_part_output": bool(previous.get("risks")),
                    "current_contract": current_view,
                    "required_new_operation_ids": required_new_operation_ids,
                    "shared_definitions": {
                        "errors": merged["errors"],
                        "field_bounds": merged["field_bounds"],
                        "response_envelope": merged["response_envelope"],
                        "data_model": merged["data_model"],
                        "operation_ids": sorted(operation_ids),
                    },
                    "structural_review": {
                        key: value for key, value in design_review.items() if key != "semantic_review"
                    },
                    "previous_semantic_risks": previous.get("risks", []),
                    "previous_semantic_signoffs": previous.get("signoffs", []),
                    "design_decisions": design_spec.get("design_decisions") or [],
                    "unresolved_disambiguation": (
                        (design_spec.get("disambiguation") or {}).get("unresolved") or []
                    ),
                    "user_context": extra_context or [],
                },
                context={
                    "run_id": run_id, "node_id": "DESIGN_REFINEMENT", "role": "方案整合者",
                    "max_tokens": 8192 if previous.get("risks") else 6000,
                },
            )
            contract = result.get("contract")
            if not isinstance(contract, dict):
                raise AgentExecutionError("设计契约细化缺少 contract 对象。")
            contract.pop("contract_version", None)
            raw_operations = contract.get("operations")
            if isinstance(raw_operations, list):
                # 模型偶尔会附带非本批需求的操作；保留本批引用范围内或未声明引用的操作，
                # 避免跨批重复 op_id 被改名为 -2/-3 累积成重复契约。
                contract["operations"] = [
                    operation for operation in raw_operations
                    if isinstance(operation, dict) and (
                        not operation.get("req_refs")
                        or batch_req_ids & {str(ref) for ref in operation.get("req_refs") or []}
                    )
                ]
            if previous.get("risks"):
                def generate_model_segment(
                    target_entity: str | None = None, include_nonfunctional: bool = True,
                ) -> dict:
                    target_instruction = target_entity and (
                        f"【单实体修订】本次只处理 target_entity={target_entity}，data_model 最多返回这一个实体；"
                        "不得新增、改名或复述其他实体。其他旧实体由系统分别处理或原样保留。"
                    ) or ""
                    nonfunctional_instruction = "" if include_nonfunctional else (
                        "本次非功能项已由另一调用生成，nonfunctional 必须返回 []。"
                    )
                    current_entities = current_view["data_model"]
                    shared_entities = merged["data_model"]
                    if target_entity:
                        current_entities = [
                            item for item in current_entities if item.get("entity") == target_entity
                        ]
                        shared_entities = [
                            item for item in shared_entities if item.get("entity") == target_entity
                        ]
                    model_result = self._complete_with_compact_retry(
                        system=(
                            "你是方案整合者，现在执行设计契约细化的数据模型段。根据本批需求与已确定操作，"
                            "只生成 data_model 和 nonfunctional，不重复输出操作。实体必须覆盖本批需求，"
                            "统一共享实体字段、主键、关系、索引和有限状态枚举；非功能项必须包含测量方法、"
                            "负载与阈值来源。未实测时标 planned_not_run 并列明待产出的证据，不得虚构实测报告。"
                            "current_data_model 中未受本批修订影响的实体由系统原样保留，不得复述；"
                            "data_model 只返回新增或确有字段、关系、索引、枚举修订的完整实体，未变化时返回 []。"
                            "不得为压缩输出而省略已返回实体的验收字段，也不得整批重命名或重写无关实体。"
                            + target_instruction + nonfunctional_instruction +
                            "只输出紧凑 JSON: contract{data_model,nonfunctional}, summary。"
                            "data_model 与 nonfunctional 必须直接是 JSON 数组；不得省略，不得返回 null，"
                            "不得改用 entities 字段或按实体名组织成对象。即使数组为空也必须显式返回 []。"
                        ),
                        user={
                            "requirements": batch,
                            "operations": contract.get("operations") or [],
                            "target_entity": target_entity,
                            "generate_nonfunctional": include_nonfunctional,
                            "current_data_model": current_entities,
                            "shared_data_model": shared_entities,
                            "previous_semantic_risks": previous.get("risks", []),
                            "user_context": extra_context or [],
                        },
                        context={
                            "run_id": run_id, "node_id": "DESIGN_MODEL_REFINEMENT", "role": "方案整合者",
                            "max_tokens": 8192,
                        },
                    )
                    model_contract = model_result.get("contract")
                    if not isinstance(model_contract, dict):
                        raise AgentExecutionError("设计契约细化的数据模型段缺少 contract 对象。")
                    for key in ("data_model", "nonfunctional"):
                        if not isinstance(model_contract.get(key), list):
                            detail = json.dumps({
                                "returned_keys": sorted(model_contract),
                                "value_type": type(model_contract.get(key)).__name__,
                            }, ensure_ascii=False)
                            raise AgentExecutionError(
                                f"设计契约细化的数据模型段 {key} 必须是数组：{detail}"
                            )
                    if target_entity and any(
                        not isinstance(item, dict) or item.get("entity") != target_entity
                        for item in model_contract["data_model"]
                    ):
                        raise AgentExecutionError(f"单实体修订返回了非目标实体：{target_entity}")
                    return model_contract

                current_model_size = len(json.dumps(
                    current_view["data_model"], ensure_ascii=False, separators=(",", ":"),
                ))
                if current_model_size > 4000 and current_view["data_model"]:
                    segments = [
                        generate_model_segment(str(item["entity"]), include_nonfunctional=index == 0)
                        for index, item in enumerate(current_view["data_model"])
                    ]
                    contract["data_model"] = [
                        entity for segment in segments for entity in segment["data_model"]
                    ]
                    contract["nonfunctional"] = [
                        item for segment in segments for item in segment["nonfunctional"]
                    ]
                else:
                    model_contract = generate_model_segment()
                    contract["data_model"] = model_contract["data_model"]
                    contract["nonfunctional"] = model_contract["nonfunctional"]
                # 模型只返回新增/修订实体；未提及的旧实体确定性保留，避免复述旧定义导致截断。
                revised_entity_names = {
                    str(item.get("entity")) for item in contract["data_model"]
                    if isinstance(item, dict) and item.get("entity")
                }
                contract["data_model"] = [
                    *[item for item in current_view["data_model"]
                      if str(item.get("entity")) not in revised_entity_names],
                    *contract["data_model"],
                ]
            for key in ("operations", "data_model"):
                if not isinstance(contract.get(key), list):
                    raise AgentExecutionError(f"设计契约细化的 {key} 必须是数组。")
            for operation in contract["operations"]:
                op_id = str(operation.get("op_id") or "") if isinstance(operation, dict) else ""
                if not op_id:
                    raise AgentExecutionError("设计契约细化存在空 op_id。")
                if op_id in operation_ids:
                    original = op_id
                    suffix = 2
                    while op_id in operation_ids:
                        op_id = f"{original}-{suffix}"
                        suffix += 1
                    operation["model_op_id"] = original
                    operation["op_id"] = op_id
                operation_ids.add(op_id)
            contract["field_bounds"] = self._scope_request_field_bounds(contract)
            merged["operations"].extend(contract["operations"])
            for entity in contract["data_model"]:
                if entity not in merged["data_model"]:
                    merged["data_model"].append(entity)
            for key in ("errors", "field_bounds"):
                values = contract.get(key)
                if not isinstance(values, dict):
                    raise AgentExecutionError(f"设计契约细化的 {key} 必须是对象。")
                for name, value in values.items():
                    if name in merged[key] and merged[key][name] != value:
                        detail = json.dumps(
                            {"existing": merged[key][name], "incoming": value},
                            ensure_ascii=False, sort_keys=True,
                        )
                        raise AgentExecutionError(f"不同批次的 {key}.{name} 定义冲突: {detail}")
                    merged[key][name] = value
            envelope = contract.get("response_envelope")
            if not isinstance(envelope, dict) or not envelope:
                raise AgentExecutionError("设计契约细化缺少 response_envelope。")
            if merged["response_envelope"] and merged["response_envelope"] != envelope:
                raise AgentExecutionError("不同批次的 response_envelope 定义冲突。")
            merged["response_envelope"] = envelope
            nonfunctional = contract.get("nonfunctional")
            if not isinstance(nonfunctional, list):
                raise AgentExecutionError("设计契约细化的 nonfunctional 必须是数组。")
            for item in nonfunctional:
                if isinstance(item, (dict, str)) and item not in merged["nonfunctional"]:
                    merged["nonfunctional"].append(item)
            summaries.append(str(result.get("summary") or "完成本批契约细化。").strip())
        self._reconcile_duplicate_entities(design_spec, merged, previous)
        try:
            design_sections = normalize_design_sections(
                result.get("design_sections", design_spec.get("design_sections")),
                (item["design_id"] for item in design_entries),
            )
        except ValueError as error:
            raise AgentExecutionError(str(error)) from error
        refinement = {
            "contract": merged,
            "summary": "；".join(summaries),
            "generation_source": "llm",
        }
        if design_sections:
            refinement["design_sections"] = design_sections
        return refinement

    def semantic_review(self, design_spec: dict, extra_context: list[str] | None = None) -> dict:
        """四角色分别执行真实语义评审；失败会抛出，未配置模型则明确保持待审。"""
        design_content = reviewable_design(design_spec)
        reviewed_sha256 = design_review_hash(
            design_content["requirements"],
            design_content["design_entries"],
            design_content["contract"],
            (design_spec.get("disambiguation") or {}).get("overrides"),
            design_content.get("design_sections"),
        )
        if self.llm_client.enabled():
            run_id = str((design_spec.get("phase1_source") or {}).get("run_id") or "")

            def one_role(role: str) -> dict:
                result = self._complete(
                    system=(
                        f"你是{role}，现在执行设计语义评审。只能代表本角色判断需求、设计条目"
                        "和接口契约是否语义一致、可实施且可验收；结构审查通过不等于语义通过。"
                        "必须逐项核对上一轮 risks 与签核理由是否已由当前契约关闭，并检查跨需求实体、"
                        "错误响应、鉴权、隐私、状态机及非功能证据是否一致；不得把接口自述当作实测证据。"
                        "设计阶段允许写明 planned_not_run 的待执行验收计划，这不等于实测通过；只要计划可执行、"
                        "不虚构证据，就不能仅因尚未实测而否定设计规格本身。仍有影响实施或验收的缺口时"
                        "必须返回 PENDING_AGENT_REVIEW，不能为了完成流程而放行。"
                        "若需求同时限定校内实名用户与公开列表，公开指实名用户可见的脱敏列表而非匿名公开；"
                        "不得把实名鉴权本身当成缺陷。private 联系方式表示默认隐藏但允许发布者显式授权时，"
                        "不得把 private 可授权误判为冲突。设计阈值与实测值分字段且 planned_not_run 不填实测值时，"
                        "不得要求未实测接口返回占位数值。只指出会直接导致实现分叉或验收不可判定的具体缺口，"
                        "不得用纯命名偏好、可选增强或重复已关闭风险阻止通过。"
                        "若有 design_sections，同时核对架构、业务流程与适用界面是否遵循模块边界和契约，"
                        "以及待决项是否阻碍实施或验收。"
                        "【严格引用纪律】每条 risks 必须引用具体的设计条目、设计章节、操作、字段或错误码，"
                        "并指出原文中的冲突或缺口。禁止臆造规格未声明的规则。"
                        "对于契约已明确定义的口径（权限主体、状态流转、错误码映射、隔离策略、分页上限、"
                        "变更记录等），应视为已裁决，不得因需求原文措辞差异或你自己的不同解读而判定冲突；"
                        "只有在契约文本确实自相矛盾、缺失或不可实现时才判 PENDING_AGENT_REVIEW。"
                        "先把契约相关段落核对一遍再下结论，禁止凭空推断契约允许了它实际没有允许的行为。"
                        "不得虚构外部事实。只输出 JSON: status(PASSED/PENDING_AGENT_REVIEW), "
                        "stance(Agree/Conditional/Disagree/Pending), reason, summary, risks。"
                        "reason 不超过 200 字；risks 只列最关键且当前仍存在的缺口，最多 8 条，"
                        "不得逐条复述已关闭的旧风险或把同一问题重复编号。"
                    ),
                    user={
                        "title": design_spec.get("title"),
                        **design_content,
                        "structural_review": design_spec.get("design_review", {}),
                        "previous_semantic_risks": (
                            (design_spec.get("design_review") or {}).get("semantic_review") or {}
                        ).get("risks", []),
                        "previous_semantic_signoffs": (
                            (design_spec.get("design_review") or {}).get("semantic_review") or {}
                        ).get("signoffs", []),
                        "user_context": extra_context or [],
                    },
                    context={"run_id": run_id, "node_id": "DESIGN_SEMANTIC_REVIEW", "role": role, "max_tokens": 8192},
                )
                status = str(result.get("status") or "")
                stance = str(result.get("stance") or "")
                reason = str(result.get("reason") or "").strip()
                risks = result.get("risks")
                if (
                    status not in ("PASSED", "PENDING_AGENT_REVIEW")
                    or stance not in ("Agree", "Conditional", "Disagree", "Pending")
                    or not reason
                    or not isinstance(risks, list)
                    or (status == "PASSED" and stance not in ("Agree", "Conditional"))
                ):
                    raise AgentExecutionError(f"{role} 的语义评审结果不完整或互相矛盾。")
                return {
                    "role": role,
                    "status": status,
                    "signoff": {
                        "role": role, "stance": stance, "reason": reason,
                        "generation_source": "llm",
                    },
                    "summary": str(result.get("summary") or reason),
                    "risks": [str(item) for item in risks],
                }

            results = self._parallel_roles(one_role)
            passed = all(
                item["status"] == "PASSED" and item["signoff"]["stance"] in ("Agree", "Conditional")
                for item in results
            )
            return {
                "semantic_status": "PASSED" if passed else "PENDING_AGENT_REVIEW",
                "status": "PASSED" if passed else "PENDING_AGENT_REVIEW",
                "summary": "；".join(f"{item['role']}：{item['summary']}" for item in results),
                "signoffs": [item["signoff"] for item in results],
                "risks": [f"{item['role']}：{risk}" for item in results for risk in item["risks"]],
                "review_source": "llm",
                "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "reviewed_sha256": reviewed_sha256,
            }
        return {
            "semantic_status": "PENDING_AGENT_REVIEW",
            "status": "PENDING_AGENT_REVIEW",
            "summary": "模型未启用，尚未执行真实 agent 语义评审；结构审查不能替代语义通过。",
            "signoffs": [],
            "risks": ["请配置并启用模型后再执行语义评审。"],
            "review_source": "none",
            "reviewed_sha256": reviewed_sha256,
        }


class ConsensusEvaluator:
    """B06 boundary: returns quality judgments; B02 alone decides what control action follows."""

    # 有条件收敛：开放异议须 ≤ 上一轮的此比例，或已低到下限以内（基数小时持平也算稳定）。
    CONDITIONAL_MAX_OPEN_RATIO = 0.5
    CONDITIONAL_MAX_OPEN_FLOOR = 2

    def evaluate_discussion(
        self, blackboard: dict, round_number: int, previous_open: int | None = None, addressed: int = 0,
    ) -> dict:
        open_items = [item for item in blackboard["objections"] if item["status"] == "open"]
        high = [item for item in open_items if item["severity"] == "high"]
        current = [item for item in open_items if item["round"] == round_number]
        needs_human = any(item["category"] == "value" for item in high)
        stances = blackboard.get("stances", [])
        conditional, reason = self.conditional_convergence(
            open_items, high, stances, round_number, previous_open, addressed,
        )
        return {
            "open_count": len(open_items), "high_count": len(high), "new_count": len(current),
            "needs_human": needs_human, "can_proceed": not open_items,
            "conditional_convergence": conditional,
            "reason": "存在需要 agent 自动辩论的高影响价值分歧。" if needs_human else (f"仍有 {len(open_items)} 项开放异议。" if open_items else "开放异议均已处理，可进入 Proposal 审阅。"),
            "stance_counts": self._stance_counts(stances),
            "conditional_reason": reason,
        }

    def conditional_convergence(
        self, open_items: list[dict], high: list[dict], stances: list[dict], round_number: int,
        previous_open: int | None, addressed: int = 0,
    ) -> tuple[bool, str]:
        """判断是否可以「带条件」收敛：剩余异议不是阻断，而是可验证的待办。

        爱挑刺的思考模型每轮都能找到新的细节问题，``open_count == 0`` 对它来说
        永远差最后一公里。当四位角色都已给出有条件同意、没有高影响阻断、且开放数
        在持续下降（或已低到下限以内且没有反弹）时，再跑一轮不会改变结论，
        应当进入下一阶段并把剩余异议转成待验证项。这是质量判断；是否采纳由 B02 决定。
        """
        if not open_items:
            return False, ""
        if round_number < 2:
            return False, "尚未经过至少两轮批判。"
        if addressed == 0:
            # 本轮没有处置任何异议就全员 Conditional，说明方案还没被真正审核过
            # （例如整合失败后各角色各自为政），不能当作有条件收敛。
            return False, "本轮未处置任何异议。"
        if high:
            return False, f"仍有 {len(high)} 项高影响异议未处理。"
        roles = {item.get("role") for item in stances}
        if roles != set(ROLES):
            return False, "本轮立场记录未覆盖四个角色。"
        blockers = [item for item in stances if item.get("stance") not in ("Agree", "Conditional")]
        if blockers:
            return False, f"{', '.join(item.get('role', '?') for item in blockers)} 仍持反对或保留立场。"
        if previous_open is None or previous_open == 0:
            return False, "缺少上一轮的开放异议数据。"
        # 「持续下降」在基数小时过于苛刻（2→2 持平其实已经稳定）：只要没有反弹
        # 且总数已低到下限以内，也视为稳定。实测 GLM 序列 8→4→5→2→2，最后一轮
        # 已有角色 Agree、其余全为可低成本补齐的 medium 细节。
        stable = len(open_items) <= max(
            previous_open * self.CONDITIONAL_MAX_OPEN_RATIO, self.CONDITIONAL_MAX_OPEN_FLOOR,
        )
        if not stable:
            return False, f"开放异议未显著下降（{previous_open} → {len(open_items)}）。"
        direction = "降至" if len(open_items) < previous_open else "稳定于"
        return True, (
            f"四位角色均已给出有条件同意，无高影响阻断，开放异议{direction} {len(open_items)} 项；"
            "剩余异议转为待验证项，不阻断进入 Proposal 审阅。"
        )

    def evaluate_proposal(self, blackboard: dict) -> dict:
        signoffs = blackboard.get("signoffs", [])
        pending = [item for item in signoffs if item["stance"] in ("Pending", "Disagree")]
        high = [
            item for item in blackboard["objections"]
            if item.get("severity") == "high" and not objection_is_closed(item)
        ]
        complete_roles = {item["role"] for item in signoffs} == set(ROLES)
        return {
            "can_proceed": not pending and not high and complete_roles and bool(blackboard.get("proposal_draft")),
            "needs_human": bool(high),
            "reason": "角色审阅完成且无阻断异议。" if not pending and not high and complete_roles else "Proposal 仍有未审阅、反对或高影响异议。",
            "signoff_count": len(signoffs),
        }

    @staticmethod
    def _stance_counts(stances: list[dict]) -> dict:
        result = {"Agree": 0, "Conditional": 0, "Disagree": 0, "Pending": 0}
        for item in stances:
            result[item["stance"]] = result.get(item["stance"], 0) + 1
        return result


def specification_texts(raw: object) -> list[str]:
    values = raw.splitlines() if isinstance(raw, str) else raw if isinstance(raw, (list, tuple)) else []
    return list(dict.fromkeys(item.strip() for item in values if isinstance(item, str) and item.strip()))


def r1_content_hash(r1: dict) -> str:
    content = {
        "version": str(r1.get("version") or "R1"),
        "requirements": list(r1.get("requirements") or []),
        "generation_source": str(r1.get("generation_source") or "unknown"),
        "decision_refs": list(r1.get("decision_refs") or []),
    }
    if r1.get("scope"):
        content["scope"] = r1["scope"]
    if "accepted_risks" in r1:
        content["accepted_risks"] = list(r1.get("accepted_risks") or [])
    if r1.get("spec_quality"):
        content["spec_quality"] = r1["spec_quality"]
    return canonical_hash(content)


class RequirementGateway:
    """B01 boundary with an optional structured LLM and a local fallback.

    The fallback is intentionally domain-sensitive so the prototype remains
    useful without credentials.  When an OpenAI-compatible API is configured,
    the model supplies the requirements and the same validation gate still
    requires all four agent roles to sign off.
    """

    def __init__(self, llm_client: OpenAICompatibleClient | None = None):
        self.llm_client = llm_client or OpenAICompatibleClient()

    def prepare_draft(self, blackboard: dict) -> dict:
        if self.llm_client.enabled():
            return self._prepare_with_llm(blackboard)
        return self._prepare_locally(blackboard)

    def _prepare_with_llm(self, blackboard: dict) -> dict:
        system = (
            "你是软件工程需求分析 Agent。把讨论转换成可供逐条审查与测试的 MVP 需求。"
            "只输出 JSON 对象，字段为 requirements、scope、open_questions。"
            "scope 包含 goals、target_users、out_of_scope、nonfunctional，均为字符串数组。"
            "requirements 为 2 到 8 项，按可独立验收的业务结果拆分；每项含唯一 req_id、简短 title、"
            "完整 description、priority(Must/Should/May)、actor、verification(acceptance/test/contract/manual)，"
            "以及以下字符串数组："
            "preconditions、main_flow、exception_flows、acceptance、constraints。"
            "description 说明谁在什么情境下需要什么结果，避免只复述标题。"
            "主流程按操作顺序分步写清输入、系统处理和用户看得见的结果，已有前提和状态变化要写明。"
            "异常流程说明触发条件、失败后数据是否变化及用户如何继续，未知处放入待确认项。"
            "验收条件给出可复现的操作和可观察的预期结果，覆盖成功与关键失败或边界，避免照抄流程。"
            "公共限制只放在 scope.nonfunctional，单项需求保留自己的约束。"
            "可附 input_fields 和 output_fields 描述已知业务输入和输出，每项含 name(英文标识)、label、type、required，"
            "只有讨论已确定的取值限制才写入 bounds。不得为了填表而编造字段、权限、数值、集成或实测证据。"
            "保留用户最新约束和原型范围，把缺失信息写入 open_questions；已知但待验证的上线条件放入相关需求约束。"
        )
        user = {
            "idea": blackboard.get("idea", ""),
            "constraints": blackboard.get("constraints", ""),
            "problem": blackboard.get("problem", ""),
            "proposal": blackboard.get("proposal_draft", ""),
            "claims": blackboard.get("claims", []),
            "objections": blackboard.get("objections", []),
            "decisions": blackboard.get("decisions", []),
            "user_context": blackboard.get("user_context", []),
            "open_questions": blackboard.get("open_questions", []),
        }
        result = self.llm_client.complete_json(
            system=system,
            user=json.dumps(user, ensure_ascii=False),
            context={
                "run_id": str(blackboard.get("run_id") or "unknown"),
                "node_id": str(blackboard.get("stage") or "PROPOSAL_REVIEW"),
                "role": "产品经理",
                "max_tokens": 6500,
            },
        )
        requirements = self._normalize_requirements(result.get("requirements"))
        raw_scope = result.get("scope")
        scope = dict(raw_scope) if isinstance(raw_scope, dict) else {}
        scope["open_questions"] = specification_texts(result.get("open_questions"))
        return self._draft(requirements, blackboard, source="llm", scope=scope)

    def _prepare_locally(self, blackboard: dict) -> dict:
        idea = str(blackboard.get("idea") or "通用软件系统")
        feedback = [
            item["content"] for item in blackboard.get("feedback_writebacks") or []
            if isinstance(item.get("content"), str)
        ]
        requirements, scope = local_requirements(
            idea, str(blackboard.get("constraints") or ""), feedback=feedback
        )
        return self._draft(requirements, blackboard, source="local-heuristic", scope=scope)

    @staticmethod
    def _normalize_business_fields(raw: object) -> list[dict]:
        fields = {}
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            kind = item.get("type")
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) or kind not in ("string", "integer", "number", "boolean", "array", "object"):
                continue
            field = {"name": name, "label": str(item.get("label") or name).strip(), "type": kind}
            if isinstance(item.get("required"), bool):
                field["required"] = item["required"]
            if isinstance(item.get("bounds"), dict) and item["bounds"]:
                field["bounds"] = item["bounds"]
            fields.setdefault(name, field)
        return list(fields.values())

    @staticmethod
    def normalize_requirement_details(item: dict) -> dict:
        details = {}
        for key in ("title", "actor"):
            if isinstance(item.get(key), str) and item[key].strip():
                details[key] = item[key].strip()
        verification = str(item.get("verification") or "").strip()
        if verification in ("acceptance", "test", "contract", "manual"):
            details["verification"] = verification
        for key in ("preconditions", "main_flow", "exception_flows"):
            values = specification_texts(item.get(key))
            if values:
                details[key] = values
        for key in ("input_fields", "output_fields"):
            fields = RequirementGateway._normalize_business_fields(item.get(key))
            if fields:
                details[key] = fields
        return details

    @staticmethod
    def _normalize_requirements(raw: object) -> list[dict]:
        if not isinstance(raw, list) or not 2 <= len(raw) <= 8:
            raise AgentExecutionError("大模型返回的 requirements 必须是 2—8 项数组。")
        normalized: list[dict] = []
        seen: set[str] = set()
        for index, item in enumerate(raw, 1):
            if not isinstance(item, dict):
                raise AgentExecutionError(f"大模型需求第 {index} 项不是对象。")
            req_id = str(item.get("req_id") or f"REQ-{index:02d}").strip()
            description = str(item.get("description") or item.get("title") or "").strip()
            acceptance = item.get("acceptance")
            if isinstance(acceptance, str):
                acceptance = [acceptance]
            if req_id in seen or not description or not isinstance(acceptance, list) or not acceptance:
                raise AgentExecutionError(f"大模型需求第 {index} 项缺少唯一编号、描述或验收条件。")
            seen.add(req_id)
            verification = str(item.get("verification") or "acceptance").strip()
            normalized.append({
                "req_id": req_id,
                "description": description,
                "priority": str(item.get("priority") or "Must").title(),
                "acceptance": specification_texts(acceptance),
                "constraints": specification_texts(item.get("constraints")),
                "verification": verification if verification in ("acceptance", "test", "contract", "manual") else "acceptance",
                **RequirementGateway.normalize_requirement_details(item),
            })
        if any(not item["acceptance"] for item in normalized):
            raise AgentExecutionError("大模型需求包含空验收条件。")
        return normalized

    @staticmethod
    def _draft(requirements: list[dict], blackboard: dict, *, source: str, scope: dict) -> dict:
        normalized_scope = {
            key: specification_texts(scope.get(key)) for key in ("goals", "target_users", "out_of_scope", "nonfunctional")
        }
        actors = list(dict.fromkeys(
            item["actor"] for item in requirements
            if isinstance(item.get("actor"), str) and item["actor"].strip()
        ))
        if not normalized_scope["target_users"]:
            normalized_scope["target_users"] = actors
        if not normalized_scope["goals"]:
            idea = str(blackboard.get("idea") or "").strip()
            normalized_scope["goals"] = [f"交付 {idea} 的首版可验收能力" if idea else "交付首版可验收能力"]
        if not normalized_scope["out_of_scope"]:
            normalized_scope["out_of_scope"] = ["未在 goals、requirements 与 constraints 中明确列出的扩展功能"]
        normalized_scope["open_questions"] = specification_texts([
            *specification_texts(blackboard.get("open_questions")),
            *specification_texts(scope.get("open_questions")),
        ])
        deferred = [
            item for item in blackboard["decisions"]
            if item.get("kind") in ("scope_deferred", "conditional_convergence")
        ]
        # 两类决定都把「正式开放前须验证」的事项带入 R1：前者是明确移出首版的能力，
        # 后者是有条件收敛时带条件放行的剩余异议。
        normalized_scope["out_of_scope"] = specification_texts([
            *normalized_scope["out_of_scope"],
            *(item["content"] for item in deferred if item.get("kind") == "scope_deferred"),
        ])
        normalized_scope["open_questions"] = specification_texts([
            *normalized_scope["open_questions"], *(item["verification_needed"] for item in deferred),
        ])
        normalized_requirements = []
        for item in requirements:
            requirement = dict(item)
            if not str(requirement.get("actor") or "").strip() and normalized_scope["target_users"]:
                requirement["actor"] = normalized_scope["target_users"][0]
            if str(requirement.get("verification") or "") not in ("acceptance", "test", "contract", "manual"):
                requirement["verification"] = "acceptance"
            requirement["status"] = "IN_REVIEW"
            normalized_requirements.append(requirement)
        return {
            "version": "R-draft", "status": "IN_REVIEW", "generation_source": source,
            "requirements": normalized_requirements,
            "scope": normalized_scope,
            "open_questions": normalized_scope["open_questions"],
            "decision_refs": [item["decision_id"] for item in blackboard["decisions"]],
        }

    @staticmethod
    def publish(draft: dict, roles: list[str]) -> dict:
        if not isinstance(roles, list) or set(roles) != set(ROLES):
            raise WorkflowError("R1 发布必须由四个 agent 角色分别确认，沉默或 Pending 不算赞同。")
        signoffs = draft.get("signoffs")
        if not isinstance(signoffs, list) or {item.get("role") for item in signoffs if isinstance(item, dict)} != set(ROLES):
            raise WorkflowError("四个角色必须逐一给出 signoff，缺角色不能发布 R1。")
        for item in signoffs:
            if not isinstance(item, dict) or item.get("stance") not in ("Agree", "Conditional"):
                raise WorkflowError("角色表态必须是 Agree 或 Conditional，Disagree 不能发布 R1。")
            if not str(item.get("reason") or "").strip():
                raise WorkflowError("角色表态必须附带理由，空理由不能发布 R1。")
        requirements = draft.get("requirements", [])
        if not requirements or any(not item.get("acceptance") or not item.get("req_id") for item in requirements):
            raise WorkflowError("需求草案缺少编号或验收条件，不能发布 R1。")
        quality = draft.get("spec_quality")
        if isinstance(quality, dict) and not quality.get("passed"):
            failed = ", ".join(str(item) for item in quality.get("failed_checks") or [])
            raise WorkflowError(f"规格质量门未通过：{failed or 'unknown'}。", 422)
        confirmed = [{**item, "status": "CONFIRMED"} for item in requirements]
        generation_source = str(draft.get("generation_source") or "unknown")
        decision_refs = [str(item) for item in (draft.get("decision_refs") or [])]
        accepted_risks = merge_accepted_risks(
            list(draft.get("accepted_risks") or []),
            accepted_risks_from_signoffs([item for item in signoffs if isinstance(item, dict)]),
        )
        # R1 也是内容寻址基线，而不只是一个叫 "R1" 的需求列表。
        # 角色签名放在哈希外：同一需求内容不会因 signoff 列表顺序变化而漂移。
        r1 = {
            "version": "R1",
            "requirements": confirmed,
            "generation_source": generation_source,
            "decision_refs": decision_refs,
            "accepted_risks": accepted_risks,
        }
        if draft.get("scope"):
            r1["scope"] = draft["scope"]
        if isinstance(quality, dict):
            r1["spec_quality"] = quality
        r1_sha256 = r1_content_hash(r1)
        return {
            **r1,
            "r1_id": f"R1-{r1_sha256[:12]}",
            "revision": 1,
            "parent_r1_id": None,
            "sha256": r1_sha256,
            "status": "CONFIRMED",
            "confirmed_by": list(roles),
        }
