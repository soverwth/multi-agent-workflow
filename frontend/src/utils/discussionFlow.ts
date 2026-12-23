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
    const draft = board?.requirements_draft;
    if (!draft?.requirements?.length) return {
      title: '先生成可核对的方案草案',
      detail: '草案生成后会停在这里，等你核对功能、范围与验收条件。',
      action: '生成评审草案',
    };
    if (draft.needs_detail) return {
      title: '还缺少具体业务操作',
      detail: '离线规则只生成了通用模板。请先编辑需求，或补充一条可验证的规则，例如“输入空白关键词时提示重新填写”。',
      action: '更新草案',
    };
    return {
      title: '是否进入方案评审并在通过后定稿？',
      detail: draft.generation_source === 'local-heuristic'
        ? '当前草案由离线规则生成，未调用大模型。请核对建议范围和验收条件。通过检查后仅定稿需求，不会启动开发。'
        : '将核对以下功能与验收条件。评审通过后仅定稿需求，不会启动开发。',
      action: '同意，评审并定稿',
    };
  }
}

export function shouldAutoStep(run: DiscussionRun) {
  return run.status === 'READY' && !isAtDiscussionConfirmation(run) && !discussionDecision(run)
    && ['INTAKE', 'DIVERGE', 'CLUSTER', 'CRITIQUE', 'EVALUATE'].includes(run.stage);
}
