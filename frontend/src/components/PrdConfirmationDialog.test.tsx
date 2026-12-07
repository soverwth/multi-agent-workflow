import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import type { PrdDocument } from '../api/workbenchApi';
import { PrdConfirmationDialog } from './PrdConfirmationDialog';

const prd = {
  title: '校园失物招领平台', revision: 3,
  overview: { problem: '提高归还效率', constraints: '单校响应式 Web' },
  requirements: [{ req_id: 'REQ-01', title: '物品发布', description: '发布物品' }],
  open_questions: ['图片限制待确认'],
} as PrdDocument;

describe('PRD 用户二次确认', () => {
  it('摘要明确显示本次版本、需求、约束和待确认事项', () => {
    const markup = renderToStaticMarkup(
      <PrdConfirmationDialog prd={prd} busy={false} onCancel={vi.fn()} onConfirm={vi.fn()} />,
    );
    for (const text of ['确认需求摘要', 'r3', 'REQ-01', '物品发布', '单校响应式 Web', '图片限制待确认', '确认 r3 需求', '返回检查']) {
      expect(markup).toContain(text);
    }
    expect(markup).toContain('新版本需要重新确认');
  });
  it('保存确认期间阻止重复提交与取消', () => {
    const markup = renderToStaticMarkup(
      <PrdConfirmationDialog prd={prd} busy onCancel={vi.fn()} onConfirm={vi.fn()} />,
    );
    expect(markup.match(/disabled=""/g)).toHaveLength(2);
    expect(markup).toContain('正在确认');
  });
});
