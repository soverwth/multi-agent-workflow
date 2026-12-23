import { useId, useState, type FormEvent } from 'react';
import { discussionDecision } from '../utils/discussionFlow';
import type { ConversationMessage, DiscussionObjection, DiscussionRun, DiscussionScopeDecision } from '../api/workbenchApi';
import {
  discussionPhaseName, isAtDiscussionConfirmation, isAwaitingObjectionReview, isAwaitingProposalRevision, latestScopeFailure,
} from '../constants/discussion';

interface FeedbackOption {
  label: string;
  proposal: string;
  check: string;
}

function FeedbackForm({ topic, prompt, options = [], latest, onSend }: {
  topic: string;
  prompt: string;
  options?: FeedbackOption[];
  latest?: ConversationMessage;
  onSend: (text: string) => Promise<unknown>;
}) {
  const groupName = useId();
  const [choice, setChoice] = useState<string | null>(null);
  const [answer, setAnswer] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  // 轮询时方案顺序可能改变，按原文保留选择，不能用数组下标替用户改选。
  const option = choice ? options.find((item) => item.proposal === choice) : undefined;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sending || (!answer.trim() && !option)) return;
    const parts = [topic];
    if (option) parts.push(`希望评审复核的做法：${option.label}`, option.proposal);
    if (answer.trim()) parts.push(`我的补充：${answer.trim()}`);
    setSending(true);
    setError('');
    try {
      await onSend(parts.join('\n'));
      setAnswer('');
      setChoice(null);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setSending(false);
    }
  }

  return (
    <form className="discussion-feedback" onSubmit={(event) => void submit(event)}>
      {options.length > 0 && (
        <fieldset disabled={sending}>
          <legend>希望评审优先复核的做法</legend>
          {options.map((item) => (
            <label className="discussion-option" key={item.label}>
              <input type="radio" name={groupName} checked={option === item} onChange={() => setChoice(item.proposal)} />
              <span>
                <strong>{item.label}</strong>
                <span>{item.proposal}</span>
                {item.check && <small>复核条件 · {item.check}</small>}
              </span>
            </label>
          ))}
          <label className="discussion-option">
            <input type="radio" name={groupName} checked={choice === ''} onChange={() => setChoice('')} />
            <span>填写自己的做法或补充依据</span>
          </label>
        </fieldset>
      )}
      <label className="field">
        <span>{prompt}{option ? '（可选）' : ''}</span>
        <textarea rows={2} value={answer} disabled={sending} placeholder={option ? '可补充选择这个方案的原因' : '在这里输入补充说明'}
          onChange={(event) => setAnswer(event.target.value)} />
      </label>
      <button type="submit" className="btn sm" disabled={sending || (!answer.trim() && !option)}>
        {sending ? '提交中…' : '提交给评审'}
      </button>
      {latest && !sending && !answer && choice === null && (
        <p className="roundtable-receipt" role="status">
          {latest.consumed_at ? '评审已读取这条补充。' : '已提交，评审会在下一次推进时读取。'}
        </p>
      )}
      {error && <p className="alert error" role="alert">{error}</p>}
    </form>
  );
}

function optionsForObjection(item: DiscussionObjection, decisions: DiscussionScopeDecision[]): FeedbackOption[] {
  const decision = decisions.find((entry) => entry.objection_ids.includes(item.objection_id));
  const options: FeedbackOption[] = [];
  if (decision) {
    options.push({
      label: decision.disposition === 'defer' ? '按统一方案暂缓此能力' : '按统一首版方案复核',
      proposal: decision.change, check: decision.check,
    });
  }
  if (item.guidance?.proposal && item.guidance.proposal !== decision?.change) {
    options.push({
      label: item.guidance.generation_source === 'llm' ? '按架构师建议复核' : '按本地参考建议复核',
      proposal: item.guidance.proposal, check: item.guidance.check,
    });
  }
  return options;
}

