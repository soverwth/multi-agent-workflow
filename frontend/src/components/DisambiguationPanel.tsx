import { useState } from 'react';
import { overrideDesignDecision, resetDesignDecision } from '../api/workbenchApi';
import {
  formatDecisionValue,
  readDisambiguation,
  type DesignDecision,
} from '../utils/disambiguation';

interface Props {
  apiBase: string;
  runId: string;
  designSpec: Record<string, unknown> | null | undefined;
  onDesignSpecChange: (spec: Record<string, unknown>) => void;
}

export function DisambiguationPanel({
  apiBase,
  runId,
  designSpec,
  onDesignSpecChange,
}: Props) {
  const { decisions, unresolved } = readDisambiguation(designSpec);
  const [editingId, setEditingId] = useState('');
  const [draftValue, setDraftValue] = useState('');
  const [draftReason, setDraftReason] = useState('');
  const [busyId, setBusyId] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  if (!decisions.length && !unresolved.length) return null;

  const startEdit = (decision: DesignDecision) => {
    setEditingId(decision.decision_id);
    setDraftValue(JSON.stringify(decision.value ?? {}, null, 2));
    setDraftReason('');
    setError('');
    setNotice('');
  };

  const submit = async (decision: DesignDecision) => {
    let value: unknown;
    try {
      value = JSON.parse(draftValue);
    } catch {
      setError('内容格式不正确，请检查后重试。');
      return;
    }
    const reason = draftReason.trim();
    if (!reason) {
      setError('请填写修改理由。');
      return;
    }
    setBusyId(decision.decision_id);
    setError('');
    setNotice('');
    try {
      const result = await overrideDesignDecision(apiBase, runId, decision.decision_id, {
        value,
        reason,
        resolution: decision.resolution,
      });
      onDesignSpecChange(result.design_spec);
      setEditingId('');
      setDraftReason('');
      setNotice('已更新该设计取舍，关联的设计规格已重新生成。');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '保存失败。');
    } finally {
      setBusyId('');
    }
  };

  const reset = async (decision: DesignDecision) => {
    setBusyId(decision.decision_id);
    setError('');
    setNotice('');
    try {
      const result = await resetDesignDecision(apiBase, runId, decision.decision_id);
      onDesignSpecChange(result.design_spec);
      setEditingId('');
      setNotice('已恢复默认选择。');
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '恢复失败。');
    } finally {
      setBusyId('');
    }
  };

  return (
    <section className="card disambiguation-panel" aria-label="设计取舍确认">
      <div className="card-head">
        <div>
          <h3>设计取舍确认</h3>
          <p>系统按规则给出了默认选择；你可以自行修改，标为待确认的项需要先处理。</p>
        </div>
        <span className={`badge ${unresolved.length ? 'local' : 'ready'}`}>
          {decisions.length} 项设置 / {unresolved.length} 项待确认
        </span>
      </div>

      {error && <div className="alert error">{error}</div>}
      {notice && <div className="alert success-alert">{notice}</div>}

      {unresolved.length > 0 && (
        <div className="alert error">
          <strong>以下问题还没确定，进入下一步前需要你确认：</strong>
          <ul className="plain-list">
            {unresolved.map((item, index) => (
              <li key={`${item.category}-${index}`}>
                <strong>{item.category || '未分类'} · {item.applies_to.join('、') || '未标注需求'}</strong>
                <br />
                {item.detail || item.rule || '未提供说明'}
              </li>
            ))}
          </ul>
        </div>
      )}

      {decisions.length > 0 && (
        <div className="decision-grid">
          {decisions.map((decision) => {
            const overridden = decision.overridden || decision.source.startsWith('user:');
            return (
              <article className="decision-card" key={decision.decision_id}>
                <div className="decision-head">
                  <strong>{decision.category || '设计取舍'}</strong>
                  <span className={`badge ${overridden ? 'real' : decision.confidence === 'default' ? 'local' : 'ready'}`}>
                    {overridden ? '已修改' : decision.confidence === 'default' ? '默认' : '建议'}
                  </span>
                </div>
                <p>{decision.question || '未记录问题'}</p>
                <p className="muted">
                  涉及需求：{decision.applies_to.join('、') || '未标注'}；当前选择：{decision.resolution || '未记录'}
                </p>
                <pre className="decision-value">{formatDecisionValue(decision.value)}</pre>
                {decision.override_reason && <p className="muted">修改理由：{decision.override_reason}</p>}
                <div className="btn-row">
                  <button
                    type="button"
                    className="btn"
                    onClick={() => startEdit(decision)}
                    disabled={busyId === decision.decision_id}
                  >
                    {overridden ? '重新修改' : '修改'}
                  </button>
                  {overridden && (
                    <button
                      type="button"
                      className="btn"
                      onClick={() => void reset(decision)}
                      disabled={busyId === decision.decision_id}
                    >
                      {busyId === decision.decision_id ? '处理中…' : '恢复默认'}
                    </button>
                  )}
                </div>
                {editingId === decision.decision_id && (
                  <div className="decision-editor">
                    <label>
                      设置内容
                      <textarea
                        value={draftValue}
                        onChange={(event) => setDraftValue(event.target.value)}
                        rows={6}
                        spellCheck={false}
                      />
                    </label>
                    <label>
                      修改理由
                      <input
                        value={draftReason}
                        onChange={(event) => setDraftReason(event.target.value)}
                        maxLength={500}
                        placeholder="例如：团队确认缩小权限范围"
                      />
                    </label>
                    <div className="btn-row">
                      <button
                        type="button"
                        className="btn primary"
                        onClick={() => void submit(decision)}
                        disabled={busyId === decision.decision_id}
                      >
                        {busyId === decision.decision_id ? '保存中…' : '保存修改'}
                      </button>
                      <button
                        type="button"
                        className="btn"
                        onClick={() => {
                          setEditingId('');
                          setError('');
                        }}
                        disabled={busyId === decision.decision_id}
                      >
                        取消
                      </button>
                    </div>
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
