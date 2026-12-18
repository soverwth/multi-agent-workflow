import { useEffect, useRef } from 'react';
import type { PlanRevisionConflict } from '../api/taskRunApi';

interface Props {
  conflict: PlanRevisionConflict;
  busy: boolean;
  error: string | null;
  onRebase: () => void;
  onDiscard: () => void;
  onClose: () => void;
}

export function PlanConflictDialog({ conflict, busy, error, onRebase, onDiscard, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    element.showModal();
    return () => element.close();
  }, []);

  return (
    <dialog
      ref={dialog}
      className="modal-dialog"
      aria-labelledby="plan-conflict-title"
      aria-describedby="plan-conflict-message"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <h2 id="plan-conflict-title">保存计划时发生版本冲突</h2>
      <p id="plan-conflict-message">
        计划已更新到 v{conflict.currentRevision}，你的编辑基于 v{conflict.expectedRevision}。
      </p>
      <p className="muted">重新编辑会基于最新计划加载任务，并保留你当前的修改。</p>
      {error && <p className="alert error" role="alert">{error}</p>}
      <div className="modal-actions">
        <button type="button" className="btn primary" disabled={busy} onClick={onRebase}>
          {busy ? '正在读取最新计划…' : '基于最新版本重做'}
        </button>
        <button type="button" className="btn" disabled={busy} onClick={onDiscard}>放弃我的修改</button>
      </div>
    </dialog>
  );
}