function checkpointReason(run: DiscussionRun, busy: boolean, canReconsider: boolean) {
  const event = run.events?.at(-1);
  const reason = typeof event?.payload?.reason === 'string' ? event.payload.reason : '';
  if (run.status === 'BLOCKED') return {
    title: '当前阶段执行失败',
    detail: run.failure?.message || '工作台没有记录具体错误。',
    next: run.scenario === 'normal' ? '可在此页重试失败阶段。' : '',
  };
  if (run.status === 'PAUSED') return { title: '讨论已暂停', detail: '恢复讨论后，常规阶段将自动推进，关键步骤仍会询问你。' };
  if (isAtDiscussionConfirmation(run)) return {
    title: '等待你发起需求确认', detail: '点击「发起评审确认」，由四位评审核对方案并生成需求定稿。',
  };
  if (run.status === 'STOPPED') {
    const scopeFailure = latestScopeFailure(run);
    if (isAwaitingProposalRevision(run)) return {
      title: '方案评审未通过',
      detail: run.latest_consensus?.reason || (reason === 'proposal_rejected_3_times' ? '方案多次修订后仍未获得一致意见。' : reason),
      next: canReconsider ? '新说明已排队，可以发起方案复审。' : '请针对下方未同意的评审意见，补充范围、可接受的做法或你已有的依据。',
    };
    return {
      title: scopeFailure ? '首版方案整合未成功' : event?.type === 'BUDGET_STOPPED' ? '本次讨论轮次已用完' : '讨论已停在异议复核',
      detail: typeof scopeFailure?.reason === 'string' ? scopeFailure.reason : reason || run.latest_consensus?.reason || '未记录停止原因。',
      next: isAwaitingObjectionReview(run)
        ? (canReconsider ? '可以继续复议。你也可以先在下方选择做法或补充说明。' : '请在下方选一项适合的做法，或针对未解决的异议补充新说明，再发起复议。')
        : '',
    };
  }
  if (run.status === 'WAITING_HUMAN') return {
    title: '这条讨论停在待处理节点', detail: reason || '这条运行没有保存可操作的确认项。',
  };
  if (run.status === 'COMPLETED') return { title: '需求讨论已完成', detail: '可查看需求定稿，也可以回看各轮评审与消息。' };
  if (run.status === 'RUNNING' || busy) {
    return {
      title: '评审正在处理',
      detail: `当前阶段 · ${discussionPhaseName(run.stage)}`,
      next: '评审期间可以随时提交补充说明。评审会在下一阶段开始时读取。',
    };
  }
  return {
    title: '等待你推进讨论',
    detail: `下一步 · ${discussionPhaseName(run.stage)}。选择「自动推进」可一直运行到需要你决定的步骤。`,
  };
}

