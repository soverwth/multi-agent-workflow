/**
 * B05 工作台接口适配层
 *
 * 只读取 B02 已经提供的 HTTP 接口，不在前端生成任何项目、需求或执行结果。
 * 覆盖：
 *   GET  /api/runs                     讨论运行列表（历史项目 / 项目总览）
 *   GET  /api/runs/{id}                讨论详情（需求分析与人工确认）
 *   POST /api/runs                     提交项目想法，创建讨论运行
 *   GET  /api/runs/{id}/design-spec    设计规格（规格与计划）
 *   GET  /api/task-runs                任务运行列表（项目进度 / 历史项目）
 */

export interface RequirementItem {
  req_id: string;
  title?: string;
  description: string;
  actor?: string;
  preconditions?: string[];
  main_flow?: string[];
  exception_flows?: string[];
  acceptance: string | string[];
  constraints?: string | string[];
  priority?: string;
  status?: string;
}

export interface PrdVersion {
  archive_sha256?: string;
  revision: number;
  r1_id?: string | null;
  parent_r1_id?: string | null;
  sha256?: string | null;
  status: string;
  generation_source: string;
  confirmed_by: string[];
  edited_at: string;
  note: string;
}

export interface PrdDocument extends PrdVersion {
  schema_version: 'prd.v1';
  run_id: string;
  title: string;
  updated_at?: string;
  overview: {
    idea: string;
    constraints: string;
    problem: string;
    assumptions: string[];
  };
  proposal: Record<string, unknown>;
  requirements: RequirementItem[];
  open_questions: string[];
  versions: PrdVersion[];
}

export interface UpdatePrdPayload {
  expected_revision: number;
  title: string;
  overview: {
    constraints: string;
    problem: string;
    assumptions: string[];
  };
  proposal: string | Record<string, unknown>;
  requirements: RequirementItem[];
  open_questions: string[];
  note?: string;
}

export interface ExportArtifact {
  filename: string;
  mime: string;
  content: string;
}

export interface R1Result {
  requirements: RequirementItem[];
  confirmed_by: string[];
  version?: string;
  r1_id?: string;
  revision?: number;
  parent_r1_id?: string | null;
  sha256?: string;
  decision_refs?: string[];
  [key: string]: unknown;
}

export type SpecificationBlock =
  | { kind: 'paragraph'; text: string }
  | { kind: 'list'; title: string; items: string[]; ordered: boolean }
  | { kind: 'table'; title: string; columns: string[]; rows: string[][] };

export interface SpecificationSection {
  title: string;
  requirement_id?: string;
  blocks: SpecificationBlock[];
  sections: SpecificationSection[];
}

export interface SpecificationDocument {
  title: string;
  summary: string;
  filename: string;
  sections: SpecificationSection[];
  markdown: string;
}

export interface SpecificationReview {
  run_id: string;
  prd: PrdDocument;
  requirements: SpecificationDocument;
  brief?: SpecificationDocument;
  standard?: SpecificationDocument;
  design: SpecificationDocument | null;
  design_baseline: Record<string, unknown> | null;
  completion_check?: CompletionCheck | null;
}

export interface CompletionBlocker {
  type?: string;
  code?: string;
  issue_id?: string;
  objection_id?: string;
  severity?: string;
  message?: string;
}

export interface SemanticReviewResult {
  semantic_status?: string;
  status?: string;
  summary?: string;
  risks?: (string | Record<string, unknown>)[];
  signoffs?: Record<string, unknown>[];
  reviewed_sha256?: string;
  review_source?: string;
  [key: string]: unknown;
}

export interface SemanticRiskAcceptance {
  accepted_risk_ids?: string[];
  remaining_risk_ids?: string[];
  reason?: string;
  decided_by?: string;
  decided_at?: string;
  reviewed_sha256?: string;
  r1_sha256?: string;
  risk_count?: number;
}

