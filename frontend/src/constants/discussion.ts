/**
 * 讨论阶段一（A—H）的展示常量：从 RoundTableView 拆出，便于复用且不破坏 Fast Refresh。
 */
import type { ConversationMessage, DiscussionRun, RoundtableAction } from '../api/workbenchApi';

export function isAwaitingObjectionReview(run: DiscussionRun | null): boolean {
  return run?.scenario === 'normal' && run.status === 'STOPPED' && run.stage === 'EVALUATE'
    && Boolean(run.blackboard?.objections?.some((item) => item.status === 'open'));
}

export function isAwaitingProposalRevision(run: DiscussionRun | null): boolean {
  return run?.scenario === 'normal' && run.status === 'STOPPED' && run.stage === 'PROPOSAL_REVIEW'
    && !run.blackboard?.r1;
}

export function isAtDiscussionConfirmation(run: DiscussionRun | null): boolean {
  return run?.stage === 'HUMAN_CONFIRMATION' && ['READY', 'WAITING_HUMAN'].includes(run.status);
}

export function latestScopeFailure(run: DiscussionRun | null) {
  if (run?.events?.at(-1)?.type !== 'DISCUSSION_SCOPE_STOPPED') return undefined;
  return [...run.events].reverse().find((event) => event.type === 'DISCUSSION_SCOPE_UNAVAILABLE')?.payload;
}

/** 最近一次整合失败是否属于暂时性故障（连接/模型报错），重试可能成功。 */
export function scopeFailureIsTransient(run: DiscussionRun | null): boolean {
  return latestScopeFailure(run)?.transient === true;
}

/**
 * 与后端 recover 的闸门保持一致：整合被确定性拒绝、已复议过、或暂时性故障超过重试上限时，
 * 必须补充新的首版范围或证据才能继续；暂时性故障可直接重试。
 */
export function canReconsiderDiscussion(run: DiscussionRun | null, messages: ConversationMessage[]): boolean {
  if (!run) return false;
  const proposal = isAwaitingProposalRevision(run);
  if (!proposal && !isAwaitingObjectionReview(run)) return false;
  if (scopeFailureIsTransient(run) && transientScopeRetries(run) <= 2) return true;
  const needsNewContext = proposal || run.events?.some((event) => event.type === 'DISCUSSION_RECONSIDERED'
    && event.payload?.scope_review === true)
    || run.events?.[run.events.length - 1]?.type === 'DISCUSSION_SCOPE_STOPPED';
  if (!needsNewContext) return true;
  const context = new Set(run.blackboard?.user_context ?? []);
  return messages.some((message) => message.run_id === run.run_id && message.kind === 'user' && !message.consumed_at
    && message.content.trim() !== '' && !context.has(message.content.trim()));
}

/** 从最近一次停下往回数，连续因暂时性故障停下的次数。 */
function transientScopeRetries(run: DiscussionRun): number {
  let count = 0;
  const events = run.events ?? [];
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const event = events[index];
    if (event.type === 'DISCUSSION_SCOPE_UNAVAILABLE') {
      if (event.payload?.transient === true) { count += 1; continue; }
      break;
    }
    if (['DISCUSSION_SCOPE_PROPOSED', 'DISCUSSION_CONVERGED', 'DISCUSSION_REVIEW_STOPPED'].includes(event.type ?? '')) break;
  }
  return count;
}

export const DISCUSSION_PHASES = [
  { code: 'A', name: '理解需求' },
  { code: 'B', name: '提出想法' },
  { code: 'C', name: '归类整理' },
  { code: 'D', name: '互相质疑' },
  { code: 'E', name: '收敛分歧' },
  { code: 'F', name: '审阅方案' },
  { code: 'G', name: '确认需求' },
  { code: 'H', name: '细化设计' },
];

export const ROUNDTABLE_ACTION_LABELS: Record<RoundtableAction, string> = {
  call_on: '点名发言',
  follow_up: '追问观点',
  demand_evidence: '要求举证',
  debate: '让两位 Agent 辩论',
};

export const DISCUSSION_STANCE_LABELS: Record<string, string> = {
  Agree: '赞同', Disagree: '反对', Conditional: '有条件赞同', Pending: '待表态',
};

/** 后端 stage 名 → 八阶段代号（STOPPED/COMPLETED 等控制态另行处理） */
const STAGE_TO_PHASE: Record<string, string> = {
  INTAKE: 'A',
  DIVERGE: 'B',
  CLUSTER: 'C',
  CRITIQUE: 'D',
  EVALUATE: 'E',
  PROPOSAL_REVIEW: 'F',
  HUMAN_CONFIRMATION: 'G',
  DESIGN_SPEC: 'H',
};

export function phaseIndexForStage(stage: string | undefined): { current: number; done: number } {
  if (stage === 'COMPLETED') {
    return { current: DISCUSSION_PHASES.length, done: DISCUSSION_PHASES.length };
  }
  const code = STAGE_TO_PHASE[stage ?? ''] ?? 'A';
  const index = DISCUSSION_PHASES.findIndex((item) => item.code === code);
  return { current: index, done: index };
}

export function discussionPhaseName(stage?: string): string {
  if (stage === 'COMPLETED') return '讨论完成';
  return DISCUSSION_PHASES.find((phase) => phase.code === STAGE_TO_PHASE[stage ?? ''])?.name ?? stage ?? '';
}

export const SEATS = [
  { id: 'pm', name: '产品经理', color: 'var(--seat-pm)', hint: '用户价值 · 范围 · 优先级' },
  { id: 'ux', name: '用户研究员', color: 'var(--seat-ux)', hint: '场景 · 可用性' },
  { id: 'arch', name: '技术架构师', color: 'var(--seat-arch)', hint: '边界 · 非功能约束' },
  { id: 'critic', name: '质疑者', color: 'var(--seat-critic)', hint: '风险 · 反例 · 举证' },
];