export function DiscussionCheckpoint({ run, messages, busy, automatic, onApprove, onPause, sending, canReconsider, onSend, onOpenRequirements }: {
  run: DiscussionRun;
  messages: ConversationMessage[];
  busy: boolean;
  automatic: boolean;
  onApprove: () => void;
  onOpenRequirements: () => void;
  onPause: () => void;
  sending: boolean;
  canReconsider: boolean;
  onSend: (text: string) => Promise<unknown>;
}) {
  const board = run.blackboard;
  const decision = !busy && discussionDecision(run);
  const status = checkpointReason(run, busy || automatic, canReconsider);
  const [submitting, setSubmitting] = useState(0);
  const objections = (board?.objections ?? []).filter((item) => item.status === 'open')
    .sort((left, right) => Number(right.severity === 'high') - Number(left.severity === 'high'));
  const proposalReview = isAwaitingProposalRevision(run);
  const stoppedOnObjections = isAwaitingObjectionReview(run);
  const signoffs = board?.signoffs?.filter((item) => !['Agree', 'Conditional'].includes(item.stance)) ?? [];
  const reviewing = run.stage === 'PROPOSAL_REVIEW';
  const draft = reviewing ? board?.requirements_draft : null;
  const requirements = draft?.requirements ?? [];
  const questions = [...new Set([...(board?.open_questions ?? []), ...(draft?.scope?.open_questions ?? []),
    ...(draft?.open_questions ?? [])])].filter((item) => item.trim());
  const [acknowledged, setAcknowledged] = useState('');
  const questionKey = JSON.stringify([run.run_id, run.events?.at(-1)?.event_id, questions]);
  const canAnswer = (['READY', 'RUNNING', 'PAUSED'].includes(run.status) && !isAtDiscussionConfirmation(run))
    || proposalReview || stoppedOnObjections;
  const pending = messages.filter((item) => !item.consumed_at && item.kind !== 'agent_reply').length;
  const refreshDraft = reviewing && pending > 0;
  const needsAcknowledgment = reviewing && questions.length > 0 && requirements.length > 0 && !draft?.needs_detail && !refreshDraft;
  const feedback = (topic: string) => ({
    topic, latest: messages.find((item) => item.kind === 'user' && item.content.startsWith(topic + '\n')),
    onSend: async (text: string) => {
      setSubmitting(count => count + 1);
      try { return await onSend(text); } finally { setSubmitting(count => count - 1); }
    },
  });

  return (
    <section className="card card-pad discussion-checkpoint" data-status={run.status} aria-labelledby="discussion-checkpoint-title">
      {decision ? (
        <div className="discussion-decision" role="group" aria-labelledby="discussion-checkpoint-title">
          <span className="badge local">等你确认 · {discussionPhaseName(run.stage)}</span>
          <h3 id="discussion-checkpoint-title">{decision.title}</h3>
          <p>{decision.detail}</p>
          {run.stage === 'PROPOSAL_REVIEW' && <>
            <p><strong>本次范围　</strong>{board?.discussion_scope?.scope || draft?.scope?.goals?.join('；') || board?.problem || run.idea}</p>
            {run.constraints && <p><strong>约束　</strong>{run.constraints}</p>}
            {run.latest_consensus?.reason && <p><strong>收敛依据　</strong>{run.latest_consensus.reason}</p>}
            {requirements.length > 0 && !draft?.needs_detail && (
              <div className="review-preview">
                <strong>{requirements.length} 项功能 · {requirements.reduce((n, item) => n + (Array.isArray(item.acceptance) ? item.acceptance.length : Number(Boolean(item.acceptance))), 0)} 条验收条件</strong>
                {requirements.map((item) => (
                  <details key={item.req_id}>
                    <summary>{item.req_id}　{item.title || item.description}</summary>
                    {item.title && <p>{item.description}</p>}
                    <ul>{[item.acceptance].flat().map((check, index) => <li key={index}>{check}</li>)}</ul>
                  </details>
                ))}
              </div>
            )}
            {needsAcknowledgment && <label className="review-acknowledgment">
              <input type="checkbox" checked={acknowledged === questionKey}
                onChange={event => setAcknowledged(event.target.checked ? questionKey : '')} />
              我已核对下方 {questions.length} 项待确认事项，同意保留到后续处理
            </label>}
          </>}
          <div className="btn-row">
            {(!draft?.needs_detail || refreshDraft) && <button className="btn primary" type="button" onClick={onApprove}
              disabled={sending || submitting > 0 || (needsAcknowledgment && acknowledged !== questionKey)}>
              {refreshDraft ? '读取补充并更新草案' : decision.action}
            </button>}
            {reviewing && requirements.length > 0 && <button className="btn" type="button" onClick={onOpenRequirements}>查看并编辑草案</button>}
            <button className="btn" type="button" onClick={onPause}>暂不推进</button>
          </div>
        </div>
      ) : <div className="discussion-checkpoint-header">
        <div>
          <h3 id="discussion-checkpoint-title" role="status">{automatic ? '正在自动推进' : status.title}</h3>
          {status.detail && <p>{status.detail}</p>}
          {status.next && <p>{status.next}</p>}
        </div>
        <span className="badge neutral">{discussionPhaseName(run.stage)}</span>
      </div>}
      {pending > 0 && run.status !== 'COMPLETED' && <p className="discussion-pending" role="status">有 {pending} 条用户消息等待评审读取。</p>}
      {pending > 0 && run.status === 'COMPLETED' && (
        <p className="alert error" role="alert">
          有 {pending} 条消息在定稿前未被读取。可在「过程与对话」查看原文，再到「需求与方案」编辑文档。
        </p>
      )}
      {canAnswer && questions.length > 0 && (
        <div className="discussion-prompts">
          <h4>{reviewing ? '待确认事项' : run.stage === 'DIVERGE' && board?.needs_more_context ? '待补充的问题' : '可补充的问题'}</h4>
          {questions.map((question) => {
            const response = feedback(`澄清问题：${question}`);
            return (
              <details className="discussion-prompt" key={question}>
                <summary>
                  {question}
                  {response.latest && (response.latest.consumed_at
                    ? <span className="badge ready">评审已读取</span>
                    : <span className="badge local">待评审读取</span>)}
                </summary>
                <FeedbackForm {...response} prompt="补充你的说明" />
              </details>
            );
          })}
        </div>
      )}
      {(stoppedOnObjections || (canAnswer && objections.length > 0)) && (
        <div className="discussion-prompts">
          <h4>待复核异议（{objections.length}）</h4>
          {objections.map((item, index) => (
            <details className="discussion-prompt" key={item.objection_id} open={stoppedOnObjections && index === 0}>
              <summary>
                <span>{item.guidance?.plain_summary || item.content}</span>
                {item.severity === 'high' && <span className="badge local">高影响</span>}
              </summary>
              {item.guidance?.plain_summary && item.guidance.plain_summary !== item.content && <p>{item.content}</p>}
              {item.evidence && <p className="muted">异议依据 · {item.evidence}</p>}
              <FeedbackForm
                {...feedback(`异议 ${item.objection_id} · ${item.content}`)}
                prompt={item.category === 'fact' ? '补充你掌握的来源、例子或测试结果' : '说明首版必须保留或可以暂缓的范围'}
                options={optionsForObjection(item, board?.discussion_scope?.decisions ?? [])}
              />
            </details>
          ))}
        </div>
      )}
      {proposalReview && (
        <div className="discussion-prompts">
          <h4>需要回应的方案评审意见</h4>
          {signoffs.length ? signoffs.map((item) => (
            <details className="discussion-prompt" key={item.role}>
              <summary>{item.role} · {item.reason || '该角色尚未同意方案'}</summary>
              <FeedbackForm {...feedback(`方案评审 · ${item.role} · ${item.reason || '待确认'}`)} prompt="针对这条评审意见补充你的要求或依据" />
            </details>
          )) : (
            <FeedbackForm {...feedback('方案复审')} prompt="补充首版必须满足的要求或已有依据" />
          )}
        </div>
      )}
    </section>
  );
}
