import { useEffect, useRef, useState, type FormEvent } from 'react';
import { getDiscussionReadiness } from '../api/workbenchApi';
import type {
  AppendDiscussionPayload,
  CompletionCheck,
  ContinueWithIssuesPayload,
  ConversationMessage,
  DiscussionIssue,
  DiscussionMessageReceipt,
  DiscussionMessageRequest,
  DiscussionRun,
  IssueAction,
  IssueDecision,
  RoundtableAction,
} from '../api/workbenchApi';
import { narrativeForDiscussionStage, narrativeForDiscussionStatus } from '../constants/naturalLanguage';
import {
  canReconsiderDiscussion, DISCUSSION_PHASES, DISCUSSION_STANCE_LABELS, isAtDiscussionConfirmation,
  isAwaitingObjectionReview, isAwaitingProposalRevision, ROUNDTABLE_ACTION_LABELS, SEATS, phaseIndexForStage,
} from '../constants/discussion';
import { DiscussionCheckpoint } from './DiscussionCheckpoint';
import { DiscussionHistory } from './DiscussionHistory';
import { discussionDecision } from '../utils/discussionFlow';

interface Props {
  discussion: DiscussionRun | null;
  runId: string;
  initialView: 'live' | 'history';
  readError: string;
  messageError: string;
  designSpec: Record<string, unknown> | null;
  chatDraft: string;
  onChatDraftChange: (value: string) => void;
  messages: ConversationMessage[];
  onSend: (runId: string, request: DiscussionMessageRequest) => Promise<DiscussionMessageReceipt>;
  onStep: () => void;
  onContinue: () => void;
  automatic: boolean;
  onStopAuto: () => void;
  onApprove: () => void;
  onPause: () => void;
  onRecover: () => void;
  onConfirm: () => void;
  onResume: () => void;
  onContinueWithIssues: (runId: string, payload: ContinueWithIssuesPayload) => Promise<void>;
  onUpdateMaxRounds: (maxRounds: number) => void;
  apiBase: string;
  onAppendDiscussion: (runId: string, payload: AppendDiscussionPayload) => Promise<void>;
  stepping: boolean;
  stepError: string;
  onOpenRequirements: () => void;
  onOpenDiscussion: () => void;
}

const ACTIONS = Object.keys(ROUNDTABLE_ACTION_LABELS) as RoundtableAction[];
const ACTION_PROMPTS: Record<RoundtableAction, string> = {
  call_on: '请补充你的观点。',
  follow_up: '请给出可检验的证据和例子。',
  demand_evidence: '请说明这个判断的证据来源。',
  debate: '请针对当前方案的分歧展开讨论。',
};
const FINISHED = new Set(['COMPLETED', 'STOPPED', 'BLOCKED']);
const ISSUE_STATUS_LABEL: Record<string, string> = {
  pending: '待处理', open: '待处理', in_review: '处理中', responded: '处理中', pending_review: '待复核',
  resolved: '已解决', accepted_risk: '用户接受保留', deferred: '暂缓', rejected: '已解决',
};
const ISSUE_ACTIONS: { value: IssueAction; label: string; hint: string }[] = [
  { value: 'revise', label: '修改方案', hint: '提交具体修改，由原提出角色复核；复核通过才算解决' },
  { value: 'accept', label: '接受保留', hint: '接受这个产品取舍，记录理由、影响范围和后续验收' },
  { value: 'defer', label: '暂不处理', hint: '保留为待办，并说明是否阻断本期' },
];
const STOP_REASON_LABEL: Record<string, string> = {
  ROUND_BUDGET_EXHAUSTED: '达到本批讨论轮数上限',
  NO_PROGRESS: '连续两轮没有实质进展',
  SCOPE_STOPPED: '未能整合出统一首版方案',
  REVIEW_STOPPED: '统一方案仍有异议',
  PROPOSAL_REVISION_LIMIT: '方案修订次数达到上限',
  REVISION_REJECTED: '修改方案未通过复核',
  BLOCKING_ISSUES_REMAIN: '仍有阻断本期的暂不处理问题',
  MODEL_CALL_LIMIT: '模型调用次数达到上限',
  TIME_LIMIT: '讨论耗时达到上限',
  CUMULATIVE_ROUND_LIMIT: '累计讨论轮数达到上限',
};
function isActionableIssue(issue: DiscussionIssue): boolean {
  return ['pending', 'open', 'in_review', 'responded', 'pending_review'].includes(issue.status)
    || (issue.status === 'deferred' && Boolean(issue.blocking));
}

const EXECUTION_STAGES = new Set([
  'INTAKE', 'DIVERGE', 'CLUSTER', 'CRITIQUE', 'EVALUATE', 'PROPOSAL_REVIEW',
  'HUMAN_CONFIRMATION', 'DESIGN_SPEC', 'COMPLETED',
]);

