/**
 * B05 真实接口适配层（D24/D25/D26）
 *
 * 只负责把 B02 的任务编排接口翻译成界面使用的 `Task` 结构，
 * 不做任何业务判定；界面必须能区分「模拟数据」与「真实接口」。
 *
 * 对应后端（docs/TASK_ORCHESTRATION.md §3）：
 *   GET /api/task-runs/{run_id}      → 运行快照
 *   GET /api/task-runs/{run_id}/events → 事件流
 */

import { normalizeStatus } from '../constants/status';
import type { DataSource, Task, TaskPhase, TaskStatus, TestEvidence } from '../types/task';
import { taskContentKeys, taskFieldMatches } from '../utils/taskPlanFields';

export type TaskExecutionMode = 'mock' | 'runner' | 'mixed' | 'unknown';

interface DeliveryPackage {
  filename: string;
  url: string;
  sha256: string;
  bytes: number;
  verification?: 'signed' | 'local';
}

export interface RunSnapshot {
  run_id: string;
  plan_id: string;
  plan_version: string;
  input_snapshot: string;
  project_id: string;
  spec_version: string;
  contract_version: string;
  status: string;
  counts: Record<string, number>;
  completed: number;
  total: number;
  events_count: number;
  source_discussion_run_id?: string | null;
  execution_mode?: TaskExecutionMode;
  tasks: Record<string, unknown>[];
  topological_order: string[];
  deliverable_url?: string;
  delivery_package?: DeliveryPackage;
  delivery_type?: string;
  delivery_entry?: string;
  manifest_url?: string;
  package_url?: string;
  notes_url?: string;
  runtime?: {
    run_id: string;
    pid: number;
    host: string;
    port: number;
    log_path: string;
    owner_token?: string;
  } | null;
}

export interface RunEvent {
  event_id: string;
  sequence: number;
  type: string;
  task_id?: string | null;
  attempt_id?: number | null;
  plan_version: string;
  input_snapshot: string;
  candidate_commit?: string | null;
  producer?: string;
  payload?: Record<string, unknown>;
  occurred_at: string;
}

export interface TaskApiConfig {
  /** 后端根地址，例如 http://127.0.0.1:7100 */
  baseUrl: string;
  runId: string;
}

export interface CreateRunFromSpecConfig {
  baseUrl: string;
  specPath?: string;
  specText?: string;
  discussionRunId?: string;
  decompositionMode?: 'base' | 'enhanced' | 'hybrid';
  deliveryType?: 'single-page' | 'full-web-project' | 'exe';
}

export interface DecompositionMeta {
  mode: string;
  spec_sha256: string;
  baseline_revision: number;
  applied_rules: string[];
  model?: string;
}

export interface LlmConfigStatus {
  enabled: boolean;
  provider: string;
  base_url: string;
  model: string;
  key_configured: boolean;
  timeout_seconds: number | null;
  /** 每次 max_tokens 的下限；强制思考的模型需要更大值容纳 reasoning。 */
  max_output_tokens?: number | null;
  /** 厂商特有请求参数（如智谱 thinking），原样合并进请求体。 */
  extra_body?: Record<string, unknown>;
}

export interface TaskApiResult {
  tasks: Task[];
  meta: {
    run_id: string;
    plan_id?: string;
    plan_version: string;
    spec_version: string;
    contract_version: string;
    input_snapshot: string;
    project_id: string;
    status: string;
    completed: number;
    total: number;
    source_discussion_run_id?: string | null;
    execution_mode?: TaskExecutionMode;
    deliverable_url?: string;
    delivery_package?: DeliveryPackage;
    delivery_type?: string;
    delivery_entry?: string;
    manifest_url?: string;
    package_url?: string;
    notes_url?: string;
    delivery_root?: string;
    package_path?: string | null;
    manifest_path?: string | null;
    notes_path?: string | null;
    runtime?: {
      run_id: string;
      pid: number;
      host: string;
      port: number;
      log_path: string;
      owner_token?: string;
    } | null;
  };
  events: RunEvent[];
}

function asStringArray(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];
}

