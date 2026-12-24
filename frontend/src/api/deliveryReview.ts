export type RequirementCheck = {
  id: string; title: string; description: string; criteria: string[]; constraints: string[];
  tasks: string[]; source: string; status: string; evidence: string;
  method?: 'automatic' | 'manual' | 'pending';
  automatic?: { status: string; reason: string };
  binding?: string;
  cases?: {id:string; file:string; expected:string; actual:string; covers:number[]; status:string; seconds?:number}[];
};
export type Issue = {
  id: string; req: string; origin: string; kind: string; actual: string; expected: string; steps: string;
  targets: string[]; child?: string; closed?: boolean; verification?: string; version: string;
};
export type Impact = { redo: string[]; reuse: string[]; reasons: Record<string,string>; token: string };
export type DeliveryState = {
  run_id: string; version: string; revision: string; result: string; mode: string; status: string;
  baseline: Record<string,string>; usable: boolean; can_fork: boolean;
  tasks: {id: string; goal: string; refs: string[]; attempt:number; state: string; gate?: string; reused: boolean; signed: boolean; selectable: boolean}[];
  checks: { missing: string[]; invalid: string[]; unverified: string[]; signed: number; failed: string[]; pending: string[] };
  rules: {id:string; req:string; kind:string; label:string; value:string; status:string}[];
  automatic?: {passed:string[]; manual:string[]; warnings:string[]; can_probe:boolean; needs_probe:boolean; probe:string|null};
  requirements: RequirementCheck[]; issues: Issue[]; files: Record<string,string>;
  repair?: {active:boolean; enabled:boolean; message:string; redo?:string[]; reuse?:string[];
    defects:{req:string; case:string; targets:string[]; file:string; actual:string; expected:string}[]};
  parent?: string; children: string[];
  holds?: string[];
  repairs?: {task:string; job:string}[];
  faults?: {task:string;attempt:number;code:string;action:string;job?:string}[];
  comparisons: {
    run_id: string; version: string; regressions: string[]; retest: string[];
    files: { path:string; before?:string; after?:string; change:string }[];
    checks: {id:string;title:string;before:string;after:string}[];
  }[];
  timeline: {time:string; action:string; ref?:string; verdict?:string; evidence?:string; version?:string}[];
};
export const statusText: Record<string,string> = {
  failed:'验收有问题', pending:'待验证', reviewed:'复测通过', simulation:'模拟演练通过',
  pass:'通过', fail:'未通过', mock:'模拟运行', runner:'真实执行', mixed:'混合运行',
  ui:'界面问题', behavior:'功能错误', quality:'测试遗漏', requirement:'需求变更', permission:'权限与环境',
  auto:'隔离自动验收', feedback:'记录问题', review:'行为复测', rule:'新增页面检查', checkpoint:'保存对照版本',
  fork:'创建返工版本', child:'派生返工版本', resolve:'复验关闭',
  repair_end:'自动返工结束',
};
export async function deliveryReview(base:string, runId:string, data?:Record<string,unknown>, signal?:AbortSignal) {
  const response = await fetch(base.replace(/\/+$/, '') + '/api/task-runs/' + encodeURIComponent(runId) + '/acceptance', {
    method: data ? 'POST' : 'GET', signal, cache:'no-store',
    ...(data && {headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)}),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error?.message || result.error || '读取验收记录失败');
  return result as { review?:DeliveryState; impact?:Impact; child?:string };
}

