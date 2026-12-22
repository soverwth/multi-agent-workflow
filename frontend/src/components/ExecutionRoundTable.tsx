import { useEffect, useState } from 'react';
import {
  listExecutionMessages, sendExecutionMessage, type ConversationMessage, type RoundtableAction,
} from '../api/workbenchApi';
import { agentLabel } from '../constants/agentLabels';
import type { Task } from '../types/task';

interface Props {
  baseUrl: string;
  runId: string;
  tasks: Task[];
  open: boolean;
}

const ACTION_LABELS: Record<RoundtableAction | 'note', string> = {
  note: '补充执行说明',
  call_on: '点名回应',
  follow_up: '追问',
  demand_evidence: '要求举证',
  debate: '两位评审比较方案',
};

function roleIdOf(task: Task): string {
  return task.role_id || task.task_id;
}

function roleOf(task: Task): string {
  return agentLabel(roleIdOf(task));
}

export function ExecutionRoundTable({ baseUrl, runId, tasks, open }: Props) {
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [action, setAction] = useState<RoundtableAction | 'note'>('note');
  const [taskId, setTaskId] = useState('');
  const [peerId, setPeerId] = useState('');
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let inFlight = false;
    async function load() {
      if (inFlight) return;
      inFlight = true;
      try {
        const result = await listExecutionMessages(baseUrl, runId, controller.signal);
        if (!controller.signal.aborted) {
          setMessages(result.messages);
          setLoadError(null);
        }
      } catch (reason) {
        if (!controller.signal.aborted) setLoadError(reason instanceof Error ? reason.message : String(reason));
      } finally {
        inFlight = false;
      }
    }
    void load();
    const timer = window.setInterval(() => void load(), 3000);
    return () => {
      window.clearInterval(timer);
      controller.abort();
    };
  }, [baseUrl, runId]);

  const candidates = open ? tasks.filter((task) => (task.node_type ?? 'task') === 'task'
    && ['PENDING', 'READY', 'WAITING_DEPENDENCY', 'RETRYING'].includes(task.status)) : [];
  const target = candidates.find((task) => task.task_id === taskId) ?? candidates[0];
  const peers = candidates.filter((task) => target && roleIdOf(task) !== roleIdOf(target));
  const peer = peers.find((task) => task.task_id === peerId) ?? peers[0];
  const canSend = !sending && Boolean(target && text.trim() && (action !== 'debate' || peer));

  async function submit() {
    if (!target || !canSend) return;
    const submittedText = text;
    setSending(true);
    setSendError(null);
    try {
      const receipt = await sendExecutionMessage(baseUrl, runId, {
        task_id: target.task_id,
        action: action === 'note' ? undefined : action,
        peer_task_id: action === 'debate' ? peer?.task_id : undefined,
        text: submittedText.trim(),
      });
      setMessages((current) => [receipt.message, ...current.filter((item) => item.message_id !== receipt.message.message_id)]);
      setText((current) => current === submittedText ? '' : current);
    } catch (reason) {
      setSendError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setSending(false);
    }
  }

  return (
    <section className="card execution-card" aria-label="执行圆桌">
      <div className="card-head">
        <div>
          <h3>执行圆桌</h3>
          <p>给还没开始的任务留言，对应智能体在开始执行时会收到并回应。</p>
        </div>
        <span className={`badge ${target ? 'info' : 'neutral'}`}>
          {target ? `${candidates.length} 个可留言任务` : '暂无可留言任务'}
        </span>
      </div>
      {target ? (
        <form className="execution-form" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
          <div className="execution-form-fields">
            <label>
              指令
              <select value={action} onChange={(event) => setAction(event.target.value as RoundtableAction | 'note')}>
                {Object.entries(ACTION_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label>
              任务
              <select value={target.task_id} onChange={(event) => setTaskId(event.target.value)}>
                {candidates.map((task) => <option key={task.task_id} value={task.task_id}>{task.task_id} · {roleOf(task)}</option>)}
              </select>
            </label>
            {action === 'debate' && (
              <label>
                另一位智能体的任务
                <select value={peer?.task_id ?? ''} onChange={(event) => setPeerId(event.target.value)}>
                  {!peer && <option value="">没有其他可用角色</option>}
                  {peers.map((task) => <option key={task.task_id} value={task.task_id}>{task.task_id} · {roleOf(task)}</option>)}
                </select>
              </label>
            )}
          </div>
          <div className="execution-composer">
            <label>
              执行留言
              <textarea maxLength={1000} value={text} onChange={(event) => setText(event.target.value)} rows={2} />
            </label>
            <button className="btn primary" type="submit" disabled={!canSend}>发送执行留言</button>
          </div>
        </form>
      ) : (
        <div className="execution-idle">
          <span className="execution-idle-dot" aria-hidden="true" />
          <span>当前没有等待开始的任务，运行结束后不能再追加留言。</span>
        </div>
      )}
      {(sendError || loadError) && <p className="alert error" role="alert">{sendError || loadError}</p>}
      {messages.length > 0 && (
        <ul className="execution-messages">
          {[...messages].reverse().map((message) => (
            <li key={message.message_id} className={message.kind === 'agent_reply' ? 'agent' : 'user'}>
              <div className="execution-message-head">
                <strong>{message.kind === 'agent_reply' ? agentLabel(message.target_role) : '用户'}</strong>
                {message.kind !== 'agent_reply' && (
                  <span className={`badge ${message.applied_to ? 'ready' : 'local'}`}>
                    {message.applied_to ? `已随 ${message.applied_to} 派发` : `${message.ref_id}${open ? ' · 等待派发' : ' · 未派发'}`}
                  </span>
                )}
              </div>
              <p>{message.content}</p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
