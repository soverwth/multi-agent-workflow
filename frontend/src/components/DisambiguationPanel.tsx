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
      setError('裁决值必须是合法 JSON。');
      return;
    }
    const reason = draftReason.trim();
    if (!reason) {
      setError('请填写覆盖理由，便于追溯。');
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
      setNotice(`已覆盖 ${decision.decision_id} 并生成新基线；旧细化与语义评审已失效。`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '覆盖失败。');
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
      setNotice(`已恢复 ${decision.decision_id} 的默认裁决。`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '恢复失败。');
    } finally {
      setBusyId('');
    }
  };

  return (
    <section className="card disambiguation-panel" aria-label="确定性消歧裁决">
      <div className="card-head">
        <div>
          <h3>确定性消歧裁决</h3>
          <p>R1 进入设计规格时由规则生成；默认裁决可人工覆盖，未决项需要先确认。</p>
        </div>
        <span className={`badge ${unresolved.length ? 'local' : 'ready'}`}>
          {decisions.length} 条裁决 / {unresolved.length} 条待确认
        </span>
      </div>

      {error && <div className="alert error">{error}</div>}
      {notice && <div className="alert success-alert">{notice}</div>}

      {unresolved.length > 0 && (
        <div className="alert error">
          <strong>以下歧义尚未唯一确定，进入细化前需要人工确认：</strong>
          <ul className="plain-list">
            {unresolved.map((item, index) => (
              <li key={`${item.category}-${index}`}>
                <strong>{item.category || '未分类歧义'} · {item.applies_to.join('、') || '未标注需求'}</strong>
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
                  <strong>{decision.decision_id} · {decision.category || '未分类'}</strong>
                  <span className={`badge ${overridden ? 'real' : decision.confidence === 'default' ? 'local' : 'ready'}`}>
                    {overridden ? '已覆盖' : decision.confidence || 'default'}
                  </span>
                </div>
                <p>{decision.question || '未记录问题'}</p>
                <p className="muted">
                  适用需求：{decision.applies_to.join('、') || '未标注'}；裁决：{decision.resolution || '未记录'}
                </p>
                <pre className="decision-value">{formatDecisionValue(decision.value)}</pre>
                <p className="muted">
                  来源：{decision.source || '未记录'}{decision.overridable ? '；可覆盖' : ''}
                </p>
                {decision.override_reason && <p className="muted">覆盖理由：{decision.override_reason}</p>}
                <div className="btn-row">
                  <button
                    type="button"
                    className="btn"
                    onClick={() => startEdit(decision)}
                    disabled={busyId === decision.decision_id}
                  >
                    {overridden ? '重新覆盖' : '覆盖裁决'}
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
                      裁决值（JSON）
                      <textarea
                        value={draftValue}
                        onChange={(event) => setDraftValue(event.target.value)}
                        rows={6}
                        spellCheck={false}
                      />
                    </label>
                    <label>
                      覆盖理由
                      <input
                        value={draftReason}
                        onChange={(event) => setDraftReason(event.target.value)}
                        maxLength={500}
                        placeholder="例如：团队确认权限收窄"
                      />
                    </label>
                    <div className="btn-row">
                      <button
                        type="button"
                        className="btn primary"
                        onClick={() => void submit(decision)}
                        disabled={busyId === decision.decision_id}
                      >
                        {busyId === decision.decision_id ? '保存中…' : '保存覆盖'}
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