function asNumber(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function phases(raw: unknown): TaskPhase[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter((item) => item && typeof item.phase === 'string'
    && typeof item.started_at === 'string' && Number.isFinite(Date.parse(item.started_at)));
}

function taskEvidence(raw: Record<string, unknown>): TestEvidence[] {
  if (!Array.isArray(raw.test_results)) {
    if (Array.isArray(raw.attempts) && raw.attempts.length > 0) return [];
    return asStringArray(raw.evidence_refs).map((case_id) => ({ case_id, passed: true, detail: '' }));
  }
  return raw.test_results.flatMap((result) => {
    if (!result || typeof result.test_id !== 'string'
      || (result.status !== 'PASS' && result.status !== 'FAIL')) return [];
    return [{
      case_id: result.test_id,
      passed: result.status === 'PASS',
      detail: [typeof result.detail === 'string' && result.detail,
        typeof result.log_sha256 === 'string' && `日志哈希 ${result.log_sha256}`].filter(Boolean).join(' · '),
    }];
  });
}

/** 把 B02 快照里的单个任务记录映射成界面 Task。 */
export function mapSnapshotTask(raw: Record<string, unknown>, source: DataSource = 'real'): Task {
  const artifacts = Array.isArray(raw.artifacts) ? raw.artifacts : [];
  const nodeType = raw.node_type;
  const knownIssues = Array.isArray(raw.known_issues) ? raw.known_issues : [];
  const review = (raw.review ?? null) as Task['review'];
  const findings = review?.findings ?? [];

  return {
    task_id: String(raw.task_id ?? ''),
    goal: String(raw.goal ?? ''),
    depends_on: asStringArray(raw.depends_on),
    status: normalizeStatus(raw.state) as TaskStatus,
    assignee: String(raw.role_id ?? raw.capability ?? raw.block_id ?? ''),
    spec_version: String(raw.spec_version ?? ''),
    contract_version: String(raw.contract_version ?? ''),
    input_snapshot: String(raw.input_snapshot ?? ''),
    attempt_id: asNumber(raw.attempt_id),
    retry_count: asNumber(raw.retry_count),
    retry_budget: asNumber(raw.retry_budget),
    progress: Array.isArray(raw.progress) ? phases(raw.progress) : undefined,
    can_recover: raw.can_recover === true,
    can_reconcile_timeout: raw.can_reconcile_timeout === true,
    can_retry_program: raw.can_retry_program === true,
    write_scope: asStringArray(raw.write_scope),
    outputs: artifacts.map((item) => {
      const artifact = item as Record<string, unknown>;
      return {
        path: String(artifact.path ?? ''),
        version: String(artifact.sha256 ?? '').slice(0, 8),
        desc: String(artifact.kind ?? ''),
      };
    }),
    node_type: nodeType === 'decision' || nodeType === 'checkpoint' || nodeType === 'join' ? nodeType : 'task',
    evidence: taskEvidence(raw),
    objections: knownIssues.concat(findings as unknown as Record<string, unknown>[]).map((item, index) => {
      const issue = item as Record<string, unknown>;
      return {
        id: `${raw.task_id}-${index + 1}`,
        from: String(issue.severity ?? 'B06'),
        reason: String(issue.message ?? ''),
        status: 'open' as const,
        created_at: String(raw.finished_at ?? ''),
      };
    }),
    attempts: (Array.isArray(raw.attempts) ? raw.attempts : []).map((item) => {
      const attempt = item as Record<string, unknown>;
      const fault = attempt.fault as Record<string,unknown> | undefined;
      const state = String(attempt.state ?? '');
      const result = state === 'SUCCEEDED' ? 'success' : state === 'RUNNING' ? 'running' : 'failure';
      return {
        attempt_id: asNumber(attempt.attempt_id),
        retry_count: asNumber(attempt.retry_count),
        started_at: String(attempt.started_at ?? ''),
        finished_at: attempt.finished_at ? String(attempt.finished_at) : null,
        result: result as 'success' | 'failure' | 'running',
        note: attempt.reason ? String(attempt.reason) : undefined,
        fault: fault && typeof fault.code === 'string' ? {
          code: fault.code, action: String(fault.action ?? ''), evidence_ref: String(fault.evidence_ref ?? ''),
          stage: String(fault.stage ?? ''),
        } : undefined,
        repair_job: typeof attempt.repair_job === 'string' && /^[a-f0-9]{32}$/.test(attempt.repair_job)
          ? attempt.repair_job : undefined,
        progress: phases(attempt.progress),
      };
    }),
    blocked_reason: raw.blocked_reason ? String(raw.blocked_reason) : null,
    error: raw.error ? String(raw.error) : null,
    source,
    block_id: raw.block_id ? String(raw.block_id) : undefined,
    role_id: raw.role_id ? String(raw.role_id) : undefined,
    capability: raw.capability ? String(raw.capability) : undefined,
    priority: raw.priority ? String(raw.priority) : undefined,
    inputs: asStringArray(raw.inputs),
    planned_outputs: Array.isArray(raw.outputs) ? asStringArray(raw.outputs) : undefined,
    design_refs: asStringArray(raw.design_refs),
    req_refs: asStringArray(raw.req_refs),
    acceptance: asStringArray(raw.acceptance),
    required_test_ids: asStringArray(raw.required_test_ids),
    candidate_commit: raw.candidate_commit ? String(raw.candidate_commit) : null,
    logs: (Array.isArray(raw.logs) ? raw.logs : []).map((item) => {
      const log = item as Record<string, unknown>;
      return { name: String(log.name ?? ''), sha256: String(log.sha256 ?? '') };
    }),
    duration_seconds: typeof raw.duration_seconds === 'number' ? raw.duration_seconds : null,
    started_at: raw.started_at ? String(raw.started_at) : null,
    finished_at: raw.finished_at ? String(raw.finished_at) : null,
    review,
  };
}

function errorMessage(raw: unknown, fallback: string): string {
  const error = (raw as { error?: unknown } | null)?.error;
  if (typeof error === 'string') return error;
  if (error && typeof error === 'object') {
    const structured = error as { code?: string; message?: string; current_revision?: number; details?: { findings?: string[] } };
    const revision = structured.current_revision ? `（当前 v${structured.current_revision}）` : '';
    const findings = structured.details?.findings?.slice(0, 3).join('。');
    return `${structured.message || fallback}${revision}${findings ? `。${findings}` : ''}`;
  }
  return fallback;
}

async function fetchJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal, headers: { Accept: 'application/json' } });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      detail = errorMessage(body, detail);
    } catch {
      // 非 JSON 错误体：保留状态码描述
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

async function postJson<T>(url: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, {
    method: 'POST',
    signal,
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const raw = await response.json();
      detail = errorMessage(raw, detail);
    } catch {
      // 非 JSON 错误体：保留状态码描述
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export interface PatchPlanResult {
  plan: { plan_id: string; plan_version: string; task_count: number; revision?: number };
  previous_plan_id: string;
  revision: number;
}

type PlanTaskDocument = Record<string, unknown> & { task_id: string };

export interface PlanSourceSpec {
  title: string;
  spec_version: string;
  contract_version: string;
  requirements: { req_id: string; title: string; description: string }[];
  design_entries: { design_id: string; module: string; rule: string; req_refs: string[] }[];
}

interface PlanDocument {
  revision?: number;
  tasks: PlanTaskDocument[];
  source_spec?: PlanSourceSpec;
  decomposition_meta?: DecompositionMeta;
  topological_order?: string[];
}

export class PlanRevisionConflict extends Error {
  readonly expectedRevision: number;
  readonly currentRevision: number;

  constructor(message: string, expectedRevision: number, currentRevision: number) {
    super(message);
    this.name = 'PlanRevisionConflict';
    this.expectedRevision = expectedRevision;
    this.currentRevision = currentRevision;
  }
}

export async function fetchPlanDocument(baseUrl: string, planId: string, latest = false, signal?: AbortSignal) {
  const base = baseUrl.replace(/\/+$/, '');
  const current = await fetchJson<{ plan?: { plan_id: string; document?: PlanDocument } }>(
    `${base}/api/task-plans/${encodeURIComponent(planId)}${latest ? '?latest=true' : ''}`,
    signal,
  );
  const plan = current.plan;
  const document = plan?.document;
  if (!plan || !document || !Array.isArray(document.tasks)) {
    throw new Error('计划详情缺少任务列表');
  }
  return { ...document, planId: plan.plan_id, revision: document.revision ?? 1 };
}

export async function fetchLatestPlan(baseUrl: string, planId: string) {
  const plan = await fetchPlanDocument(baseUrl, planId, true);
  return { ...plan, tasks: plan.tasks.map((task) => mapSnapshotTask(task)) };
}

export async function createTaskRunFromPlan(baseUrl: string, planId: string): Promise<{ run: RunSnapshot }> {
  const base = baseUrl.replace(/\/+$/, '');
  return postJson(`${base}/api/task-runs`, { plan_id: planId });
}

/** C-1b：整份提交任务列表；revision 先从计划详情读取，CAS 失败由后端返回 409。 */
export async function patchPlan(
  baseUrl: string,
  planId: string,
  body: { tasks: Task[]; reason?: string },
): Promise<PatchPlanResult> {
  const base = baseUrl.replace(/\/+$/, '');
  const encoded = encodeURIComponent(planId);
  const document = await fetchPlanDocument(baseUrl, planId);
  const expectedRevision = document.revision;
  // 任务快照的 outputs 是运行工件，计划文档的 outputs 是声明的路径。
  const originals = new Map(document.tasks.map((task) => [task.task_id, task]));
  const tasks = body.tasks.map((draft) => {
    const original = originals.get(draft.task_id);
    const fields = original ? mapSnapshotTask(original) : null;
    const edits = taskContentKeys
      .filter((key) => draft[key] !== undefined && (!fields || !taskFieldMatches(draft, fields, key)))
      .map((key) => [key === 'planned_outputs' ? 'outputs' : key, draft[key]]);
    const template = document.tasks.find((task) => task.role_id === draft.role_id && task.capability === draft.capability);
    const definition = original ?? {
      task_id: draft.task_id,
      node_type: draft.node_type ?? 'task',
      project_id: template?.project_id,
      block_id: draft.block_id,
      role_id: draft.role_id,
      capability: draft.capability,
      spec_version: draft.spec_version,
      contract_version: draft.contract_version,
      req_refs: draft.req_refs,
      design_refs: draft.design_refs,
      timeout: template?.timeout,
      retry_budget: template?.retry_budget,
      escalation_target: template?.escalation_target,
      write_scope: draft.write_scope,
    };
    return { ...definition, ...Object.fromEntries(edits), depends_on: draft.depends_on };
  });
  const response = await fetch(`${base}/api/task-plans/${encoded}`, {
    method: 'PATCH',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...body, tasks, expected_revision: expectedRevision }),
  });
  if (!response.ok) {
    const raw = await response.json().catch(() => null) as {
      error?: { code?: string; current_revision?: number };
    } | null;
    const detail = errorMessage(raw, `${response.status} ${response.statusText}`);
    const error = raw?.error;
    if (response.status === 409 && error?.code === 'REVISION_CONFLICT'
      && typeof error.current_revision === 'number' && Number.isInteger(error.current_revision)) {
      throw new PlanRevisionConflict(detail, expectedRevision, error.current_revision);
    }
    throw new Error(detail);
  }
  return (await response.json()) as PatchPlanResult;
}

export async function fetchLlmConfig(baseUrl: string): Promise<LlmConfigStatus> {
  const base = baseUrl.replace(/\/+$/, '');
  const response = await fetchJson<{ llm: LlmConfigStatus }>(`${base}/api/llm/config`);
  return response.llm;
}

export async function updateLlmConfig(
  baseUrl: string,
  config: Partial<Pick<LlmConfigStatus, 'base_url' | 'model' | 'enabled' | 'timeout_seconds' | 'max_output_tokens' | 'extra_body'>>
    & { api_key?: string },
): Promise<LlmConfigStatus> {
  const base = baseUrl.replace(/\/+$/, '');
  const response = await postJson<{ llm: LlmConfigStatus }>(`${base}/api/llm/config`, config);
  return response.llm;
}

export async function createTaskRunFromDiscussion(
  baseUrl: string,
  discussionRunId: string,
  deliveryType?: CreateRunFromSpecConfig["deliveryType"],
): Promise<{ plan: { plan_id: string; plan_version: string; task_count: number }; run: RunSnapshot; source: Record<string, any> }> {
  const base = baseUrl.replace(/\/+$/, '');
  return postJson(`${base}/api/task-runs/from-discussion`, { discussion_run_id: discussionRunId, delivery_type: deliveryType });
}

export async function createTaskRunFromSpec(config: CreateRunFromSpecConfig): Promise<{
  plan: { plan_id: string; plan_version: string; task_count: number };
  run: RunSnapshot;
  decomposition_meta?: DecompositionMeta;
}> {
  const base = config.baseUrl.replace(/\/+$/, '');
  const body: Record<string, string> = {
    decomposition_mode: config.decompositionMode || 'base',
    delivery_type: config.deliveryType || 'exe',
  };
  if (config.specPath?.trim()) body.spec_path = config.specPath.trim();
  if (config.specText?.trim()) body.spec_text = config.specText;
  if (config.discussionRunId?.trim()) body.discussion_run_id = config.discussionRunId.trim();
  const endpoint = config.discussionRunId?.trim()
    ? '/api/task-runs/from-discussion'
    : '/api/task-runs/from-spec';
  return postJson(`${base}${endpoint}`, body);
}

export async function controlTaskRun(
  config: TaskApiConfig,
  action: 'step' | 'run',
  maxSteps = 200,
  signal?: AbortSignal,
  maxParallel: 1 | 2 = 2,
): Promise<void> {
  const base = config.baseUrl.replace(/\/+$/, '');
  const runId = encodeURIComponent(config.runId);
  await postJson(`${base}/api/task-runs/${runId}/${action}`,
    action === 'run' ? { max_steps: maxSteps, max_parallel: maxParallel } : {}, signal);
}

export async function recoverTask(config: TaskApiConfig, taskId: string, signal: AbortSignal, attempt?: number): Promise<void> {
  const base = config.baseUrl.replace(/\/+$/, '');
  await postJson(`${base}/api/task-runs/${encodeURIComponent(config.runId)}/recover`,
    { task_id: taskId, confirmed_timeout_attempt: attempt }, signal);
}

export function createProgramRun(config: TaskApiConfig): Promise<{ run: Pick<RunSnapshot, 'run_id' | 'status'> }> {
  const base = config.baseUrl.replace(/\/+$/, '');
  return postJson(`${base}/api/task-runs/${encodeURIComponent(config.runId)}/program-run`, {});
}

export type TaskRunControlAction = 'pause' | 'resume' | 'abort';

export function changeTaskRunControl(
  config: TaskApiConfig,
  action: TaskRunControlAction,
  signal?: AbortSignal,
): Promise<{ run: { run_id: string; status: string } }> {
  const base = config.baseUrl.replace(/\/+$/, '');
  const runId = encodeURIComponent(config.runId);
  return postJson(`${base}/api/task-runs/${runId}/${action}`, {}, signal);
}

export interface RunEventsResult {
  run_id: string;
  events: RunEvent[];
}

/**
 * 增量拉取事件：后端 `/events?after=<sequence>` 只返回序号之后的新事件。
 * 监控循环用它替代全量事件请求，避免每次轮询都重复拉取整条事件流。
 */
export async function fetchRunEvents(
  config: TaskApiConfig,
  after: number,
  signal?: AbortSignal,
): Promise<RunEventsResult> {
  const base = config.baseUrl.replace(/\/+$/, '');
  const runId = encodeURIComponent(config.runId);
  const query = new URLSearchParams({ limit: '1000' });
  if (after >= 0) query.set('after', String(after));
  return fetchJson<RunEventsResult>(`${base}/api/task-runs/${runId}/events?${query}`, signal);
}

/**
 * 触发后端按事件流重放状态，并与当前快照比对；返回一致性结果。
 *
 * B02 的响应形如 `{"replay": {...}}`，这里统一解包，避免调用方误读顶层字段
 * （曾因未解包导致回放校验永远被判为不一致）。
 */
export async function replayTaskRun(config: TaskApiConfig, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const base = config.baseUrl.replace(/\/+$/, '');
  const runId = encodeURIComponent(config.runId);
  const response = await postJson<{ replay?: Record<string, unknown> }>(
    `${base}/api/task-runs/${runId}/replay`,
    {},
    signal,
  );
  return response.replay ?? response;
}

/**
 * 断点恢复：由后端从持久化状态重建该运行。
 *
 * B02 的响应形如 `{"restore": {...}}`，同样在此解包。
 */
export async function restoreTaskRun(config: TaskApiConfig, signal?: AbortSignal): Promise<Record<string, unknown>> {
  const base = config.baseUrl.replace(/\/+$/, '');
  const runId = encodeURIComponent(config.runId);
  const response = await fetchJson<{ restore?: Record<string, unknown> }>(
    `${base}/api/task-runs/${runId}/restore`,
    signal,
  );
  return response.restore ?? response;
}

/**
 * 拉取任务快照与事件。工作台直接用快照中的依赖绘图。
 *
 * `afterSequence` 未提供时做全量加载；提供时只增量拉取该序号之后的事件。
 */
export async function fetchTaskRun(
  config: TaskApiConfig,
  signal?: AbortSignal,
  afterSequence?: number,
): Promise<TaskApiResult> {
  const base = config.baseUrl.replace(/\/+$/, '');
  const runId = encodeURIComponent(config.runId);
  const [snapshotResponse, eventsResponse] = await Promise.all([
    fetchJson<{ run: RunSnapshot }>(`${base}/api/task-runs/${runId}`, signal),
    afterSequence === undefined
      ? fetchJson<{ events: RunEvent[] }>(`${base}/api/task-runs/${runId}/events?limit=5000`, signal)
      : fetchRunEvents(config, afterSequence, signal),
  ]);
  const run = snapshotResponse.run;
  if (!run || !Array.isArray(run.tasks)) {
    throw new Error('后端返回的 run 快照缺少 tasks 字段');
  }
  const tasks = run.tasks.map((item) => {
    const merged = { ...item, input_snapshot: run.input_snapshot };
    return mapSnapshotTask(merged, 'real');
  });
  return {
    tasks,
    meta: {
      run_id: run.run_id,
      plan_id: run.plan_id,
      plan_version: run.plan_version,
      spec_version: run.spec_version,
      contract_version: run.contract_version,
      input_snapshot: run.input_snapshot,
      project_id: run.project_id,
      status: run.status,
      completed: run.completed,
      total: run.total,
      source_discussion_run_id: run.source_discussion_run_id,
      execution_mode: run.execution_mode,
      delivery_type: run.delivery_type,
      delivery_entry: run.delivery_entry,
      package_url: run.package_url,
      manifest_url: run.manifest_url,
      notes_url: run.notes_url,
      runtime: run.runtime,
      deliverable_url: run.deliverable_url && /^https?:\/\//i.test(base)
        ? new URL(run.deliverable_url, base).href
        : run.deliverable_url,
      delivery_package: run.delivery_package && {
        ...run.delivery_package,
        url: /^https?:\/\//i.test(base) ? new URL(run.delivery_package.url, base).href : run.delivery_package.url,
      },
    },
    events: eventsResponse.events ?? [],
  };
}

/** 用事件流把 DAG 节点状态覆盖为「当前视图」，用于回放演示。 */
export function statusFromEvents(events: RunEvent[]): Record<string, TaskStatus> {
  const map: Record<string, TaskStatus> = {};
  const transitions: Record<string, TaskStatus> = {
    TASK_READY: 'READY',
    TASK_DISPATCHED: 'RUNNING',
    TASK_STARTED: 'RUNNING',
    TASK_OUTPUT_SUBMITTED: 'REVIEWING',
    TASK_REVIEW_REQUESTED: 'REVIEWING',
    TASK_ACCEPTED: 'SUCCEEDED',
    TASK_COMPLETED: 'SUCCEEDED',
    TASK_REJECTED: 'FAILED',
    TASK_RETRY_SCHEDULED: 'RETRYING',
    TASK_BLOCKED: 'BLOCKED',
    TASK_FAILED: 'FAILED',
  };
  for (const event of events) {
    const target = transitions[event.type];
    if (event.task_id && target) map[event.task_id] = target;
  }
  return map;
}