export interface CompletionCheck {
  schema_version?: string;
  ready: boolean;
  requirements_count?: number;
  blockers?: CompletionBlocker[];
  accepted_risks?: Record<string, unknown>[];
  accepted_items?: Record<string, unknown>[];
  deferred_items?: Record<string, unknown>[];
  pending_issues?: Record<string, unknown>[];
  semantic_review?: {
    semantic_status?: string;
    risk_ids?: string[];
    accepted_risk_ids?: string[];
    remaining_risk_ids?: string[];
    reviewed_sha256?: string;
  } | null;
  binding?: Record<string, unknown>;
  spec_quality?: { passed?: boolean; failed_checks?: string[] };
}

export interface DiscussionBudgetView {
  batch_index?: number;
  batch_round_limit?: number;
  batch_rounds_used?: number;
  cumulative_rounds_used?: number;
  cumulative_round_limit?: number;
  proposal_revisions_used?: number;
  proposal_revision_limit?: number;
  model_calls_used?: number | null;
  model_call_limit?: number;
  elapsed_seconds?: number;
  time_limit_seconds?: number;
  remaining_rounds?: number;
  stop_reason?: string | null;
  stop_detail?: string | null;
  no_progress_rounds?: number;
  appends?: {
    batch_index?: number;
    rounds?: number;
    new_max_rounds?: number;
    reason?: string;
    appended_at?: string;
    cumulative_rounds_used?: number;
  }[];
}

export interface DiscussionClaim {
  claim_id: string;
  role: string;
  claim: string;
  reason?: string;
  evidence?: string;
  impact?: string;
  round?: number;
}

export interface DiscussionObjection {
  objection_id: string;
  raised_by: string;
  target_id?: string;
  content: string;
  evidence?: string;
  category?: string;
  severity?: string;
  status?: string;
  response?: string;
  verification_needed?: string;
  guidance?: {
    plain_summary: string;
    proposal: string;
    check: string;
    generation_source: string;
  };
}

export interface IssueHistoryEntry {
  at?: string;
  action?: string;
  action_label?: string;
  by?: string;
  from_status?: string;
  to_status?: string;
  reason?: string;
  impact?: string;
  blocking?: boolean;
  request_event_id?: string;
  review?: IssueReviewResult | null;
}

export interface IssueReviewResult {
  decision?: 'approved' | 'rejected' | string;
  reason?: string;
  reviewer?: string;
  reviewer_substituted?: boolean;
  review_source?: string;
  conditions?: string[];
  reviewed_at?: string;
}

export interface DiscussionIssue {
  issue_id: string;
  objection_id?: string;
  source?: string;
  req_refs?: string[];
  status: 'pending' | 'in_review' | 'pending_review' | 'resolved' | 'accepted_risk' | 'deferred' | string;
  content: string;
  original_content?: string;
  edited_content?: string;
  category?: string;
  severity?: string;
  raised_by?: string;
  target_id?: string;
  evidence?: string;
  round?: number;
  guidance?: {
    plain_summary: string;
    proposal: string;
    check: string;
    generation_source: string;
  } | null;
  verification?: string;
  resolution?: string;
  resolved_by?: string;
  updated_at?: string;
  blocking?: boolean;
  issue_version?: number;
  history?: IssueHistoryEntry[];
  proposed_change?: string;
  review_reason?: string;
  reviewer?: string;
  reviewer_substituted?: boolean;
  last_review?: IssueReviewResult | null;
  impact?: string;
  accepted_by?: string;
  evidence_history?: { round?: number; evidence?: string }[];
  rounds_seen?: number[];
  legacy_status?: string;
  legacy_source?: string;
}

export type IssueAction = 'revise' | 'accept' | 'defer' | 'resolved' | 'deferred' | 'edit';

export interface IssueDecision {
  issue_id: string;
  action: IssueAction;
  resolution?: string;
  content?: string;
  verification?: string;
  impact?: string;
  reviewer?: string;
  blocking?: boolean;
  expected_version?: number;
}

export interface AppendDiscussionPayload {
  expected_event_id?: string;
  rounds: number;
  reason: string;
}

