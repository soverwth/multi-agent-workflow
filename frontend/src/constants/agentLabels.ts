/** 执行角色、能力与工作块的中文展示名（界面只展示中文，不暴露内部 role_id / 编码）。 */

const ROLE_LABELS: Record<string, string> = {
  SpecPlannerAgent: '规格规划智能体',
  AgentIntegrationAgent: '后端开发智能体',
  QualityConsensusAgent: '质量验收智能体',
  BlackboardAgent: '数据存储智能体',
  InterfaceAgent: '界面开发智能体',
  BackendEngineer: '后端开发智能体',
  Orchestrator: '任务编排器',
  product: '产品经理',
};

const CAPABILITY_LABELS: Record<string, string> = {
  orchestrator: '任务编排',
  'BE-01': '后端接口',
  'DB-01': '数据存储',
  'FE-01': '前端界面',
  'QA-01': '质量验证',
};

const BLOCK_NAMES: Record<string, string> = {
  B01: '规格与计划',
  B02: '任务编排',
  B03: '状态持久化',
  B04: '智能体执行',
  B05: '交互展示',
  B06: '质量验收',
};

export function agentLabel(role?: string | null): string {
  if (!role) return '未分配角色';
  return ROLE_LABELS[role] ?? role;
}

export function capabilityLabel(capability?: string | null): string {
  if (!capability) return '';
  return CAPABILITY_LABELS[capability] ?? capability;
}

export function blockName(block?: string | null): string {
  if (!block) return '';
  return BLOCK_NAMES[block] ?? block;
}
