import { expect, it } from 'vitest';
import { discussionDecision, shouldAutoStep } from './discussionFlow';

const run = { run_id: 'test', idea: '笔记', stage: 'DIVERGE', status: 'READY' };

it('区分未生成、待补充和可核对的离线草案', () => {
  const checkpoint = { ...run, stage: 'PROPOSAL_REVIEW' };
  const draft = { generation_source: 'local-heuristic', requirements: [{ req_id: 'R1', description: '查询', acceptance: ['显示结果'] }] };
  expect(discussionDecision(checkpoint)?.action).toBe('生成评审草案');
  expect(discussionDecision({ ...checkpoint, blackboard: { requirements_draft: { ...draft, needs_detail: true } } })?.action).toBe('更新草案');
  expect(discussionDecision({ ...checkpoint, blackboard: { requirements_draft: draft } })?.detail).toContain('未调用大模型');
});

it('只在必要澄清时打断普通步骤', () => {
  const board = { open_questions: ['首版运行平台？'] };
  expect(shouldAutoStep({ ...run, blackboard: board })).toBe(true);
  expect(shouldAutoStep({ ...run, blackboard: { ...board, needs_more_context: true } })).toBe(false);
});

it('重大取舍和定稿前询问用户', () => {
  const objection = { objection_id: 'O1', content: '选择平台', raised_by: 'pm', status: 'open', severity: 'high' };
  const evaluate = { ...run, stage: 'EVALUATE' };
  expect(shouldAutoStep({ ...evaluate, blackboard: { objections: [{ ...objection, category: 'fact' }] } })).toBe(true);
  expect(discussionDecision({ ...evaluate, blackboard: { objections: [{ ...objection, category: 'tradeoff' }] } })?.detail).toBe('选择平台');
  expect(shouldAutoStep({ ...run, stage: 'PROPOSAL_REVIEW' })).toBe(false);
});

it('不会对暂停、等待、异常、未知或结束状态派发新步骤', () => {
  for (const status of ['PAUSED', 'WAITING_HUMAN', 'RUNNING', 'BLOCKED', 'STOPPED', 'COMPLETED']) {
    expect(shouldAutoStep({ ...run, status })).toBe(false);
  }
  expect(shouldAutoStep({ ...run, stage: 'UNKNOWN' })).toBe(false);
});