export interface ContinueWithIssuesPayload {
  expected_event_id?: string;
  issues: IssueDecision[];
}

export interface DiscussionSignoff {
  role: string;
  stance: string;
  reason?: string;
}

export interface VisualHistoryEntry {
  change_id: string;
  action: string;
  reason?: string;
  time?: string;
  added_claims?: string[];
  removed_claims?: string[];
  added_objections?: string[];
  removed_objections?: string[];
  before?: DiscussionVisualSnapshot;
  after?: DiscussionVisualSnapshot;
}

interface DiscussionVisualSnapshot {
  claims?: DiscussionClaim[];
  objections?: DiscussionObjection[];
  stances?: DiscussionSignoff[];
}

export interface DiscussionScopeDecision {
  objection_ids: string[];
  disposition: 'adopt' | 'defer';
  change: string;
  check: string;
}

export interface ScorecardItem {
  dimension: string;
  score: number;
  reason: string;
  stage: string;
}

export interface ClarificationHistoryItem {
  round: number;
  answer?: string | null;
  questions: string[];
  generation_source?: string;
  time?: string;
}

export interface VisualizationData {
  visual_history: VisualHistoryEntry[];
  scorecard: ScorecardItem[];
  clarification_history: ClarificationHistoryItem[];
}

export interface Blackboard {
  needs_more_context?: boolean;
  idea?: string;
  constraints?: string;
  problem?: string;
  assumptions?: string[];
  claims?: DiscussionClaim[];
  objections?: DiscussionObjection[];
  decisions?: {
    decision_id?: string;
    decided_by?: string;
    content?: string;
    response?: string;
    writeback?: string;
    applied_to?: string;
    source_message_id?: string;
    time?: string;
  }[];
  open_questions?: string[];
  proposal_draft?: string;
  user_context?: string[];
  discussion_scope?: {
    scope: string;
    decisions: DiscussionScopeDecision[];
  };
  signoffs?: DiscussionSignoff[];
  requirements_draft?: {
    requirements?: RequirementItem[];
    generation_source?: string;
    open_questions?: string[];
    needs_detail?: boolean;
    scope?: { goals?: string[]; out_of_scope?: string[]; open_questions?: string[] };
  } | null;
  r1?: R1Result | null;
  discussion_issues?: DiscussionIssue[];
  completion_check?: CompletionCheck | null;
  semantic_review?: SemanticReviewResult | null;
  semantic_risk_acceptance?: SemanticRiskAcceptance | null;
  design_refinement?: Record<string, unknown> | null;
  visual_history?: VisualHistoryEntry[];
  scorecard?: ScorecardItem[];
  clarification_history?: ClarificationHistoryItem[];
}

export interface DiscussionEvent {
  event_id?: string;
  sequence?: number;
  type?: string;
  time?: string;
  stage?: string;
  status?: string;
  after?: { stage: string; status: string; round: number };
  payload?: Record<string, unknown> & { message_id?: string; responses?: RoundtableReply[] };
}

export interface DiscussionRun {
  run_id: string;
  idea: string;
  constraints?: string;
  scenario?: string;
  stage: string;
  status: string;
  round?: number;
  max_rounds?: number;
  created_at?: string;
  updated_at?: string;
  blackboard?: Blackboard;
  budget?: DiscussionBudgetView;
  latest_consensus?: {
    reason?: string;
    open_count?: number;
    high_count?: number;
    needs_human?: boolean;
    can_proceed?: boolean;
  } | null;
  failure?: { message?: string; stage?: string } | null;
  events?: DiscussionEvent[];
}

export interface TaskRunSummary {
  run_id: string;
  case_title?: string;
  plan_id?: string;
  plan_version?: string;
  plan_title?: string | null;
  project_id?: string;
  source_discussion_run_id?: string | null;
  status?: string;
  execution_mode?: string | null;
  active_tasks?: number;
  created_at?: string;
  updated_at?: string;
}

