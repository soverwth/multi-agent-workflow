import type { DiscussionRun } from '../api/workbenchApi';
import { isAtDiscussionConfirmation } from '../constants/discussion';

export function discussionDecision(run: DiscussionRun) {
  if (run.status !== 'READY') return;
  const board = run.blackboard;
  if (run.stage === 'DIVERGE' && board?.needs_more_context && board.open_questions?.some(q => q.trim())) {
    return {
      title: '需要澄清需求，是否继续讨论？',
      detail: '请在下方补充关键信息。也可以按已有信息继续，评审会结合已提交的说明提出方案。',
      action: '继续讨论',
    };
  }
  if (run.stage === 'EVALUATE') {
    const choices = board?.objections?.filter(item => item.status === 'open' && item.severity === 'high'
      && (item.category === 'value' || item.category === 'tradeoff')) ?? [];
    if (choices.length) return {
      title: '存在影响首版范围的取舍，是否继续？',
      detail: choices.map(item => item.guidance?.plain_summary || item.content).join('\n'),
      action: '让评审继续权衡',
    };
  }
  if (run.stage === 'PROPOSAL_REVIEW') {
    return {
      title: '是否进入方案评审并在通过后定稿？',
      detail: '四位评审将审核需求和验收条件。全部通过后生成需求定稿，进入开发仍需要你另行操作。',
      action: '同意，评审并定稿',
    };
  }
}

export function shouldAutoStep(run: DiscussionRun) {
  return run.status === 'READY' && !isAtDiscussionConfirmation(run) && !discussionDecision(run)
    && ['INTAKE', 'DIVERGE', 'CLUSTER', 'CRITIQUE', 'EVALUATE'].includes(run.stage);
}
