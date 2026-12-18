import { useEffect, useRef, useState, type FormEvent } from 'react';
import type { ConversationMessage, DiscussionMessageReceipt, DiscussionMessageRequest, DiscussionRun, RoundtableAction } from '../api/workbenchApi';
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

const EXECUTION_STAGES = new Set([
  'INTAKE', 'DIVERGE', 'CLUSTER', 'CRITIQUE', 'EVALUATE', 'PROPOSAL_REVIEW',
  'HUMAN_CONFIRMATION', 'DESIGN_SPEC', 'COMPLETED',
]);

export function RoundTableView({
  discussion, runId, initialView, readError, messageError, designSpec, chatDraft, onChatDraftChange, messages,
  onSend, onStep, onContinue, automatic, onStopAuto, onApprove, onPause, onRecover, onConfirm, onResume, stepping, stepError, onOpenRequirements, onOpenDiscussion,
}: Props) {
  const [view, setView] = useState(initialView);
  const [draftAction, setAction] = useState<RoundtableAction | null>(null);
  const [target, setTarget] = useState('');
  const [opponent, setOpponent] = useState('');
  const [refId, setRefId] = useState('');
  const [sending, setSending] = useState(false);
  const [receipt, setReceipt] = useState('');
  const [sendError, setSendError] = useState('');
  const logRef = useRef<HTMLDivElement>(null);
  const isExecutionStage = Boolean(discussion && EXECUTION_STAGES.has(discussion.stage));
  const phase = isExecutionStage ? phaseIndexForStage(discussion?.stage) : { current: -1, done: 0 };
  const signoffs = discussion?.blackboard?.signoffs ?? [];
  const claims = discussion?.blackboard?.claims ?? [];
  const objections = discussion?.blackboard?.objections ?? [];
  const reviewScope = discussion?.blackboard?.discussion_scope;
  const scopedIds = new Set(reviewScope?.decisions.flatMap((item) => item.objection_ids));
  const openQuestions = discussion?.blackboard?.open_questions ?? [];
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
    setReceipt('');
    try {
      const queued = await onSend(discussion.run_id, request);
      setReceipt(`已收到，将在下一阶段边界应用。待应用 ${queued.pending_count} 条（${queued.message_id}）。`);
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
              {!stepping && (canResumeCritique ? '恢复评审并继续' : canRetry ? '重试并继续' : proposalReview ? '修订方案并复审' : '让 Agent 拟方案并复议')}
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
        <div className="metric"><span>讨论轮次</span><em>{discussion ? `${discussion.round ?? 0} / ${discussion.max_rounds ?? '—'}` : '—'}</em></div>
        <div className="metric"><span>评审进度</span><em>{signoffs.length} / {SEATS.length}</em></div>
      </div>

      <div className="roundtable">
        <section className="card">
          <div className="card-head">
            <div>
              <h3>讨论圆桌 · 你和四位评审同场</h3>
              <p>指令和插话将在下一阶段边界应用。</p>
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
              <div className="chat-msg system">
                <span className="chat-msg-avatar">系</span>
                <div className="chat-msg-body">讨论尚未开始。到「项目主理人」提交想法后，这里会按阶段显示各角色的观点、异议与表态。</div>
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
                      {message.consumed_at ? (discussion?.blackboard?.r1 && message.applied_to ? `已应用 · ${message.applied_to}` : '已应用于讨论') : '待应用'}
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
            {receipt && <p className="roundtable-receipt" role="status">{receipt}</p>}
            {sendError && <p className="alert error" role="alert">{sendError}</p>}
            {discussion && !canWrite && <p className="composer-hint">可在「过程与对话」查看已保存的发言。</p>}
          </form>
        </section>

        <aside style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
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
              <span className="badge neutral">阶段一终点</span>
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
