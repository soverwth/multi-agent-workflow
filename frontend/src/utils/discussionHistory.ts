import type { ConversationMessage, DiscussionEvent, DiscussionRun, DiscussionScopeDecision, DiscussionSignoff } from '../api/workbenchApi';
import { DISCUSSION_STANCE_LABELS, ROUNDTABLE_ACTION_LABELS, discussionPhaseName } from '../constants/discussion';

const eventTitles: Record<string, string> = {
  RUN_CREATED: '提交项目想法',
  STAGE_STARTED: '开始执行阶段',
  IDEA_FRAMED: '完成需求理解',
  INDEPENDENT_DIVERGENCE_COMPLETED: '四位评审各自提出观点',
  CLAIMS_CLUSTERED: '归类观点',
  ROUND_STARTED: '开始讨论轮次',
  VISUAL_DIFF_RECORDED: '记录发言与异议变化',
  CRITIQUE_COMPLETED: '完成本轮互相质疑',
  SCORECARD_RECORDED: '记录评审评分',
  CONSENSUS_EVALUATED: '评估本轮分歧',
  OBJECTION_GUIDANCE_PREPARED: '架构师给出异议处理建议',
  DISCUSSION_SCOPE_PROPOSED: '提出统一首版方案',
  DISCUSSION_SCOPE_UNAVAILABLE: '首版方案整合未成功',
  DISCUSSION_REVIEW_STOPPED: '统一方案仍有异议',
  DISCUSSION_SCOPE_STOPPED: '暂缓讨论，等待补充或重试',
  BUDGET_STOPPED: '达到本次讨论轮次上限',
  CRITIQUE_LOOP: '进入下一轮异议复核',
  AUTO_DEBATE: '评审自动辩论并记录取舍',
  DISCUSSION_CONVERGED: '结束分歧讨论',
  DISCUSSION_RECONSIDERED: '继续复议异议',
  PROPOSAL_DRAFTED: '形成方案草稿',
  PROPOSAL_REVIEW_EVALUATED: '评审方案',
  PROPOSAL_AUTO_REVISION: '自动修订方案',
  PROPOSAL_REVISION_LOOP: '返回异议复核',
  PROPOSAL_RECONSIDERED: '收到新说明，重新起草方案',
  REVIEW_STOPPED: '方案评审未通过',
  R1_CONSENSUS_REVIEW: '核对四位评审的签核',
  R1_PUBLISHED: '发布需求定稿',
  RUN_BLOCKED: '执行遇到错误',
  DISCUSSION_STAGE_RETRIED: '重试失败阶段',
  RUN_PAUSED: '暂停讨论',
  RUN_RESUMED: '恢复讨论',
  USER_CONTINUED: '用户确认继续推进',
  STAGE_SKIPPED: '按运行模式跳过阶段',
  CLARIFICATION_UPDATED: '需求澄清问答',
  MESSAGES_CONSUMED: '应用用户消息',
  ROUNDTABLE_CALL_ON: '评审应邀发言',
  ROUNDTABLE_FOLLOW_UP: '评审回答追问',
  ROUNDTABLE_DEMAND_EVIDENCE: '评审回应证据请求',
  ROUNDTABLE_DEBATE: '两位评审回应辩论',
  PRD_USER_EDITED: '用户更新需求版本',
  DESIGN_REFINED: '修订设计规格',
  DESIGN_SEMANTIC_REVIEWED: '复审设计规格',
};

export interface DiscussionHistoryLine {
  label: string;
  text: string;
}

