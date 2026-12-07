import { useEffect, useRef } from 'react';
import type { PrdDocument } from '../api/workbenchApi';

interface Props {
  prd: PrdDocument;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

export function PrdConfirmationDialog({ prd, busy, onCancel, onConfirm }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);
  return (
    <dialog ref={dialog} className="modal-dialog prd-confirmation-dialog"
      aria-labelledby="prd-confirm-title" onCancel={(event) => { event.preventDefault(); if (!busy) onCancel(); }}>
      <h2 id="prd-confirm-title">确认需求摘要</h2>
      <p><strong>{prd.title} · r{prd.revision}</strong></p>
      <p>{prd.overview.problem}</p>
      <h3>本次确认的需求</h3>
      <ul>{prd.requirements.map((item) => <li key={item.req_id}>{item.req_id} · {item.title || item.description}</li>)}</ul>
      {prd.overview.constraints && <><h3>范围与约束</h3><p>{prd.overview.constraints}</p></>}
      {prd.open_questions.length > 0 && <><h3>文档中保留的待确认事项</h3><ul>{prd.open_questions.map((item, index) => <li key={index}>{item}</li>)}</ul></>}
      <p>确认将记录当前版本及确认时间。后续修改会保存为新版本，新版本需要重新确认。</p>
      <div className="modal-actions">
        <button type="button" className="btn" disabled={busy} onClick={onCancel}>返回检查</button>
        <button type="button" className="btn primary" disabled={busy} onClick={onConfirm}>
          {busy ? '正在确认…' : `确认 r${prd.revision} 需求`}
        </button>
      </div>
    </dialog>
  );
}