/** E-1 观测记录：讨论侧与任务侧共用同一 schema（docs/OBSERVATION.md）。 */
export interface Observation {
  obs_id: string;
  run_id: string;
  seq: number;
  subject_type: 'run' | 'stage' | 'task' | 'agent' | 'model_call';
  subject_id: string;
  obs_type: 'state_change' | 'input' | 'output' | 'error' | 'metric';
  occurred_at: string;
  stage?: string | null;
  context: {
    plan_version?: string | null;
    input_snapshot?: string | null;
    attempt_id?: number | null;
    baseline_sha256?: string | null;
  };
  payload: Record<string, unknown>;
}

/** E-1 模型调用（一等主体）。 */
export interface ModelCall {
  call_id: string;
  run_id: string;
  seq: number;
  attempt_id?: number | null;
  node_id: string;
  role: string;
  provider: string;
  model: string;
  input_hash: string;
  input_snapshot?: string | null;
  output_hash?: string | null;
  usage: { input_tokens: number; output_tokens: number } | null;
  latency_ms: number;
  status: 'success' | 'budget_exhausted' | 'needs_input' | 'failed';
  error_code?: string | null;
  occurred_at: string;
}

export interface ExecutionMessageRequest {
  task_id: string;
  peer_task_id?: string;
  action?: RoundtableAction;
  text: string;
}

export function listExecutionMessages(baseUrl: string, runId: string, signal?: AbortSignal):
Promise<{ messages: ConversationMessage[] }> {
  return fetchJson(`${baseOf(baseUrl)}/api/task-runs/${encodeURIComponent(runId)}/roundtable`, signal);
}

export function sendExecutionMessage(baseUrl: string, runId: string, request: ExecutionMessageRequest):
Promise<{ queued: boolean; message: ConversationMessage; pending_count: number }> {
  return postJson(`${baseOf(baseUrl)}/api/task-runs/${encodeURIComponent(runId)}/roundtable`, request);
}

export interface ObservationQuery {
  subject?: Observation['subject_type'];
  after?: number;
  limit?: number;
}

export interface CreateDiscussionPayload {
  idea: string;
  constraints?: string;
  scenario?: string;
  max_rounds?: number;
}

export interface ConversationMessage {
  message_id: string;
  run_id: string;
  stage?: string | null;
  role: string;
  kind?: 'user' | 'roundtable' | 'agent_reply';
  action?: RoundtableAction | null;
  target_role?: string | null;
  opponent_role?: string | null;
  ref_id?: string | null;
  group_id?: string | null;
  content: string;
  created_at: string;
  consumed_at?: string | null;
  applied_to?: string | null;
}

export type RoundtableAction = 'call_on' | 'follow_up' | 'demand_evidence' | 'debate';

export interface RoundtableRequest {
  action: RoundtableAction;
  text: string;
  target_role?: string;
  opponent_role?: string;
  ref_id?: string;
}

export type DiscussionMessageRequest = RoundtableRequest | { action?: undefined; text: string };

export interface DiscussionMessageReceipt {
  queued: true;
  message_id: string;
  pending_count: number;
  message: ConversationMessage;
}

export interface RoundtableReply {
  role: string;
  reply?: string;
  error?: string;
  generation_source?: string;
}