const txt = (s:string) => String(s).replace(/[<>]/g, ch => ch === '<' ? '&lt;' : '&gt;').replace(/[\r\n]+/g, ' ');
export function acceptanceMarkdown(s:DeliveryState) {
  const b = s.baseline;
  const lines = [
    '# 成果验收报告 · ' + s.run_id, '',
    '**' + statusText[s.result] + '**　' + (statusText[s.mode] || s.mode) + '　任务状态 ' + s.status,
    '报告时间 ' + new Date().toISOString(), '版本指纹 ' + s.version,
    '需求讨论 ' + (b.discussion || '导入规格') + '　R1 ' + (b.r1 || '未绑定'),
    '计划 ' + b.plan + '　规格 ' + b.spec + '　交付类型 ' + b.delivery_type, '输入快照 ' + b.input,
    '原运行 ' + (s.parent || '无') + '　后续运行 ' + (s.children.join('、') || '无'), '',
    '本报告区分任务质量门、静态页面规则和行为复测。模拟运行不构成真实交付验收。未记录的测试均未验证。',
    ...(s.automatic ? ['自动通过 ' + s.automatic.passed.length + ' 项，待验证 ' + s.checks.pending.length + ' 项',
      ...s.automatic.warnings.map(w=>'待排查　'+txt(w))] : []),
    '独立签名节点 ' + s.checks.signed + ' / ' + s.tasks.length,
    '缺少文件 ' + (s.checks.missing.join('、') || '无') + '　摘要不符节点 ' + (s.checks.invalid.join('、') || '无'),
    '未绑定验收产物 ' + (s.checks.unverified.join('、') || '无'), '', '## 需求与验收证据',
  ];
  for (const r of s.requirements) {
    lines.push('', '### ' + txt(r.id + ' ' + r.title) + ' · ' + statusText[r.status],
      txt(r.description), '关联任务 ' + (r.tasks.join('、') || '未覆盖'),
      ...r.criteria.map(v=>'• 验收　'+txt(v)), ...r.constraints.map(v=>'• 约束　'+txt(v)),
      ...s.rules.filter(c=>c.req===r.id).map(c=>'• '+c.id+'　'+c.label+'「'+txt(c.value)+'」　'+statusText[c.status]),
      ...(r.automatic ? ['自动核验　' + txt(r.automatic.reason)] : []),
      ...(r.cases || []).map(c=>txt(c.id+' · '+statusText[c.status]+' · '+c.file+' · 验收条件 '+c.covers.join('、')+
        ' · 预期 '+c.expected+' · 实际 '+c.actual)),
      r.method === 'automatic' ? '' : '行为复测证据　' + txt(r.evidence || '未记录'));
  }
  lines.push('', '## 问题与返工');
  if (!s.issues.length && !s.repair?.defects.length) lines.push('尚无反馈。');
  for (const d of s.repair?.defects || []) {
    lines.push('', '### '+txt(d.req+' · '+d.case)+' · 自动定位',
      txt(d.file+' → '+d.targets.join('、')), '预期　'+txt(d.expected), '实际　'+txt(d.actual));
  }
  for (const i of s.issues) {
    lines.push('', '### '+i.id+' · '+statusText[i.kind]+' · '+(i.closed?'本版已复验':i.child?'已派生新版本':'待处理'),
      '来源 '+i.origin+'　需求 '+(i.req || '项目级')+'　任务 '+i.targets.join('、'),
      '复现　'+txt(i.steps), '实际　'+txt(i.actual),'期望　'+txt(i.expected),
      '后续版本　'+(i.child || '无')+'　复验证据　'+txt(i.verification || '未记录'));
  }
  lines.push('', '## 任务与质量门');
  for (const t of s.tasks) lines.push('- '+t.id+' '+txt(t.goal)+' · '+t.state+' · '+(t.reused?'沿用原运行证据':'尝试 '+t.attempt+' 次')+' · '+(t.gate||'无新结论')+(t.signed?'，签名已验证':''));
  for (const repair of s.repairs || []) lines.push('修复记录 '+txt(repair.task)+' · '+txt(repair.job));
  if (s.faults?.length) {
    lines.push('## 故障与修复记录', ...s.faults.map(f =>
      '- '+txt(f.task)+' 第 '+f.attempt+' 次 · '+txt(f.code)+' · '+txt(f.action)+(f.job?' · 修复编号 '+txt(f.job):'')));
  }
  lines.push('', '## 版本比较与回归');
  for (const p of s.comparisons) {
    lines.push('', '### 对照 '+p.run_id+' · '+p.version,
      '回归失败 '+(p.regressions.join('、') || '无')+'　待复测 '+(p.retest.join('、') || '无'),
      ...p.files.map(f=>'- '+f.change+' '+txt(f.path)+' '+(f.before||'—')+' → '+(f.after||'—')),
      ...p.checks.map(c=>'- '+c.id+' '+txt(c.title)+' '+statusText[c.before]+' → '+statusText[c.after]));
  }
  lines.push('', '## 交付文件 SHA-256', ...Object.entries(s.files).map(([p,h])=>'- '+txt(p)+'　'+h),
    '', '## 验收时间线', ...s.timeline.map(e=>'- '+e.time+' '+(statusText[e.action]||e.action)+' '+(e.ref||'')+' '+(statusText[e.verdict||'']||'')+' '+txt(e.evidence||'')+' '+(e.version||'')));
  return lines.filter(Boolean).join('\n\n');
}
