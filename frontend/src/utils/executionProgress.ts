import type { StageKey } from '../constants/stages';
import { statusLabels } from '../constants/status';
import type { Task, TaskPhase } from '../types/task';

export const phaseLabels: Record<string, string> = {
  prepare: '准备任务输入',
  model: '等待模型响应',
  receive: '接收模型输出',
  validate: '校验路径与语法',
  checks: '执行本地测试',
  package: '打包 Windows 程序',
  write: '写入交付文件',
  evidence: '生成验收证据',
  review: '质量门验收',
};

export function executing(task: Task) {
  return task.status === 'RUNNING' || task.status === 'REVIEWING';
}

export function progressLabel(task: Task) {
  if (task.status === 'READY' && task.error) return '等待重试';
  if (task.status === 'BLOCKED' && task.blocked_reason === 'decision_route_not_taken') return '未选分支';
  const phase = task.progress?.at(-1)?.phase;
  return (executing(task) && phase && phaseLabels[phase]) || statusLabels[task.status];
}

export function phaseDetail(step: TaskPhase) {
  const parts = [];
  if (step.delivery_stage) parts.push(step.delivery_stage);
  if (step.reused) parts.push('复用已校验源码');
  if (step.model) parts.push(step.model);
  if (step.token_limit) parts.push(`输出上限 ${step.token_limit} tokens`);
  if (step.timeout_seconds) parts.push(`超时 ${step.timeout_seconds} 秒`);
  if (step.artifact_count !== undefined) {
    parts.push(`${step.artifact_count} 个${step.phase === 'model' ? '输入' : '产物'}文件`);
  }
  if (step.check_count !== undefined) parts.push(`${step.check_count} 项规定测试`);
  return parts.join(' · ');
}

export function formatElapsed(ms: number) {
  if (!Number.isFinite(ms) || ms < 0) return '—';
  if (ms < 1000) return '<1 秒';
  const seconds = Math.floor(ms / 1000);
  return seconds < 60 ? `${seconds} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
}

// 只沿实际阻断链追踪。未选分支与移除的需求不视为待修复的执行失败。
export function problemRoot(task: Task, tasks: Task[]): Task | undefined {
  const queue = [task];
  const seen = new Set<string>();
  for (const node of queue) {
    if (seen.has(node.task_id)) continue;
    seen.add(node.task_id);
    if (node.status === 'FAILED') return node;
    if (node.status !== 'BLOCKED') continue;
    const reason = node.blocked_reason ?? '';
    if (reason === 'decision_route_not_taken' || reason === 'requirement_removed') continue;
    if (!reason.startsWith('upstream_failed:')) return node;
    const ids = reason.slice('upstream_failed:'.length).split(',');
    for (const id of ids) {
      const dep = tasks.find((entry) => entry.task_id === id.trim());
      if (dep) queue.push(dep);
    }
  }
}

export interface Advice {
  title: string;
  detail: string;
  stage: StageKey;
  action: string;
}

export function issueAdvice(task: Task): Advice {
  const reason = task.error || task.blocked_reason || '';
  const attempt = task.attempts.at(-1);
  const fault = attempt?.fault;
  if (fault?.action === 'reconcile') {
    if (task.can_reconcile_timeout) {
      const stage = task.progress?.filter((step) => step.phase === 'model').at(-1)?.delivery_stage;
      return { title: `${stage || '模型请求'}超时，已暂停`,
        detail: '请核对模型调用记录。确认后仅重新排队此节点，继续运行时会复用输入一致的已校验源码。原请求可能已计费。',
        stage: 'observation', action: '核对调用记录' };
    }
    return { title: '请求结果未知，已暂停', detail: '先核对模型调用记录和已写入的文件，避免重复请求或重复写入。',
      stage: 'observation', action: '核对调用记录' };
  }
  if (attempt?.repair_job && task.can_recover) {
    return { title: '修复已发布，等待复验', detail: '重新排队后核对绑定、文件摘要与原测试，继续通过质量门验收。',
      stage: 'orchestrate', action: '查看节点' };
  }
  if (fault?.action === 'confirm') {
    return { title: '需要确认操作范围', detail: attempt?.repair_job
      ? '在修复记录中核对差异和授权状态。拒绝或过期的操作不会继续。'
      : '请先核对需求、写入范围和权限。当前节点已停止自动重试。', stage: 'spec', action: '核对规格与计划' };
  }
  if (fault?.code === 'UNAVAILABLE' && !/MODEL_DISABLED/.test(reason)) {
    return { title: '执行环境不可用', detail: '核对节点中的错误和隔离环境配置。缺少受信镜像时不会在宿主机运行生成代码。',
      stage: 'orchestrate', action: '查看节点' };
  }
  if (task.review?.decision && task.review.decision !== 'ACCEPT'
      || /review_rejected|revalidation_required|QUALITY_GATE_ERROR/i.test(reason)) {
    return { title: '质量门未通过', detail: '先核对阻断意见、失败测试和证据，再修正任务或验收条件，重新验收。',
      stage: 'agents', action: '查看测试与意见' };
  }
  if (/MODEL_TRUNCATED|max_tokens|输出达到/.test(reason)) {
    return { title: '模型输出被截断', detail: '先检查输出上限。若同一任务反复截断，可在编排页拆小任务或缩小输出范围。',
      stage: 'overview', action: '打开模型设置' };
  }
  if (/MODEL_API_TIMEOUT|超时|timed out|秒未完成/i.test(reason)) {
    return { title: '模型响应超时', detail: '检查连接和超时设置，或换用响应更快的模型。处理后可将失败节点重新排队。',
      stage: 'overview', action: '打开模型设置' };
  }
  if (/MODEL_DISABLED|API 连接失败|HTTP (401|403|429|5\d\d)|API Key/i.test(reason)) {
    return { title: '模型服务不可用', detail: '检查模型是否启用、地址与密钥。服务限流时可切换到串行执行。',
      stage: 'overview', action: '打开模型设置' };
  }
  if (/CHECKS_FAILED/.test(reason)) {
    return { title: '本地测试未通过', detail: '查看失败的测试编号和具体断言。若验收条件有误，在编排页编辑节点并保存新版本。',
      stage: 'agents', action: '查看失败测试' };
  }
  if (/PATH_OUT_OF_SCOPE|SPEC_|CONTRACT_|规格冲突/.test(reason)) {
    return { title: '任务与设计约束不符', detail: '对照节点的写入范围、接口与设计规格。若需要改动边界，请从规格重新生成计划。',
      stage: 'spec', action: '核对规格与计划' };
  }
  if (/PACKAGE_|打包/.test(reason)) {
    return { title: '程序打包失败', detail: '检查交付文件与本机构建环境，修复打包错误后再生成程序。',
      stage: 'delivery', action: '查看交付文件' };
  }
  if (/MODEL_(EMPTY|OUTPUT_INVALID|INVALID_JSON)/.test(reason)) {
    return { title: '模型输出不符合约定', detail: '核对模型调用记录和输出格式要求，必要时缩小节点目标或更换模型。',
      stage: 'observation', action: '查看模型调用' };
  }
  return { title: '执行需要处理', detail: '查看节点报错、输入与依赖，必要时编辑任务并保存为新版本。',
    stage: 'orchestrate', action: '检查任务计划' };
}