async function fetchJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, { signal, headers: { Accept: 'application/json' } });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const body = (await response.json()) as { error?: string };
      if (body?.error) detail = body.error;
    } catch {
      // 非 JSON 错误体：保留状态码
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

async function sendJson<T>(url: string, method: 'POST' | 'PATCH', body: unknown): Promise<T> {
  const response = await fetch(url, {
    method,
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const data = (await response.json()) as { error?: string };
      if (data?.error) detail = data.error;
    } catch {
      // 非 JSON 错误体：保留状态码
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

async function postJson<T>(url: string, body: unknown): Promise<T> {
  return sendJson(url, 'POST', body);
}

function baseOf(baseUrl: string): string {
  return baseUrl.replace(/\/+$/, '');
}

export interface HistoryRecordRef {
  kind: 'discussion' | 'task';
  run_id: string;
}

export interface HistoryDeleteResult {
  deleted: HistoryRecordRef[];
  missing: HistoryRecordRef[];
  failed: (HistoryRecordRef & { status: number; error: string })[];
}

export interface ArchivedDocument {
  kind: 'contract' | 'evidence';
  path: string;
  url: string;
}

export interface ArchivedRun {
  title: string;
  run_id: string;
  source_discussion_run_id: string | null;
  process_url: string;
  delivery_url: string;
  documents?: ArchivedDocument[];
}

export function listArchivedRuns(baseUrl: string, signal?: AbortSignal): Promise<{ archives: ArchivedRun[] }> {
  return fetchJson(`${baseOf(baseUrl)}/api/history/archives`, signal);
}

export function deleteHistory(baseUrl: string, entries: HistoryRecordRef[]): Promise<HistoryDeleteResult> {
  return postJson(`${baseOf(baseUrl)}/api/history/delete`, { entries });
}

/** 讨论运行列表：项目总览与历史项目的数据源。 */
export function listDiscussionRuns(baseUrl: string, signal?: AbortSignal): Promise<{ runs: DiscussionRun[] }> {
  return fetchJson(`${baseOf(baseUrl)}/api/runs`, signal);
}

/** 单个讨论运行详情：需求分析与人工确认结果。 */
export function getDiscussionRun(
  baseUrl: string,
  runId: string,
  signal?: AbortSignal,
): Promise<{ run: DiscussionRun; supports_resume_only?: boolean }> {
  return fetchJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}`, signal);
}

/** 项目主理人提交项目想法，创建讨论运行（真实写入 B02，前端不伪造）。 */
export function createDiscussionRun(
  baseUrl: string,
  payload: CreateDiscussionPayload,
): Promise<{ run: DiscussionRun }> {
  return postJson(`${baseOf(baseUrl)}/api/runs`, payload);
}

/** 统一的 PRD 读模型：页面展示、编辑和导出均使用这一结构。 */
export function getPrdDocument(
  baseUrl: string,
  runId: string,
  signal?: AbortSignal,
): Promise<{ prd: PrdDocument }> {
  return fetchJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/prd`, signal);
}

/** 用户保存修改时生成新版本；expected_revision 提供并发冲突保护。 */
export function updatePrdDocument(
  baseUrl: string,
  runId: string,
  payload: UpdatePrdPayload,
): Promise<{ run: DiscussionRun; prd: PrdDocument }> {
  return sendJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/prd`, 'PATCH', payload);
}

/** 导出独立 PRD，不包含讨论事件、流程伪代码或执行日志。 */
export function exportDiscussion(base: string, runId: string, revision: number): Promise<ExportArtifact> {
  return postJson(baseOf(base)+'/api/runs/'+encodeURIComponent(runId)+'/export-discussion', { revision });
}

export function exportPrdDocument(
  baseUrl: string,
  runId: string,
  format: 'markdown' | 'json' = 'markdown',
): Promise<ExportArtifact> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/export-prd`, { format });
}

/** 由讨论结论生成的设计规格。 */
export function getDesignSpec(
  baseUrl: string,
  runId: string,
  signal?: AbortSignal,
): Promise<{ design_spec: Record<string, unknown>; source_run_id: string }> {
  return fetchJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/design-spec`, signal);
}

export interface DesignDecisionOverridePayload {
  value?: unknown;
  reason?: string;
  resolution?: string;
  reset?: boolean;
}

export interface DesignDecisionUpdate {
  design_spec: Record<string, unknown>;
  baseline: Record<string, unknown> | null;
}

/** 人工覆盖确定性消歧裁决；reset=true 时恢复默认裁决。 */
export function overrideDesignDecision(
  baseUrl: string,
  runId: string,
  decisionId: string,
  payload: DesignDecisionOverridePayload,
): Promise<DesignDecisionUpdate> {
  return sendJson(
    `${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/design-decisions/${encodeURIComponent(decisionId)}`,
    'PATCH',
    payload,
  );
}

export function resetDesignDecision(
  baseUrl: string,
  runId: string,
  decisionId: string,
): Promise<DesignDecisionUpdate> {
  return overrideDesignDecision(baseUrl, runId, decisionId, { reset: true, reason: '恢复默认裁决' });
}

export function getSpecificationReview(baseUrl: string, runId: string, signal?: AbortSignal): Promise<SpecificationReview> {
  return fetchJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/specification-review`, signal);
}

/** 推进讨论到下一个控制点（阶段边界 / 诚实停止）。 */
export function advanceDiscussion(baseUrl: string, runId: string): Promise<{ run: DiscussionRun }> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/until-control-point`, {});
}

export function stepDiscussion(baseUrl: string, runId: string, eventId?: string, decision?: string): Promise<{ run: DiscussionRun }> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/step`, { expected_event_id: eventId, decision });
}

