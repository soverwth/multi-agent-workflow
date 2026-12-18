import { describe, it, expect } from 'vitest';
import type { ConversationMessage, DiscussionRun } from '../api/workbenchApi';
import { buildDiscussionHistory } from './discussionHistory';

describe('讨论过程回放', () => {
  it('把同一秒里保存的回复排在原消息之后，并保留当前讨论的全部消息', () => {
    const run: DiscussionRun = {
      run_id: 'RUN-HISTORY',
      idea: '做离线出题器',
      stage: 'CRITIQUE',
      status: 'READY',
      events: [
        { event_id: 'E001', type: 'RUN_CREATED', time: '2026-12-09T08:00:00Z' },
        {
          event_id: 'E002',
          type: 'ROUNDTABLE_FOLLOW_UP',
          time: '2026-12-09T08:00:01Z',
          after: { stage: 'CRITIQUE', status: 'RUNNING', round: 2 },
          payload: { message_id: 'MSG-104', responses: [{ role: '质疑者', reply: '确认题数后可复核。' }] },
        },
      ],
    };
    const messages: ConversationMessage[] = Array.from({ length: 104 }, (_, index) => ({
      message_id: `MSG-${104 - index}`,
      run_id: run.run_id,
      role: 'user',
      kind: 'user',
      content: `第 ${104 - index} 条说明`,
      created_at: '2026-12-09T08:00:01.500Z',
    }));
    messages.push({ ...messages[0], message_id: 'OTHER', run_id: 'RUN-OTHER' });

    const history = buildDiscussionHistory(run, messages);
    expect(history).toHaveLength(106);
    expect(history[1].id).toBe('message-MSG-1');
    expect(history.at(-2)?.id).toBe('message-MSG-104');
    expect(history.at(-1)).toMatchObject({
      title: '评审回答追问',
      stage: 'CRITIQUE',
      round: 2,
      lines: [{ label: '质疑者', text: '确认题数后可复核。' }],
    });
  });
});