export interface DiscussionHistoryEntry {
  id: string;
  title: string;
  time?: string;
  stage?: string;
  round?: number;
  lines: DiscussionHistoryLine[];
  dialogue?: boolean;
  details?: Record<string, unknown>;
  orderAt: number;
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

function add(lines: DiscussionHistoryLine[], label: string, value: unknown) {
  const content = text(value);
  if (content) lines.push({ label, text: content });
}

function addStances(lines: DiscussionHistoryLine[], items: unknown) {
  if (!Array.isArray(items)) return;
  for (const item of items as DiscussionSignoff[]) {
    if (!item?.role || !item.stance) continue;
    const stance = DISCUSSION_STANCE_LABELS[item.stance] ?? item.stance;
    add(lines, item.role, [stance, item.reason].filter(Boolean).join(' · '));
  }
}

function timestamp(value?: string) {
  return (value ? Date.parse(value) : 0) || 0;
}

function eventLines(run: DiscussionRun, event: DiscussionEvent, byMessage: Map<string, ConversationMessage>) {
  const payload = event.payload ?? {};
  const board = run.blackboard;
  const lines: DiscussionHistoryLine[] = [];
  const reason = payload.reason === 'proposal_rejected_3_times' ? '方案多次修订后仍未获得一致意见。' : payload.reason;
  add(lines, '原因', reason);
  add(lines, '错误', payload.message);
  add(lines, '理解结果', payload.problem);
  add(lines, '用户回答', payload.answer);
  add(lines, '方案正文', payload.proposal);
  add(lines, '首版范围', payload.scope);
  if (Array.isArray(payload.questions)) {
    for (const question of payload.questions) add(lines, '澄清问题', question);
  }
  if (event.type === 'RUN_CREATED') {
    add(lines, '用户想法', run.idea);
    add(lines, '约束与目标', run.constraints);
  }
  if (typeof payload.open_count === 'number') add(lines, '开放异议', String(payload.open_count));
  if (Array.isArray(payload.decisions)) {
    for (const decision of payload.decisions as DiscussionScopeDecision[]) {
      add(lines, decision?.disposition === 'defer' ? '首版暂缓' : '拟定做法', decision?.change);
      add(lines, '复核条件', decision?.check);
    }
  }
  if (Array.isArray(payload.suggestions)) {
    for (const suggestion of payload.suggestions) {
      if (!suggestion || typeof suggestion !== 'object') continue;
      add(lines, suggestion.objection_id ?? '异议', suggestion.plain_summary);
      add(lines, '建议', suggestion.proposal);
      add(lines, '待核实', suggestion.check);
    }
  }
  if (event.type === 'VISUAL_DIFF_RECORDED') {
    const change = board?.visual_history?.find((item) => item.change_id === payload.change_id);
    const addedClaims = new Set(change?.added_claims);
    for (const item of change?.after?.claims ?? []) {
      if (addedClaims.has(item.claim_id)) {
        add(lines, item.role, [item.claim, item.reason && `理由 · ${item.reason}`, item.evidence && `证据 · ${item.evidence}`].filter(Boolean).join('\n'));
      }
    }
    const previous = new Map(change?.before?.objections?.map((item) => [item.objection_id, item]));
    for (const item of change?.after?.objections ?? []) {
      const prior = previous.get(item.objection_id);
      if (!prior) {
        add(lines, `${item.raised_by} · 异议 ${item.objection_id}`, [item.content, item.evidence && `依据 · ${item.evidence}`].filter(Boolean).join('\n'));
      } else if (prior.status !== item.status || prior.response !== item.response) {
        add(lines, `${item.objection_id} · 复核结果`, item.response || item.verification_needed || item.content);
      }
    }
    if (change?.action === 'critique_applied') addStances(lines, change.after?.stances);
  }
  if (event.type === 'MESSAGES_CONSUMED') {
    const applied = new Set(Array.isArray(payload.message_ids) ? payload.message_ids : []);
    for (const decision of board?.decisions ?? []) {
      if (decision.source_message_id && applied.has(decision.source_message_id)) {
        add(lines, '写入讨论', decision.response || decision.content);
      }
    }
  }
  if (event.type?.startsWith('ROUNDTABLE_')) {
    if (!payload.message_id || !byMessage.has(payload.message_id)) add(lines, '用户', payload.content);
    for (const response of payload.responses ?? []) {
      add(lines, response.role, response.error ? `回复失败 · ${response.error}` : response.reply);
    }
  }
  addStances(lines, payload.signoffs ?? payload.stances);
  if (event.type === 'R1_PUBLISHED') {
    if (Array.isArray(payload.confirmed_by)) add(lines, '确认角色', payload.confirmed_by.join('、'));
    add(lines, '需求版本', payload.version);
  }
  if (typeof payload.from === 'string' && typeof payload.to === 'string') {
    add(lines, '阶段流转', `${discussionPhaseName(payload.from)} → ${discussionPhaseName(payload.to)}`);
  }
  return lines;
}

export function buildDiscussionHistory(run: DiscussionRun, messages: ConversationMessage[]): DiscussionHistoryEntry[] {
  const ownMessages = messages.filter((message) => message.run_id === run.run_id);
  const byMessage = new Map(ownMessages.map((message) => [message.message_id, message]));
  const dialogueTypes = new Set(['CLARIFICATION_UPDATED', 'VISUAL_DIFF_RECORDED', 'AUTO_DEBATE', 'PROPOSAL_REVIEW_EVALUATED']);
  let previousTime = timestamp(run.created_at);
  const entries: DiscussionHistoryEntry[] = (run.events ?? []).map((event, index) => {
    const payload = event.payload ?? {};
    const kind = event.type ?? '';
    const stage = text(payload.from) || text(payload.stage) || event.after?.stage || event.stage;
    const linkedIds = Array.isArray(payload.message_ids) ? payload.message_ids : [payload.message_id];
    const linkedTime = Math.max(0, ...linkedIds.map((id) => timestamp(byMessage.get(id)?.created_at)));
    // 事件时间只保存到秒。把回复和写入操作排在关联的用户消息之后。
    previousTime = Math.max(previousTime, timestamp(event.time), linkedTime ? linkedTime + 0.5 : 0);
    const lines = eventLines(run, event, byMessage);
    return {
      id: `event-${event.event_id ?? event.sequence ?? index}`,
      title: eventTitles[kind] ?? (kind || '阶段事件'),
      time: event.time, stage, round: event.after?.round, lines,
      dialogue: lines.length > 0 && (dialogueTypes.has(kind) || kind.startsWith('ROUNDTABLE_')),
      details: payload, orderAt: previousTime,
    };
  });
  for (const item of [...ownMessages].reverse()) {
    const lines: DiscussionHistoryLine[] = [{ label: item.kind === 'agent_reply' ? item.role : '用户', text: item.content }];
    add(lines, '发言对象', [item.target_role, item.opponent_role].filter(Boolean).join('、'));
    add(lines, '处理状态', item.consumed_at ? `已应用${item.applied_to ? ` · ${item.applied_to}` : ''}` : item.kind !== 'agent_reply' ? '待应用' : '');
    entries.push({
      id: `message-${item.message_id}`,
      title: item.action ? (ROUNDTABLE_ACTION_LABELS[item.action] ?? '圆桌发言') : item.kind === 'agent_reply' ? '评审发言' : '用户补充',
      time: item.created_at, stage: item.stage ?? undefined, lines, dialogue: true, orderAt: timestamp(item.created_at),
    });
  }
  return entries.sort((left, right) => left.orderAt - right.orderAt);
}