export function pauseDiscussion(baseUrl: string, runId: string): Promise<{ run: DiscussionRun }> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/pause`, {});
}

export function resumeDiscussion(baseUrl: string, runId: string): Promise<{ run: DiscussionRun }> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/resume`, {});
}

export function recoverDiscussion(baseUrl: string, runId: string, eventId: string, resumeOnly = false): Promise<{ run: DiscussionRun }> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/recover`, { expected_event_id: eventId, resume_only: resumeOnly });
}

export function updateDiscussionMaxRounds(baseUrl: string, runId: string, maxRounds: number): Promise<{ run: DiscussionRun }> {
  return sendJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/max-rounds`, 'PATCH', { max_rounds: maxRounds });
}

export function listDiscussionIssues(baseUrl: string, runId: string, signal?: AbortSignal): Promise<{
  run_id: string;
  issues: DiscussionIssue[];
  open_count: number;
  round: number;
  max_rounds: number;
  stop_reason?: string | null;
  budget?: DiscussionBudgetView;
}> {
  return fetchJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/issues`, signal);
}

export function getDiscussionReadiness(baseUrl: string, runId: string, signal?: AbortSignal): Promise<{
  completion_check: CompletionCheck;
}> {
  return fetchJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/readiness`, signal);
}

export interface SemanticRiskAcceptPayload {
  risk_ids: string[];
  reason: string;
}

export interface SemanticRiskAcceptResult {
  design_spec: Record<string, unknown>;
  acceptance: SemanticRiskAcceptance;
  completion_check: CompletionCheck;
}

export function acceptSemanticRisks(
  baseUrl: string,
  runId: string,
  payload: SemanticRiskAcceptPayload,
): Promise<SemanticRiskAcceptResult> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/semantic-risks/accept`, payload);
}

export interface InterventionEntry {
  sequence?: number;
  time?: string;
  type: string;
  actor?: string;
  title?: string;
  detail?: string;
  reason?: string;
  payload?: Record<string, unknown>;
}

export function getInterventionLog(
  baseUrl: string,
  runId: string,
  signal?: AbortSignal,
): Promise<{ run_id: string; interventions: InterventionEntry[] }> {
  return fetchJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/interventions`, signal);
}

export function appendDiscussion(
  baseUrl: string,
  runId: string,
  payload: AppendDiscussionPayload,
): Promise<{ run: DiscussionRun }> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/append`, { ...payload, resume_only: true });
}

export function continueDiscussionWithIssues(
  baseUrl: string,
  runId: string,
  payload: ContinueWithIssuesPayload,
): Promise<{ run: DiscussionRun }> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/issues/continue`, { ...payload, resume_only: true });
}

/**
 * agent 共识确认并发布 R1。
 *
 * 任务文档要求无人工审批门：确认由 agent 角色各自表态达成共识后完成，前端不再提交"六名成员"名单。
 */
