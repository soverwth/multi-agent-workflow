import { useMemo, useState } from 'react';
import type { ConversationMessage, DiscussionRun } from '../api/workbenchApi';
import { DISCUSSION_STANCE_LABELS, discussionPhaseName } from '../constants/discussion';
import { narrativeForDiscussionStatus } from '../constants/naturalLanguage';
import { buildDiscussionHistory } from '../utils/discussionHistory';

const timeFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'medium' });

function proposalSummary(raw: string) {
  const text = raw.replace(/<!--\s*generation_source:[\s\S]*?-->/g, '').trim();
  if (text.startsWith('{')) {
    try {
      const proposal = JSON.parse(text);
      if (typeof proposal.summary === 'string') return proposal.summary;
    } catch { /* Older proposals may use plain text or Markdown. */ }
  }
  return text;
}

function displayTime(time: string) {
  const date = new Date(time);
  return Number.isNaN(date.valueOf()) ? time : timeFormat.format(date);
}

export function DiscussionHistory({ run, messages }: { run: DiscussionRun; messages: ConversationMessage[] }) {
  const [dialogueOnly, setDialogueOnly] = useState(false);
  const entries = useMemo(() => buildDiscussionHistory(run, messages), [run, messages]);
  const dialogueCount = entries.filter((item) => item.dialogue).length;
  const visible = dialogueOnly ? entries.filter((item) => item.dialogue) : entries;
  const board = run.blackboard;
  const decisions = board?.decisions ?? [];

  return (
    <section className="card card-pad discussion-history" aria-labelledby="discussion-history-title">
      <div className="card-head">
        <div>
          <h3 id="discussion-history-title">完整讨论记录</h3>
          <p>{run.run_id} · {narrativeForDiscussionStatus(run.status)}</p>
        </div>
        <div className="btn-row" role="group" aria-label="筛选讨论记录">
          <button type="button" className={`btn sm${dialogueOnly ? '' : ' primary'}`} aria-pressed={!dialogueOnly} onClick={() => setDialogueOnly(false)}>
            全部记录（{entries.length}）
          </button>
          <button type="button" className={`btn sm${dialogueOnly ? ' primary' : ''}`} aria-pressed={dialogueOnly} onClick={() => setDialogueOnly(true)}>
            只看对话（{dialogueCount}）
          </button>
        </div>
      </div>
      <p className="discussion-history-idea">{run.idea}</p>
      {visible.length === 0 && <p className="empty-state">这个运行暂时没有{dialogueOnly ? '对话' : '过程'}记录。</p>}
      <ol className="discussion-history-list">
        {visible.map((item) => (
          <li key={item.id} className="discussion-history-entry">
            <div className="discussion-history-entry-head">
              <strong>{item.title}</strong>
              <span className="muted">{[discussionPhaseName(item.stage), item.round ? `第 ${item.round} 轮` : ''].filter(Boolean).join(' · ')}</span>
              {item.time && <time dateTime={item.time}>{displayTime(item.time)}</time>}
            </div>
            {item.lines.map((line, index) => (
              <div key={index} className="discussion-history-line">
                <b>{line.label}</b>
                <p>{line.text}</p>
              </div>
            ))}
            {!dialogueOnly && item.details && Object.keys(item.details).length > 0 && (
              <details className="discussion-history-details">
                <summary>事件详情</summary>
                <pre>{JSON.stringify(item.details, null, 2)}</pre>
              </details>
            )}
          </li>
        ))}
      </ol>
      {!dialogueOnly && board && (
        <details className="discussion-history-summary">
          <summary>查看最后保存的方案、评审意见和决定</summary>
          {board.proposal_draft && <p className="discussion-history-lines">{proposalSummary(board.proposal_draft)}</p>}
          {board.signoffs?.map((item) => (
            <div className="discussion-history-line" key={item.role}>
              <b>{item.role} · {DISCUSSION_STANCE_LABELS[item.stance] ?? item.stance}</b>
              <p>{item.reason}</p>
            </div>
          ))}
          {decisions.map((item, index) => (
            <div className="discussion-history-line" key={item.decision_id ?? index}>
              <b>{[item.decision_id, item.decided_by].filter(Boolean).join(' · ') || '讨论决定'}</b>
              <p>{item.content}</p>
            </div>
          ))}
          {!board.proposal_draft && !board.signoffs?.length && decisions.length === 0 && <p>尚未保存方案或决定。</p>}
        </details>
      )}
    </section>
  );
}