export function RoundTableView({
  discussion, runId, initialView, readError, messageError, designSpec, chatDraft, onChatDraftChange, messages,
  onSend, onStep, onContinue, automatic, onStopAuto, onApprove, onPause, onRecover, onConfirm, onResume, stepping, stepError, onOpenRequirements, onOpenDiscussion,
  onContinueWithIssues, onUpdateMaxRounds, apiBase, onAppendDiscussion,
}: Props) {
  const [view, setView] = useState(initialView);
  const [draftAction, setAction] = useState<RoundtableAction | null>(null);
  const [target, setTarget] = useState('');
  const [opponent, setOpponent] = useState('');
  const [refId, setRefId] = useState('');
  const [sending, setSending] = useState(false);
  const [receipt, setReceipt] = useState('');
  const [sendError, setSendError] = useState('');
  const [issueDrafts, setIssueDrafts] = useState<Record<string, {
    selected: boolean;
    action: IssueAction;
    content: string;
    resolution: string;
    verification: string;
    impact: string;
    reviewer: string;
    blocking: boolean;
  }>>({});
  const [issueError, setIssueError] = useState('');
  const [issueSubmitting, setIssueSubmitting] = useState(false);
  const [readiness, setReadiness] = useState<CompletionCheck | null>(null);
  const [appendReason, setAppendReason] = useState('');
  const [appendRounds, setAppendRounds] = useState(1);
  const [appendError, setAppendError] = useState('');
  const [appendSubmitting, setAppendSubmitting] = useState(false);
  const logRef = useRef<HTMLDivElement>(null);
  const isExecutionStage = Boolean(discussion && EXECUTION_STAGES.has(discussion.stage));
  const phase = isExecutionStage ? phaseIndexForStage(discussion?.stage) : { current: -1, done: 0 };
  const signoffs = discussion?.blackboard?.signoffs ?? [];
  const claims = discussion?.blackboard?.claims ?? [];
  const objections = discussion?.blackboard?.objections ?? [];
  const reviewScope = discussion?.blackboard?.discussion_scope;
  const scopedIds = new Set(reviewScope?.decisions.flatMap((item) => item.objection_ids));
  const openQuestions = discussion?.blackboard?.open_questions ?? [];
  const issues = discussion?.blackboard?.discussion_issues ?? [];
  const openIssues = issues.filter(isActionableIssue);
  const showIssueEditor = Boolean(discussion && discussion.status === 'STOPPED' && issues.length > 0);
  const budget = discussion?.budget;
  const stopReason = budget?.stop_reason || null;
  const stopDetail = budget?.stop_detail || '';
  const completion = readiness ?? discussion?.blackboard?.completion_check ?? null;
  const canEditMaxRounds = Boolean(discussion && !discussion.blackboard?.r1 && discussion.status !== 'RUNNING');
  const requirementCount = discussion?.blackboard?.r1?.requirements.length
    ?? discussion?.blackboard?.requirements_draft?.requirements?.length ?? 0;
  const reviewItems = objections.filter((item) => item.status === 'open' || item.guidance).sort((left, right) => (
    Number(right.status === 'open') - Number(left.status === 'open') || Number(right.severity === 'high') - Number(left.severity === 'high')
  ));
  const proposalReview = isAwaitingProposalRevision(discussion);
  const awaitingReview = isAwaitingObjectionReview(discussion) || proposalReview;
  const canReconsider = canReconsiderDiscussion(discussion, messages);
  const atConfirmPoint = isAtDiscussionConfirmation(discussion);
  const canRetry = discussion?.scenario === 'normal' && discussion.status === 'BLOCKED';
  const canResumeCritique = canRetry && discussion.stage === 'CRITIQUE';
  const decision = discussion && discussionDecision(discussion);
  const canAdvance = discussion?.status === 'READY' && !atConfirmPoint && !decision;
  const active = Boolean(discussion && !FINISHED.has(discussion.status) && discussion.status !== 'WAITING_HUMAN' && !atConfirmPoint);
  const canWrite = active || awaitingReview;
  const action = active ? draftAction : null;
  const allowsReference = action === 'follow_up' || action === 'demand_evidence';
  const reference = allowsReference ? claims.find((claim) => claim.claim_id === refId) : undefined;
  const outgoingText = chatDraft.trim() || (action ? ACTION_PROMPTS[action] : '');
  const canSend = canWrite && Boolean(outgoingText) && (
    !action || (Boolean(target) && (action !== 'debate' || (Boolean(opponent) && opponent !== target)))
  );
  const replies = new Map((discussion?.events ?? []).flatMap((event) => {
    const id = event.payload?.message_id;
    return id && event.payload?.responses?.length ? [[id, event.payload.responses] as const] : [];
  }));
  const contract = (designSpec?.contract ?? {}) as Record<string, unknown>;
  const count = (key: string) => {
    const value = contract[key];
    if (Array.isArray(value)) return value.length;
    return value && typeof value === 'object' ? Object.keys(value).length : 0;
  };
  useEffect(() => {
    const node = logRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [claims.length, objections.length, messages.length, discussion?.events?.length, view]);

  useEffect(() => {
    if (!discussion?.run_id) {
      return undefined;
    }
    const controller = new AbortController();
    void getDiscussionReadiness(apiBase, discussion.run_id, controller.signal)
      .then((data) => { if (!controller.signal.aborted) setReadiness(data.completion_check); })
      .catch(() => { /* 需要时由后端创建任务入口再次校验。 */ });
    return () => controller.abort();
  }, [apiBase, discussion?.run_id, discussion?.status, discussion?.events?.length, discussion?.blackboard?.r1]);

  const draftFor = (issue: DiscussionIssue) => issueDrafts[issue.issue_id] ?? {
    selected: false,
    action: 'revise' as IssueAction,
    content: issue.proposed_change || issue.edited_content || issue.content || '',
    resolution: '',
    verification: issue.verification || '',
    impact: '',
    reviewer: '',
    blocking: false,
  };

  const updateIssueDraft = (
    issueId: string,
    patch: Partial<{
      selected: boolean; action: IssueAction; content: string; resolution: string;
      verification: string; impact: string; reviewer: string; blocking: boolean;
    }>,
  ) => {
    setIssueDrafts((current) => ({
      ...current,
      [issueId]: {
        ...(current[issueId] ?? {
          selected: false, action: 'revise' as IssueAction, content: '', resolution: '',
          verification: '', impact: '', reviewer: '', blocking: false,
        }),
        ...patch,
      },
    }));
  };

  async function submitIssues() {
    if (!discussion || issueSubmitting) return;
    const selected = openIssues
      .map((issue) => ({ issueId: issue.issue_id, version: issue.issue_version, draft: draftFor(issue) }))
      .filter((item) => item.draft.selected);
    if (selected.length === 0) {
      setIssueError('请至少勾选一条要处理的问题。');
      return;
    }
    const payloadIssues: IssueDecision[] = [];
    for (const { issueId, version, draft } of selected) {
      if (draft.action === 'revise') {
        if (!draft.content.trim()) {
          setIssueError(`${issueId} 需要填写具体修改方案。`);
          return;
        }
        payloadIssues.push({
          issue_id: issueId, action: 'revise', content: draft.content.trim(),
          ...(draft.reviewer.trim() ? { reviewer: draft.reviewer.trim() } : {}),
          ...(version ? { expected_version: version } : {}),
        });
      } else if (draft.action === 'accept') {
        if (!draft.resolution.trim()) {
          setIssueError(`${issueId} 需要填写接受保留的理由。`);
          return;
        }
        payloadIssues.push({
          issue_id: issueId, action: 'accept', resolution: draft.resolution.trim(),
          impact: draft.impact.trim(), verification: draft.verification.trim(),
          ...(version ? { expected_version: version } : {}),
        });
      } else {
        if (!draft.resolution.trim()) {
          setIssueError(`${issueId} 需要填写暂不处理的理由。`);
          return;
        }
        payloadIssues.push({
          issue_id: issueId, action: 'defer', resolution: draft.resolution.trim(),
          blocking: draft.blocking,
          ...(draft.verification.trim() ? { verification: draft.verification.trim() } : {}),
          ...(version ? { expected_version: version } : {}),
        });
      }
    }
    setIssueError('');
    setIssueSubmitting(true);
    try {
      await onContinueWithIssues(discussion.run_id, {
        expected_event_id: discussion.events?.at(-1)?.event_id,
        issues: payloadIssues,
      });
      setIssueDrafts({});
    } catch (caught) {
      setIssueError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setIssueSubmitting(false);
    }
  }

  async function submitAppend() {
    if (!discussion || appendSubmitting) return;
    if (!appendReason.trim()) {
      setAppendError('请填写追加讨论的理由。');
      return;
    }
    setAppendError('');
    setAppendSubmitting(true);
    try {
      await onAppendDiscussion(discussion.run_id, {
        expected_event_id: discussion.events?.at(-1)?.event_id,
        rounds: appendRounds,
        reason: appendReason.trim(),
      });
      setAppendReason('');
    } catch (caught) {
      setAppendError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setAppendSubmitting(false);
    }
  }

  const nextStep = !discussion
    ? {
        title: '还没有讨论项目',
        body: '先到「项目主理人」提交一个想法，四位评审会在这里展开讨论。',
        cta: '去提交想法',
        action: onOpenDiscussion,
      }
    : discussion.blackboard?.r1
      ? {
          title: '需求文档已生成',
          body: '可以查看当前需求版本，或由此生成任务计划。',
          cta: '查看需求与方案',
          action: onOpenRequirements,
        }
      : discussion.stage === 'HUMAN_CONFIRMATION'
        ? {
            title: '评审准备就绪',
            body: '四位评审已经就位，去「项目主理人」点击「评审达成一致」，即可生成需求定稿。',
            cta: '去项目主理人',
            action: onOpenDiscussion,
          }
        : active ? {
            title: '讨论进行中',
            body: '可以在下方补充想法，也可以回到「项目主理人」连续推进讨论。',
            cta: '去项目主理人',
            action: onOpenDiscussion,
          } : null;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!discussion || !canSend || sending) return;
    const content = outgoingText;
    const request: DiscussionMessageRequest = action ? {
      action, text: content, target_role: target,
      ...(action === 'debate' ? { opponent_role: opponent } : {}),
      ...(reference ? { ref_id: reference.claim_id } : {}),
    } : { text: content };
    setSending(true);
    setSendError('');
    try {
      setReceipt('');
      const queued = await onSend(discussion.run_id, request);
      setReceipt(`已收到，将在下一阶段边界应用。待应用 ${queued.pending_count} 条。`);
    } catch (caught) {
      setSendError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setSending(false);
    }
  }

  return (
    <>
      <div className="page-head">
        <div className="page-head-text">
          <h2>需求讨论</h2>
          {discussion && view === 'live' && <p>{discussion.idea}</p>}
        </div>
        <div className="page-head-actions">
          <span className={`badge ${discussion ? 'info' : 'neutral'}`} title={discussion?.run_id}>
            <i />
            {discussion ? narrativeForDiscussionStatus(discussion.status) : '尚未创建讨论运行'}
          </span>
          {view === 'live' && automatic && (
            <button type="button" className="btn" onClick={onStopAuto}>暂停自动推进</button>
          )}
          {view === 'live' && canAdvance && !automatic && (
            <>
              <button type="button" className="btn" disabled={stepping || sending} onClick={onStep}>推进一阶段</button>
              <button type="button" className="btn primary" disabled={stepping || sending} onClick={onContinue}>
                自动推进
              </button>
            </>
          )}
          {view === 'live' && (canReconsider || canRetry) && (
            <button type="button" className="btn primary" disabled={stepping} onClick={onRecover}>
              {stepping && '处理中…'}
              {!stepping && (canResumeCritique ? '恢复评审并继续' : canRetry ? '重试并继续' : proposalReview ? '修订方案并复审' : '让智能体拟方案并复议')}
            </button>
          )}
          {view === 'live' && atConfirmPoint && <button type="button" className="btn primary" disabled={stepping} onClick={onConfirm}>发起评审确认</button>}
          {view === 'live' && discussion?.status === 'PAUSED' && <button type="button" className="btn primary" disabled={stepping} onClick={onResume}>恢复讨论</button>}
          <button type="button" className="btn" onClick={onOpenRequirements}>查看需求与方案 →</button>
        </div>
      </div>

      {discussion && (
        <div className="btn-row discussion-view-switch" role="group" aria-label="讨论视图">
          <button type="button" className={`btn${view === 'live' ? ' primary' : ''}`} aria-pressed={view === 'live'} onClick={() => setView('live')}>当前进度与待办</button>
          <button type="button" className={`btn${view === 'history' ? ' primary' : ''}`} aria-pressed={view === 'history'} onClick={() => setView('history')}>过程与对话</button>
        </div>
      )}
      {readError && <p className="alert error" role="alert">讨论进度读取失败。{readError}</p>}
      {messageError && <p className="alert error" role="alert">对话读取失败。{messageError}</p>}
      {stepError && <p className="alert error" role="alert">{stepError}</p>}
      {!discussion && runId && !readError && <p className="empty-state" role="status">正在加载讨论记录…</p>}
      {!discussion && !runId && (
        <div className="roundtable-guide">
          <p>到「项目主理人」提交想法后，四位评审会在这里展开讨论。</p>
          <button type="button" className="btn" onClick={onOpenDiscussion}>去提交想法</button>
        </div>
      )}
      {discussion && view === 'history' && <DiscussionHistory run={discussion} messages={messages} />}
      {view === 'live' && <>
      {discussion && (
        <DiscussionCheckpoint
          run={discussion}
          messages={messages}
          busy={stepping}
          automatic={automatic}
          onApprove={onApprove}
          onOpenRequirements={onOpenRequirements}
          onPause={onPause}
          sending={sending}
          canReconsider={canReconsider}
          onSend={(text) => onSend(discussion.run_id, { text })}
        />
      )}
      <div className="phase-rail" aria-label="讨论八阶段进度">
        {DISCUSSION_PHASES.map((item, index) => {
          const state = index < phase.done ? 'done' : index === phase.current && phase.current < DISCUSSION_PHASES.length ? 'active' : '';
          return (
            <div className="phase-rail-wrap" key={item.code} style={{ display: 'contents' }}>
              <div className={`phase-rail-step ${state}`}>
                <i>{item.code}</i>
                <b>{item.name}</b>
              </div>
              {index < DISCUSSION_PHASES.length - 1 && <span className="phase-rail-line" aria-hidden="true" />}
            </div>
          );
        })}
      </div>

      <div className="metrics three">
        <div className="metric"><span>当前阶段</span><strong>{discussion ? narrativeForDiscussionStage(discussion.stage) : '—'}</strong></div>
        <div className="metric">
          <span>讨论轮次</span>
          <em>{discussion ? `${discussion.round ?? 0} / ${discussion.max_rounds ?? '—'}` : '—'}</em>
          {canEditMaxRounds && discussion && (
            <label className="max-rounds-control">
              轮数上限
              <select
                aria-label="调整讨论轮数上限"
                value={discussion.max_rounds ?? 2}
                disabled={stepping || issueSubmitting}
                onChange={(event) => onUpdateMaxRounds(Number(event.target.value))}
              >
                {[1, 2, 3, 4, 5].map((value) => (
                  <option key={value} value={value}>{value} 轮</option>
                ))}
              </select>
            </label>
          )}
        </div>
        <div className="metric"><span>评审进度</span><em>{signoffs.length} / {SEATS.length}</em></div>
      </div>

      {nextStep && discussion?.blackboard?.r1 && <div className="roundtable-guide">
        <div>
          <strong>{nextStep.title}</strong>
          <p>{nextStep.body}</p>
        </div>
        <button type="button" className="btn" onClick={nextStep.action}>{nextStep.cta}</button>
      </div>}

      {discussion?.status === 'STOPPED' && stopReason && (
        <p className="alert blocked">
          停止原因：{STOP_REASON_LABEL[stopReason] ?? stopReason}
          {stopDetail ? ` —— ${stopDetail}` : ''}
        </p>
      )}
      {showIssueEditor && discussion && (
        <section className="card issue-list-card" aria-label="讨论问题清单">
          <div className="card-head">
            <div>
              <h3>讨论问题清单（{openIssues.length} 项待处理 / 共 {issues.length} 项）</h3>
              <p>
                讨论已在第 {discussion.round ?? 0} / {discussion.max_rounds ?? '—'} 轮停止。勾选要处理的问题，
                选择“修改方案 / 接受保留 / 暂不处理”，填写内容后继续；未勾选的问题保持开放并带入下一轮。
              </p>
            </div>
          </div>
          {issueError && <p className="alert error" role="alert">{issueError}</p>}
          <div className="issue-list">
            {issues.map((issue) => {
              const actionable = isActionableIssue(issue);
              const draft = actionable ? draftFor(issue) : null;
              const statusLabel = ISSUE_STATUS_LABEL[issue.status] ?? issue.status;
              const closed = !actionable;
              const review = issue.last_review;
              return (
                <article className={`issue-item ${closed ? 'closed' : ''}`} key={issue.issue_id}>
                  <div className="issue-item-head">
                    {actionable && draft ? (
                      <label>
                        <input
                          type="checkbox"
                          checked={draft.selected}
                          disabled={issueSubmitting}
                          onChange={(event) => updateIssueDraft(issue.issue_id, { selected: event.target.checked })}
                        />
                        <strong> {issue.issue_id}</strong>
                      </label>
                    ) : (
                      <strong>{issue.issue_id}</strong>
                    )}
                    <span className={`badge ${closed ? 'ready' : issue.severity === 'high' ? 'real offline' : 'local'}`}>
                      {statusLabel}{issue.severity === 'high' && !closed ? ' · 高影响' : ''}
                    </span>
                    {issue.blocking && <span className="badge real offline">阻断本期</span>}
                    {issue.raised_by && <span className="muted">{issue.raised_by}</span>}
                    {typeof issue.round === 'number' && <span className="muted">第 {issue.round} 轮</span>}
                    {(issue.rounds_seen?.length ?? 0) > 1 && (
                      <span className="muted">重复提出于第 {issue.rounds_seen?.join('、')} 轮</span>
                    )}
                  </div>
                  <p>{issue.content}</p>
                  {issue.guidance && actionable && (
                    <p className="muted">
                      建议：{issue.guidance.proposal || issue.guidance.plain_summary}
                      {issue.guidance.check ? `；上线前核实：${issue.guidance.check}` : ''}
                    </p>
                  )}
                  {(issue.evidence_history?.length ?? 0) > 1 && (
                    <details>
                      <summary>各轮证据（{issue.evidence_history?.length}）</summary>
                      <ul className="plain-list">
                        {issue.evidence_history?.map((item, index) => (
                          <li key={index}>第 {item.round ?? '?'} 轮：{item.evidence}</li>
                        ))}
                      </ul>
                    </details>
                  )}
                  {review && (
                    <p className={review.decision === 'approved' ? 'muted' : 'alert error'}>
                      复核（{review.reviewer}{review.reviewer_substituted ? ' · 替代复核' : ''}）：
                      {review.decision === 'approved' ? '通过' : '未通过'} —— {review.reason}
                      {review.review_source === 'local-rule' ? '（本地规则复核）' : ''}
                    </p>
                  )}
                  {issue.review_reason && !review && <p className="muted">复核未通过原因：{issue.review_reason}</p>}
                  {issue.verification && actionable && <p className="muted">待验证：{issue.verification}</p>}
                  {issue.resolution && <p className="muted">处置：{issue.resolution}</p>}
                  {issue.impact && <p className="muted">影响范围：{issue.impact}</p>}
                  {!actionable && issue.blocking && <p className="muted">暂不处理但阻断本期，需处理后才能进入开发。</p>}
                  {actionable && draft?.selected && (
                    <div className="issue-editor">
                      <label>
                        处理方式
                        <select
                          aria-label={`${issue.issue_id} 处理方式`}
                          value={draft.action}
                          disabled={issueSubmitting}
                          onChange={(event) => updateIssueDraft(issue.issue_id, { action: event.target.value as IssueAction })}
                        >
                          {ISSUE_ACTIONS.map((item) => (
                            <option key={item.value} value={item.value}>{item.label}</option>
                          ))}
                        </select>
                      </label>
                      <p className="muted">{ISSUE_ACTIONS.find((item) => item.value === draft.action)?.hint}</p>
                      {draft.action === 'revise' ? (
                        <>
                          <label>
                            修改方案（提交给原提出角色重新复核）
                            <textarea
                              rows={3}
                              value={draft.content}
                              disabled={issueSubmitting}
                              placeholder="说明具体改为什么口径、如何满足验收；只写“同意”不会通过复核。"
                              onChange={(event) => updateIssueDraft(issue.issue_id, { content: event.target.value })}
                            />
                          </label>
                          <label>
                            复核角色（可选，默认原提出角色 {issue.raised_by || '产品经理'}）
                            <input
                              value={draft.reviewer}
                              disabled={issueSubmitting}
                              onChange={(event) => updateIssueDraft(issue.issue_id, { reviewer: event.target.value })}
                            />
                          </label>
                        </>
                      ) : draft.action === 'accept' ? (
                        <>
                          <label>
                            接受保留的理由
                            <textarea
                              rows={2}
                              value={draft.resolution}
                              disabled={issueSubmitting}
                              placeholder="例如：团队确认首期接受该取舍"
                              onChange={(event) => updateIssueDraft(issue.issue_id, { resolution: event.target.value })}
                            />
                          </label>
                          <label>
                            影响范围（可选）
                            <input
                              value={draft.impact}
                              disabled={issueSubmitting}
                              onChange={(event) => updateIssueDraft(issue.issue_id, { impact: event.target.value })}
                            />
                          </label>
                          <label>
                            后续验收 / 上线前核实（可选）
                            <input
                              value={draft.verification}
                              disabled={issueSubmitting}
                              onChange={(event) => updateIssueDraft(issue.issue_id, { verification: event.target.value })}
                            />
                          </label>
                        </>
                      ) : (
                        <>
                          <label>
                            暂不处理的理由
                            <textarea
                              rows={2}
                              value={draft.resolution}
                              disabled={issueSubmitting}
                              placeholder="例如：首期先按演示口径，后续版本处理"
                              onChange={(event) => updateIssueDraft(issue.issue_id, { resolution: event.target.value })}
                            />
                          </label>
                          <label className="issue-checkbox">
                            <input
                              type="checkbox"
                              checked={draft.blocking}
                              disabled={issueSubmitting}
                              onChange={(event) => updateIssueDraft(issue.issue_id, { blocking: event.target.checked })}
                            />
                            阻断本期（不解决不能进入开发）
                          </label>
                          <label>
                            上线前核实（可选）
                            <input
                              value={draft.verification}
                              disabled={issueSubmitting}
                              onChange={(event) => updateIssueDraft(issue.issue_id, { verification: event.target.value })}
                            />
                          </label>
                        </>
                      )}
                    </div>
                  )}
                  {(issue.history?.length ?? 0) > 0 && (
                    <details>
                      <summary>处置历史（{issue.history?.length}）</summary>
                      <ul className="plain-list">
                        {issue.history?.map((item, index) => (
                          <li key={index}>
                            {item.at} · {item.by} · {item.action_label || item.action}：{item.from_status} → {item.to_status}
                            {item.reason ? `；${item.reason}` : ''}
                          </li>
                        ))}
                      </ul>
                    </details>
                  )}
                </article>
              );
            })}
          </div>
          <div className="btn-row">
            <button
              type="button"
              className="btn primary"
              disabled={issueSubmitting || stepping || openIssues.length === 0}
              onClick={() => void submitIssues()}
            >
              {issueSubmitting ? '正在处理…' : '提交所选处置并继续讨论'}
            </button>
          </div>
        </section>
      )}
      <div className="roundtable">
        <section className="card">
          <div className="card-head">
            <div>
              <h3>讨论圆桌 · 你和四位评审同场</h3>
            </div>
          </div>

          <div className="roundtable-seats" aria-label="圆桌席位">
            {SEATS.map((seat) => {
              const stance = signoffs.find((item) => item.role === seat.name);
              const stanceKey = stance?.stance ?? '未表态';
              const stanceClass = !stance ? 'pending' : stance.stance === 'Agree' ? 'agree' : stance.stance === 'Disagree' ? 'disagree' : 'conditional';
              return (
                <div className="seat" key={seat.id} title={seat.hint}>
                  <span className="seat-avatar" style={{ background: seat.color }}>{seat.name.slice(0, 1)}</span>
                  <b>{seat.name}</b>
                  <span className={`badge ${stanceClass === 'agree' ? 'ready' : stanceClass === 'disagree' ? 'real offline' : stanceClass === 'conditional' ? 'local' : 'neutral'}`}>
                    {DISCUSSION_STANCE_LABELS[stanceKey] ?? stanceKey}
                  </span>
                </div>
              );
            })}
          </div>

          <div className="chat-log" aria-label="讨论记录" ref={logRef}>
            {claims.length === 0 && messages.length === 0 && (
              <div className="chat-empty">
                <strong>讨论尚未开始</strong>
                <span>到「项目主理人」提交想法后，这里会按阶段显示各角色的观点、异议与表态。</span>
              </div>
            )}
            {claims.slice(-6).map((claim) => {
              const seat = SEATS.find((item) => item.name === claim.role);
              return (
                <div className="chat-msg" key={claim.claim_id}>
                  <span className="chat-msg-avatar" style={{ background: seat?.color }}>{claim.role.slice(0, 1)}</span>
                  <div className="chat-msg-body">
                    <b>{claim.role}</b>
                    {claim.claim}
                    {claim.reason ? <div className="muted">理由：{claim.reason}</div> : null}
                    {claim.round ? <time>第 {claim.round} 轮</time> : null}
                  </div>
                </div>
              );
            })}
            {objections.slice(-3).map((item) => (
              <div className="chat-msg" key={item.objection_id}>
                <span className="chat-msg-avatar chat-critic-avatar">质</span>
                <div className="chat-msg-body">
                  <b>异议 · {item.raised_by}</b>
                  {item.content}
                  {item.response ? <div className="muted">回应：{item.response}</div> : null}
                </div>
              </div>
            ))}
            {[...messages].reverse().map((message) => (
              <div key={message.message_id}>
                <div className="chat-msg">
                  <span className="chat-msg-avatar chat-user-avatar" aria-hidden="true">用</span>
                  <div className="chat-msg-body">
                    <b>{message.kind === 'agent_reply' ? message.role : `用户 · ${message.action && (message.action !== 'follow_up' || message.target_role) ? ROUNDTABLE_ACTION_LABELS[message.action] : '插话'}`}</b>
                    {message.target_role && <div className="muted">{message.target_role}{message.opponent_role ? ` ↔ ${message.opponent_role}` : ''}{message.ref_id ? ` · ${message.ref_id}` : ''}</div>}
                    <div>{message.content}</div>
                    <span className={`badge ${message.consumed_at ? 'ready' : 'local'}`}>
                      {message.consumed_at ? (message.applied_to ? `已应用 · ${message.applied_to}` : '已应用') : '待应用'}
                    </span>
                  </div>
                </div>
                {replies.get(message.message_id)?.map((reply) => (
                  <div className="chat-msg" key={reply.role}>
                    <span className="chat-msg-avatar" style={{ background: SEATS.find((seat) => seat.name === reply.role)?.color }} aria-hidden="true">
                      {reply.role.slice(0, 1)}
                    </span>
                    <div className="chat-msg-body">
                      <b>{reply.role}{reply.generation_source === 'local-offline-fallback' ? ' · 本地规则' : ''}</b>
                      <div>{reply.error ? `回复失败：${reply.error}` : reply.reply}</div>
                    </div>
                  </div>
                ))}
              </div>
            ))}
          </div>

          <form className="roundtable-composer" onSubmit={(event) => void submit(event)}>
            <div className="chat-tools" role="group" aria-label="圆桌操作">
              <button type="button" className={`btn sm${!action ? ' primary' : ''}`} aria-pressed={!action}
                disabled={!canWrite || sending} onClick={() => setAction(null)}>插话</button>
              {ACTIONS.map((item) => (
                <button key={item} type="button" className={`btn sm${action === item ? ' primary' : ''}`}
                  disabled={!active || sending} aria-pressed={action === item} onClick={() => setAction(item)}>
                  {ROUNDTABLE_ACTION_LABELS[item]}
                </button>
              ))}
            </div>
            {action && (
              <div className="roundtable-targets">
                <label>目标角色
                  <select value={target} disabled={!active || sending} onChange={(event) => setTarget(event.target.value)}>
                    <option value="">选择角色</option>
                    {SEATS.map((seat) => <option key={seat.id}>{seat.name}</option>)}
                  </select>
                </label>
                {action === 'debate' && (
                  <label>另一位角色
                    <select value={opponent} disabled={!active || sending} onChange={(event) => setOpponent(event.target.value)}>
                      <option value="">选择另一位角色</option>
                      {SEATS.map((seat) => <option key={seat.id} disabled={seat.name === target}>{seat.name}</option>)}
                    </select>
                  </label>
                )}
                {allowsReference && claims.length > 0 && (
                  <label>引用观点
                    <select value={reference?.claim_id ?? ''} disabled={!active || sending} onChange={(event) => {
                      const id = event.target.value;
                      setRefId(id);
                      const claim = claims.find((item) => item.claim_id === id);
                      if (claim) setTarget(claim.role);
                    }}>
                      <option value="">不指定观点</option>
                      {claims.map((claim) => (
                        <option key={claim.claim_id} value={claim.claim_id}>{claim.claim_id} · {claim.role}</option>
                      ))}
                    </select>
                  </label>
                )}
              </div>
            )}
            <div className="chat-input">
              <textarea aria-label="圆桌插话" placeholder={action ? ACTION_PROMPTS[action] : awaitingReview ? '补充首版范围或已有证据' : '输入问题或补充'} value={chatDraft}
                onChange={(event) => onChatDraftChange(event.target.value)} disabled={!canWrite || sending} rows={2} />
              <button type="submit" className="btn primary" disabled={!canSend || sending}>{sending ? '发送中…' : '发送'}</button>
            </div>
            {receipt && messages.some(m => !m.consumed_at) && <p className="roundtable-receipt" role="status">{receipt}</p>}
            {sendError && <p className="alert error" role="alert">{sendError}</p>}
            {discussion && !canWrite && <p className="composer-hint">可在「过程与对话」查看已保存的发言。</p>}
          </form>
        </section>

        <aside style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {discussion && (
            <section className="card card-pad budget-card" aria-label="讨论预算与批次">
              <details open={discussion.status === 'STOPPED' && !discussion.blackboard?.r1}>
                <summary className="budget-summary">
                  <span className="budget-summary-title">讨论进度</span>
                  <span className="muted">
                    轮次 {budget?.batch_rounds_used ?? 0}/{budget?.batch_round_limit ?? discussion.max_rounds ?? '—'}
                    {' · '}累计 {budget?.cumulative_rounds_used ?? discussion.round ?? 0}/{budget?.cumulative_round_limit ?? '—'}
                  </span>
                </summary>
                <dl className="kv budget-kv">
                  <dt>当前批次</dt>
                  <dd>
                    第 {budget?.batch_index ?? 1} 批，{budget?.batch_rounds_used ?? 0} / {budget?.batch_round_limit ?? discussion.max_rounds ?? '—'} 轮
                  </dd>
                  <dt>累计轮次</dt>
                  <dd>{budget?.cumulative_rounds_used ?? discussion.round ?? 0} / {budget?.cumulative_round_limit ?? '—'}</dd>
                  <dt>方案修订</dt>
                  <dd>{budget?.proposal_revisions_used ?? 0} / {budget?.proposal_revision_limit ?? 3}</dd>
                  <dt>模型调用</dt>
                  <dd>{budget?.model_calls_used ?? '—'} / {budget?.model_call_limit ?? '—'}</dd>
                  <dt>耗时</dt>
                  <dd>{budget?.elapsed_seconds ?? 0} 秒 / {budget?.time_limit_seconds ? `${budget.time_limit_seconds} 秒` : '不限'}</dd>
                  <dt>停止原因</dt>
                  <dd>{stopReason ? (STOP_REASON_LABEL[stopReason] ?? stopReason) : '未停止'}</dd>
                </dl>
                {(budget?.appends?.length ?? 0) > 0 && (
                  <details>
                    <summary>追加批次记录（{budget?.appends?.length}）</summary>
                    <ul className="plain-list">
                      {budget?.appends?.map((item, index) => (
                        <li key={index}>
                          第 {item.batch_index} 批：追加 {item.rounds} 轮（上限变为 {item.new_max_rounds}），
                          原因：{item.reason}，追加时已用累计 {item.cumulative_rounds_used} 轮
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
                {discussion.status === 'STOPPED' && !discussion.blackboard?.r1 && (
                  <div className="append-box">
                    <div className="issue-item-head">
                      <strong>追加讨论批次</strong>
                      <span className="muted">
                        已用累计 {budget?.cumulative_rounds_used ?? discussion.round ?? 0} / {budget?.cumulative_round_limit ?? '—'} 轮
                        {budget ? `，还可追加 ${Math.max(0, (budget.cumulative_round_limit ?? 0) - (budget.cumulative_rounds_used ?? 0))} 轮` : ''}
                      </span>
                    </div>
                    <div className="append-row">
                      <label>
                        追加轮数
                        <select
                          value={appendRounds}
                          disabled={appendSubmitting}
                          onChange={(event) => setAppendRounds(Number(event.target.value))}
                        >
                          {[1, 2, 3, 4, 5].map((value) => (
                            <option key={value} value={value} disabled={Boolean(budget) && (budget?.cumulative_rounds_used ?? 0) + value > (budget?.cumulative_round_limit ?? 0)}>
                              {value} 轮
                            </option>
                          ))}
                        </select>
                      </label>
                      <label>
                        追加理由
                        <textarea
                          rows={2}
                          value={appendReason}
                          disabled={appendSubmitting}
                          placeholder="说明新增了什么证据或范围变化"
                          onChange={(event) => setAppendReason(event.target.value)}
                        />
                      </label>
                      <button
                        type="button"
                        className="btn primary"
                        disabled={appendSubmitting || stepping}
                        onClick={() => void submitAppend()}
                      >
                        {appendSubmitting ? '正在追加…' : '追加并继续'}
                      </button>
                    </div>
                    {appendError && <p className="alert error" role="alert">{appendError}</p>}
                  </div>
                )}
              </details>
            </section>
          )}
          {completion && (
            <section className="card card-pad completion-card" aria-label="进入开发检查">
              <div className="card-head" style={{ marginBottom: 8 }}>
                <h3>进入开发检查</h3>
                <span className={`badge ${completion.ready ? 'ready' : 'local'}`}>
                  {completion.ready ? '满足进入条件' : `${completion.blockers?.length ?? 0} 项待处理`}
                </span>
              </div>
              {!completion.ready && (completion.blockers?.length ?? 0) > 0 && (
                <ul className="plain-list">
                  {completion.blockers?.map((item, index) => <li key={index}>{item.message}</li>)}
                </ul>
              )}
              {completion.ready && <p className="muted">核心需求与阻断项检查通过，可进入开发。</p>}
              {((completion.accepted_items?.length ?? 0) > 0 || (completion.deferred_items?.length ?? 0) > 0) && (
                <p className="muted">
                  用户接受保留 {completion.accepted_items?.length ?? 0} 项 · 暂缓待办 {completion.deferred_items?.length ?? 0} 项
                </p>
              )}
            </section>
          )}
          {reviewItems.length > 0 && (
            <section className="card card-pad" aria-label="异议处理">
              <div className="card-head">
                <div>
                  <h3>异议处理</h3>
                  <p>架构师拟方案，提出异议的角色负责复核。你可以补充想要的功能和使用范围。</p>
                </div>
              </div>
              <div className="objection-guidance-list">
                {reviewScope && (
                  <article className="objection-guidance" aria-label="统一首版方案">
                    <strong>统一首版方案</strong>
                    <p>{reviewScope.scope}</p>
                    <ul className="plain-list">
                      {reviewScope.decisions.map((item) => (
                        <li key={item.objection_ids.join(',')}>
                          <b>{item.disposition === 'defer' ? '首版暂缓' : '拟定做法'}</b> {item.change}
                          <div className="muted">{item.check}</div>
                        </li>
                      ))}
                    </ul>
                  </article>
                )}
                {reviewItems.map((item) => (
                  <article className="objection-guidance" key={item.objection_id}>
                    <div className="objection-guidance-heading">
                      <strong>{item.raised_by}</strong>
                      <span className={`badge ${item.status === 'open' ? 'local' : 'ready'}`}>
                        {item.status === 'deferred'
                          ? '带条件放行 · 待验证'
                          : item.verification_needed
                            ? '暂缓 · 待验证'
                            : item.status === 'open'
                              ? (item.severity === 'high' ? '高影响 · 待复核' : '待复核')
                              : '已复核'}
                      </span>
                    </div>
                    {item.guidance ? (
                      <>
                        <p>{item.guidance.plain_summary}</p>
                        {!scopedIds.has(item.objection_id) && !item.verification_needed && <dl>
                          <dt>{item.guidance.generation_source === 'llm' ? '架构师建议' : '本地参考建议'}</dt><dd>{item.guidance.proposal}</dd>
                          <dt>上线前要核实</dt><dd>{item.guidance.check}</dd>
                        </dl>}
                        <details><summary>查看原异议</summary><p>{item.content}</p></details>
                      </>
                    ) : <p>{item.content}</p>}
                    {item.response && <p className="muted">{item.response}</p>}
                    {item.verification_needed && <p className="muted">{item.verification_needed}</p>}
                  </article>
                ))}
              </div>
            </section>
          )}
          <section className="card card-pad">
            <div className="card-head" style={{ marginBottom: 8 }}>
              <h3>讨论概况</h3>
            </div>
            <dl className="kv">
              <dt>独立观点</dt><dd>{claims.length} 条</dd>
              <dt>不同意见 / 已回应</dt><dd>{objections.length} / {objections.filter((item) => item.response).length}</dd>
              <dt>待定问题</dt><dd>{openQuestions.length} 个</dd>
            </dl>
          </section>

          <section className="card card-pad">
            <div className="card-head" style={{ marginBottom: 8 }}>
              <h3>规格完成度</h3>
              <span className="badge neutral">设计阶段</span>
            </div>
            <dl className="kv">
              <dt>需求条目</dt><dd>{requirementCount} 条</dd>
              <dt>功能 / 出错提示</dt><dd>{designSpec ? `${count('operations')} 项 / ${count('errors')} 项` : '待补全'}</dd>
              <dt>输入规则 / 数据结构</dt><dd>{designSpec ? `${count('field_bounds')} 项 / ${count('data_model')} 项` : '待补全'}</dd>
              <dt>返回内容 / 其他要求</dt><dd>{designSpec ? `${count('response_envelope')} 块 / ${count('nonfunctional')} 项` : '待补全'}</dd>
            </dl>
          </section>
        </aside>
      </div>
      </>}
    </>
  );
}