export function confirmDiscussionByConsensus(
  baseUrl: string,
  runId: string,
  roles: string[],
): Promise<{ run: DiscussionRun }> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/confirm`, { roles });
}

/** A-3 对话记忆：读取真实消息；后端未合入时由调用方展示空态。 */
export function listMessages(
  baseUrl: string,
  runId: string,
  signal?: AbortSignal,
): Promise<{ messages: ConversationMessage[] }> {
  return fetchJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/messages`, signal);
}

/** 非阻塞插话：202 仅表示已接收，阶段边界消费后由 consumed_at/applied_to 标记。 */
export function sendMessage(baseUrl: string, runId: string, content: string): Promise<DiscussionMessageReceipt> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/messages`, { content });
}

export function sendRoundtableAction(
  baseUrl: string, runId: string, request: RoundtableRequest | RoundtableAction, content?: string, targetRole?: string,
): Promise<DiscussionMessageReceipt> {
  const payload = typeof request === 'string'
    ? { action: request, text: content ?? '', target_role: targetRole }
    : request;
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/roundtable`, { ...payload, role: 'user' });
}

/** 讨论变化、评分和澄清历史，全部来自后端已记录的黑板证据。 */
export function getVisualization(
  baseUrl: string,
  runId: string,
  signal?: AbortSignal,
): Promise<VisualizationData> {
  return fetchJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/visualization`, signal);
}

/** 由方案整合者细化业务契约并生成带父链的新设计基线。 */
export function refineDesignContract(
  baseUrl: string,
  runId: string,
): Promise<{ design_spec: Record<string, unknown> }> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/refine-design`, {});
}

/** 对已发布 R1 对应的设计规格执行四角色真实语义评审。 */
export function reviewDesignSemantics(
  baseUrl: string,
  runId: string,
): Promise<{ design_spec: Record<string, unknown> }> {
  return postJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/semantic-review`, {});
}

/** 任务运行列表：展示项目阶段与完成进度的真实来源。 */
export function listTaskRuns(baseUrl: string, signal?: AbortSignal): Promise<{ runs: TaskRunSummary[] }> {
  return fetchJson(`${baseOf(baseUrl)}/api/task-runs`, signal);
}

/** E-2：任务侧观测查询（增量游标 + 主体过滤）。 */
export function listObservations(
  baseUrl: string,
  runId: string,
  query: ObservationQuery = {},
  signal?: AbortSignal,
): Promise<{ observations: Observation[] }> {
  const params = new URLSearchParams();
  if (query.subject) params.set('subject', query.subject);
  if (query.after !== undefined) params.set('after', String(query.after));
  if (query.limit !== undefined) params.set('limit', String(query.limit));
  const suffix = params.toString() ? `?${params.toString()}` : '';
  return fetchJson(`${baseOf(baseUrl)}/api/task-runs/${encodeURIComponent(runId)}/observations${suffix}`, signal);
}

export interface ModelCallQuery {
  after?: number;
  limit?: number;
  output_hash?: string;
  q?: string;
}

/** E-2：模型调用查询；output_hash 用于因果级回溯。 */
export function listModelCalls(
  baseUrl: string,
  runId: string,
  options: ModelCallQuery = {},
  signal?: AbortSignal,
): Promise<{ model_calls: ModelCall[] }> {
  const params = new URLSearchParams();
  if (options.after !== undefined) params.set('after', String(options.after));
  if (options.limit !== undefined) params.set('limit', String(options.limit));
  if (options.output_hash) params.set('output_hash', options.output_hash);
  if (options.q) params.set('q', options.q);
  const suffix = params.toString() ? `?${params.toString()}` : '';
  return fetchJson(`${baseOf(baseUrl)}/api/task-runs/${encodeURIComponent(runId)}/model-calls${suffix}`, signal);
}

/** E-2：讨论侧观测查询（与任务侧同一 schema）。 */
export function listDiscussionObservations(
  baseUrl: string,
  runId: string,
  query: ObservationQuery = {},
  signal?: AbortSignal,
): Promise<{ observations: Observation[] }> {
  const params = new URLSearchParams();
  if (query.subject) params.set('subject', query.subject);
  if (query.after !== undefined) params.set('after', String(query.after));
  if (query.limit !== undefined) params.set('limit', String(query.limit));
  const suffix = params.toString() ? `?${params.toString()}` : '';
  return fetchJson(`${baseOf(baseUrl)}/api/runs/${encodeURIComponent(runId)}/observations${suffix}`, signal);
}

// ---- DEL-01/02/03：成果交付、版本展示与受控进程 ----

export interface FrontendVersion {
  version: string | null;
  built_at: string | null;
  entry: string | null;
  file_count: number;
}

export interface DeliveryTypes {
  types: string[];
  default: string;
  entries: Record<string, string[]>;
}

export interface RuntimeProcess {
  run_id: string;
  pid: number;
  host: string;
  port: number;
  log_path: string;
  started_at: string;
  owner_token: string;
}

/** 工作台前端构建版本（B02 读取 dist/build-info.json 与产物哈希）。 */
export function getFrontendVersion(baseUrl: string, signal?: AbortSignal): Promise<FrontendVersion> {
  return fetchJson(`${baseOf(baseUrl)}/api/frontend/version`, signal);
}

/** 支持的交付类型及各自最小入口清单。 */
export function getDeliveryTypes(baseUrl: string, signal?: AbortSignal): Promise<DeliveryTypes> {
  return fetchJson(`${baseOf(baseUrl)}/api/delivery/types`, signal);
}

export function getDeliveryNotes(baseUrl: string, runId: string, signal?: AbortSignal): Promise<{ run_id: string; notes: string }> {
  return fetchJson(`${baseOf(baseUrl)}/api/delivery/${encodeURIComponent(runId)}/notes`, signal);
}

export function getDeliveryManifest(baseUrl: string, runId: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  return fetchJson(`${baseOf(baseUrl)}/api/delivery/${encodeURIComponent(runId)}/manifest`, signal);
}

/** 交付源码包下载地址（浏览器直接导航）。 */
export function deliveryPackageUrl(baseUrl: string, runId: string): string {
  return `${baseOf(baseUrl)}/api/delivery/${encodeURIComponent(runId)}/package`;
}

export interface ScaffoldResult {
  written?: string[];
  files?: string[];
  delivery_type?: string;
  delivery_root?: string;
  notes_path?: string;
}

export interface DeliveryPackageResult {
  manifest?: Record<string, unknown>;
  package_url?: string;
  manifest_url?: string;
  notes_url?: string;
  package_path?: string;
  manifest_path?: string;
  notes_path?: string;
  delivery_root?: string;
  file_count?: number;
  bytes?: number;
}

export function generateDeliveryScaffold(baseUrl: string, runId: string, port = 5000): Promise<ScaffoldResult> {
  return postJson(`${baseOf(baseUrl)}/api/delivery/${encodeURIComponent(runId)}/scaffold`, { port });
}

export function packageDelivery(baseUrl: string, runId: string): Promise<DeliveryPackageResult> {
  return postJson(`${baseOf(baseUrl)}/api/delivery/${encodeURIComponent(runId)}/package`, {});
}

export function startRuntime(baseUrl: string, runId: string, port?: number): Promise<{ process: RuntimeProcess; health_url: string }> {
  return postJson(`${baseOf(baseUrl)}/api/runtime/start`, port ? { run_id: runId, port } : { run_id: runId });
}

export function stopRuntime(baseUrl: string, runId: string, ownerToken: string): Promise<Record<string, unknown>> {
  return postJson(`${baseOf(baseUrl)}/api/runtime/stop`, { run_id: runId, owner_token: ownerToken });
}

export function restartRuntime(baseUrl: string, runId: string, ownerToken: string): Promise<Record<string, unknown>> {
  return postJson(`${baseOf(baseUrl)}/api/runtime/restart`, { run_id: runId, owner_token: ownerToken });
}
