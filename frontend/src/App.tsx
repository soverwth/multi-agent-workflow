import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from 'react';
import { ActivityLog } from './components/ActivityLog';
import { AgentExecutionView } from './components/AgentExecutionView';
import { ExecutionRoundTable } from './components/ExecutionRoundTable';
import { BaselineCard } from './components/BaselineCard';
import { HistoryView } from './components/HistoryView';
import { ObservationView } from './components/ObservationView';
import { PlanConflictDialog } from './components/PlanConflictDialog';
import { ProjectOverview, type CurrentProject } from './components/ProjectOverview';
import { RequirementsView } from './components/RequirementsView';
import { RoundTableView } from './components/RoundTableView';
import { SpecificationDocumentView } from './components/SpecificationDocumentView';
import { StageNav } from './components/StageNav';
import { STAGE_TITLES, type StageKey } from './constants/stages';
import { TaskDetailPanel } from './components/TaskDetailPanel';
import { TaskTimeline } from './components/TaskTimeline';
import { TimelineView } from './components/TimelineView';
import { VersionChain } from './components/VersionChain';
import { ALL_STATUSES, statusColors, statusLabels } from './constants/status';
import {
  createTaskRunFromDiscussion,
  createTaskRunFromPlan,
  createTaskRunFromSpec,
  type DecompositionMeta,
  fetchLatestPlan,
  fetchLlmConfig,
  patchPlan,
  PlanRevisionConflict,
  type LlmConfigStatus,
  type RunEvent,
  updateLlmConfig,
} from './api/taskRunApi';
import {
  advanceDiscussion,
  confirmDiscussionByConsensus,
  createDiscussionRun,
  deliveryPackageUrl,
  generateDeliveryScaffold,
  getFrontendVersion,
  packageDelivery,
  restartRuntime,
  startRuntime,
  stopRuntime,
  type FrontendVersion,
  getDesignSpec,
  getDiscussionRun,
  getSpecificationReview,
  listMessages,
  recoverDiscussion,
  sendMessage,
  sendRoundtableAction,
  stepDiscussion,
  type ConversationMessage,
  type DiscussionMessageRequest,
  type DiscussionRun,
  type SpecificationReview,
} from './api/workbenchApi';
import { useTaskRun } from './hooks/useTaskRun';
import { useObservation } from './hooks/useObservation';
import type { DataSource, Task } from './types/task';
import { reapplyPlanDraft } from './utils/reapplyPlanDraft';
import {
  exportDefects,
  exportObservationSnapshot,
  exportRunReport,
  exportSnapshot,
  exportTaskMarkdown,
  exportTraceability,
  exportWorkflow,
  type ExportContext,
} from './utils/export';
import './App.css';
import type { AckEntry, LogEntry } from './hooks/useTaskWebSocket';

/**
 * 真实接口默认使用当前页面的 origin。
 *
 * 集成运行时 B02 同时托管 B05 构建产物，因此浏览器只需要访问
 * http://127.0.0.1:7100；保留环境变量覆盖，便于可选的独立 Vite 联调。
 */
const DEFAULT_API_BASE = import.meta.env.VITE_API_BASE || window.location.origin;
const TaskGraph = lazy(() => import('./components/TaskGraph').then(({ TaskGraph }) => ({ default: TaskGraph })));

/** 后端讨论角色；确认 R1 时由这些 agent 角色达成共识（任务文档：无人工审批门）。 */
const AGENT_ROLES = ['产品经理', '用户研究员', '技术架构师', '质疑者'];

type ReportEvent = Pick<RunEvent, 'sequence' | 'type' | 'task_id' | 'occurred_at'> & { event_id?: string };
type PlanView = 'dag' | 'gantt' | 'timeline' | 'activity';
type PlanConflict = { error: PlanRevisionConflict; planId: string; base: Task[] };

function eventLogs(events: ReportEvent[]): LogEntry[] {
  return events.map((event) => ({
    id: event.event_id || `event-${event.sequence}`,
    level: event.type.includes('FAILED') || event.type.includes('BLOCKED')
      ? 'error'
      : event.type.includes('COMPLETED') || event.type.includes('ACCEPTED')
        ? 'success'
        : 'info',
    message: `${event.type}${event.task_id ? ` · ${event.task_id}` : ''}`,
    task_id: event.task_id ?? undefined,
    timestamp: event.occurred_at,
  }));
}

function mergeDiscussionMessages(current: ConversationMessage[], received: ConversationMessage[], runId: string) {
  const known = new Map(current.filter((message) => message.run_id === runId).map((message) => [message.message_id, message]));
  const combined = received.map((message) => {
    const previous = known.get(message.message_id);
    known.delete(message.message_id);
    return previous?.consumed_at && !message.consumed_at ? previous : message;
  });
  return [...known.values()].filter((message) => !message.consumed_at).concat(combined);
}

function StatCard({ label, value, tone }: { label: string; value: number | string; tone: 'success' | 'warning' | 'danger' | 'purple' | 'info' }) {
  return (
    <div className="stat-card">
      <span className="stat-label">{label}</span>
      <b className={`stat-value tone-${tone}`}>{value}</b>
    </div>
  );
}

function App() {
  const [source, setSource] = useState<DataSource>('simulation');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [panelOpen, setPanelOpen] = useState(true);
  // 默认停留在「编排与执行」：保留原有工作流监控、DAG 与调试入口。
  const [stage, setStage] = useState<StageKey>('orchestrate');
  const [planView, setPlanView] = useState<PlanView>('dag');
  const [draftTasks, setDraftTasks] = useState<Task[] | null>(null);
  const [savingPlan, setSavingPlan] = useState(false);
  const [planNotice, setPlanNotice] = useState<string | null>(null);
  const [planConflict, setPlanConflict] = useState<PlanConflict | null>(null);
  const [rebaseError, setRebaseError] = useState<string | null>(null);
  const [rebasing, setRebasing] = useState(false);

  const [simulationData, setSimulationData] = useState<typeof import('./data/simulationRuns') | null>(null);
  const [simulationError, setSimulationError] = useState<string | null>(null);
  const [simRunKey, setSimRunKey] = useState('success');
  const runs = useMemo(() => simulationData?.listSimulationRuns() ?? [], [simulationData]);
  const simulation = useMemo(() => simulationData?.loadSimulationRun(simRunKey) ?? null, [simRunKey, simulationData]);

  // 真实数据源：连接 B02 的任务运行
  const [apiBase, setApiBase] = useState(DEFAULT_API_BASE);
  const [runIdInput, setRunIdInput] = useState('TASK-RUN-DEMO');
  const [submittedRunId, setSubmittedRunId] = useState('');

  // 第二阶段入口：设计规格 → PM Agent → 编排器
  const [specPath, setSpecPath] = useState('b01-spec-planner/docs/fixtures/campus-lost-found.spec.json');
  const [decompositionMode, setDecompositionMode] = useState<'base' | 'enhanced' | 'hybrid'>('base');
  const [decompositionNotice, setDecompositionNotice] = useState<DecompositionMeta | null>(null);
  const [deliveryType, setDeliveryType] = useState<'single-page' | 'full-web-project'>('single-page');
  const [launching, setLaunching] = useState(false);

  // DEL-02/03：前端构建版本与交付动作状态
  const [frontendVersion, setFrontendVersion] = useState<FrontendVersion | null>(null);
  const [deliveryBusy, setDeliveryBusy] = useState('');
  const [deliveryNotice, setDeliveryNotice] = useState('');
  const [ownerToken, setOwnerToken] = useState('');

  // 第一阶段：用户想法 → 讨论 → R1
  const [discussionIdea, setDiscussionIdea] = useState('');
  const [discussionConstraints, setDiscussionConstraints] = useState('');
  const [discussion, setDiscussion] = useState<DiscussionRun | null>(null);
  const [discussionBusy, setDiscussionBusy] = useState(false);
  const [discussionRunId, setDiscussionRunId] = useState('');
  const [chatDraft, setChatDraft] = useState<{ runId: string; text: string } | null>(null);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [workbenchError, setWorkbenchError] = useState('');

  // 设计规格查看
  const [sourceRunId, setSourceRunId] = useState('');
  const [designSpec, setDesignSpec] = useState<Record<string, unknown> | null>(null);
  const [loadedSpecification, setLoadedSpecification] = useState<SpecificationReview | null>(null);
  const [specLoading, setSpecLoading] = useState(false);
  const specification = loadedSpecification?.run_id === sourceRunId.trim() ? loadedSpecification : null;
  const designSource = designSpec?.phase1_source as { run_id?: string } | undefined;
  const baselineForReview = specification?.design_baseline ? { baseline: specification.design_baseline }
    : designSource?.run_id === sourceRunId.trim() ? designSpec : null;

  // 模型 API 配置
  const [llmConfig, setLlmConfig] = useState<LlmConfigStatus | null>(null);
  const [llmApiKey, setLlmApiKey] = useState('');
  const [llmBaseUrl, setLlmBaseUrl] = useState('https://api.deepseek.com');
  const [llmModel, setLlmModel] = useState('deepseek-chat');
  const [llmSaving, setLlmSaving] = useState(false);

  const isReal = source === 'real';
  const real = useTaskRun({
    baseUrl: apiBase,
    runId: submittedRunId,
    enabled: isReal,
    pollIntervalMs: isReal ? 3000 : 0,
  });
  const hasCurrentRun = Boolean(submittedRunId && real.meta?.run_id === submittedRunId);
  const taskRunStatus = hasCurrentRun ? real.meta?.status : undefined;
  const executionMode = hasCurrentRun ? real.meta?.execution_mode : undefined;
  const taskRunActive = taskRunStatus === 'RUNNING' || taskRunStatus === 'READY';
  const taskRunPaused = taskRunStatus === 'PAUSED';
  const canDriveTaskRun = isReal && taskRunActive && !real.loading && !real.controlPending;
  const canStopTaskRun = isReal && (taskRunActive || taskRunPaused) && !real.controlPending;
  const sourceDiscussionId = hasCurrentRun ? real.meta?.source_discussion_run_id : null;
  const observation = useObservation({
    baseUrl: apiBase,
    runId: submittedRunId,
    discussionRunId: sourceDiscussionId,
    enabled: isReal && stage === 'observation' && hasCurrentRun,
    pollIntervalMs: 3000,
  });
  const observationSampledAt = observation.lastUpdated;

  const tasks = useMemo<Task[]>(
    () => (isReal ? (hasCurrentRun ? real.tasks : []) : simulation?.tasks ?? []),
    [hasCurrentRun, isReal, real.tasks, simulation],
  );
  const meta = useMemo(
    () => (isReal ? (hasCurrentRun ? real.meta : null) : simulation?.meta ?? null),
    [hasCurrentRun, isReal, real.meta, simulation],
  );
  const selectedTask = tasks.find((task) => task.task_id === selectedId) ?? null;
  const dirtyCount = useMemo(() => {
    if (!draftTasks) return 0;
    const shape = (task: Task) => JSON.stringify([task.goal, task.depends_on]);
    const base = new Map(tasks.map((task) => [task.task_id, shape(task)]));
    const changed = draftTasks.filter((task) => base.get(task.task_id) !== shape(task)).length;
    return changed + tasks.filter((task) => !draftTasks.some((draft) => draft.task_id === task.task_id)).length;
  }, [draftTasks, tasks]);


  const reportLogs = eventLogs(isReal ? real.events : simulation?.events ?? []);
  const reportAcks: AckEntry[] = [];
  const activityEvents = isReal ? real.events : simulation?.events ?? [];

  useEffect(() => {
    let cancelled = false;
    void import('./data/simulationRuns').then((data) => {
      if (!cancelled) setSimulationData(data);
    }).catch((error: unknown) => {
      if (!cancelled) setSimulationError(error instanceof Error ? error.message : String(error));
    });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    void getFrontendVersion(apiBase)
      .then((version) => { if (!cancelled) setFrontendVersion(version); })
      .catch(() => { if (!cancelled) setFrontendVersion(null); });
    return () => { cancelled = true; };
  }, [apiBase]);

  useEffect(() => {
    void fetchLlmConfig(apiBase)
      .then((config) => {
        setLlmConfig(config);
        setLlmBaseUrl(config.base_url);
        setLlmModel(config.model);
      })
      .catch(() => setLlmConfig(null));
  }, [apiBase]);

  // 讨论阶段与消息都读取真实接口；接口尚未合入时保留空态，不生成前端假记录。
  useEffect(() => {
    if (!discussionRunId.trim()) return undefined;
    let cancelled = false;
    const refresh = () => {
      void getDiscussionRun(apiBase, discussionRunId.trim())
        .then((data) => { if (!cancelled) setDiscussion(data.run); })
        .catch(() => { /* 保留最近一次成功快照，按钮操作会显示具体错误。 */ });
    };
    refresh();
    const timer = window.setInterval(refresh, 3000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [apiBase, discussionRunId]);

  const refreshMessages = useCallback(async () => {
    if (!discussionRunId.trim()) return;
    try {
      const runId = discussionRunId.trim();
      const data = await listMessages(apiBase, runId);
      setMessages((current) => mergeDiscussionMessages(current, data.messages, runId));
    } catch {
      // 一次刷新失败时保留已收到的回执。
    }
  }, [apiBase, discussionRunId]);

  useEffect(() => {
    if (!discussionRunId.trim()) return undefined;
    const controller = new AbortController();
    const runId = discussionRunId.trim();
    const refresh = () => {
      void listMessages(apiBase, runId, controller.signal)
        .then((data) => {
          if (!controller.signal.aborted) setMessages((current) => mergeDiscussionMessages(current, data.messages, runId));
        })
        .catch(() => { /* 后续轮询重试。 */ });
    };
    refresh();
    const timer = window.setInterval(refresh, 3000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [apiBase, discussionRunId]);

  const hasR1 = Boolean(discussion?.blackboard?.r1);
  useEffect(() => {
    if (!discussionRunId || !hasR1) return;
    let cancelled = false;
    void getDesignSpec(apiBase, discussionRunId)
      .then((data) => { if (!cancelled) setDesignSpec(data.design_spec); })
      .catch(() => { if (!cancelled) setDesignSpec(null); });
    return () => { cancelled = true; };
  }, [apiBase, discussionRunId, hasR1]);

  useEffect(() => {
    if (stage !== 'spec' || !hasR1 || discussion?.run_id !== sourceRunId.trim()) return undefined;
    const controller = new AbortController();
    void getSpecificationReview(apiBase, discussion.run_id, controller.signal)
      .then((review) => { if (!controller.signal.aborted) setLoadedSpecification(review); })
      .catch(() => { /* “查看规格”可在需要时重试并显示错误。 */ });
    return () => controller.abort();
  }, [apiBase, discussion?.run_id, hasR1, sourceRunId, stage]);

  const stats = useMemo(() => {
    const done = tasks.filter((task) => task.status === 'SUCCEEDED').length;
    const active = tasks.filter((task) =>
      ['READY', 'RUNNING', 'WAITING_DEPENDENCY', 'REVIEWING', 'RETRYING'].includes(task.status),
    ).length;
    const problems = tasks.filter((task) => task.status === 'FAILED' || task.status === 'BLOCKED').length;
    const retries = tasks.reduce((sum, task) => sum + task.retry_count, 0);
    const defects = tasks.flatMap((task) => task.objections).filter((item) => item.status === 'open').length;
    return { done, active, problems, retries, defects };
  }, [tasks]);

  const currentProject = useMemo<CurrentProject | null>(() => {
    if (!meta) return null;
    return {
      runId: meta.run_id,
      projectId: meta.project_id,
      status: meta.status,
      completed: meta.completed,
      total: meta.total,
      specVersion: meta.spec_version,
    };
  }, [meta]);

  const simulationProjects = useMemo<CurrentProject[]>(
    () => runs.flatMap((item) => {
      if (item.key === 'large') return [];
      const data = simulationData?.loadSimulationRun(item.key);
      if (!data) return [];
      return [{
        runId: data.meta.run_id,
        projectId: data.meta.project_id,
        status: data.meta.status,
        completed: data.meta.completed,
        total: data.meta.total,
        specVersion: data.meta.spec_version,
      }];
    }),
    [runs, simulationData],
  );

  const deliverables = useMemo(
    () => tasks.flatMap((task) => task.outputs.map((output) => ({ ...output, task_id: task.task_id }))),
    [tasks],
  );
  const deliveryEvidences = useMemo(
    () => tasks.flatMap((task) => task.evidence.map((item) => ({ ...item, task_id: task.task_id }))),
    [tasks],
  );

  /** 侧边栏完成态：按已有数据推断哪些页面"已经有东西可看"。 */
  const doneKeys = useMemo(() => {
    const set = new Set<StageKey>();
    if (discussion || tasks.length > 0) set.add('discussion');
    if (discussion?.blackboard?.r1) set.add('roundtable');
    if (discussion?.blackboard?.r1) set.add('requirements');
    if (meta) set.add('spec');
    if (meta && meta.status === 'SUCCEEDED') set.add('orchestrate');
    if (tasks.some((task) => task.outputs.length > 0)) set.add('delivery');
    if (activityEvents.length > 0) set.add('observation');
    return set;
  }, [discussion, meta, tasks, activityEvents.length]);

  const selectRun = useCallback((key: string) => {
    setSimRunKey(key);
    setSelectedId(null);
    setDraftTasks(null);
  }, []);

  const switchSource = useCallback((next: DataSource) => {
    setSource(next);
    setSelectedId(null);
    setDraftTasks(null);
  }, []);

  const handleLoadRun = useCallback(() => {
    setSubmittedRunId(runIdInput.trim());
    setSource('real');
    setSelectedId(null);
    setDraftTasks(null);
  }, [runIdInput]);

  const handleSavePlan = useCallback(async () => {
    if (!draftTasks || !meta?.plan_id) {
      window.alert('当前运行没有可编辑的计划（请先切换到真实接口并加载运行）。');
      return;
    }
    setSavingPlan(true);
    setPlanNotice(null);
    setPlanConflict(null);
    setRebaseError(null);
    try {
      const saved = await patchPlan(apiBase, meta.plan_id, {
        tasks: draftTasks,
        reason: '用户在任务图上调整依赖与任务',
      });
      setPlanNotice(`已保存为 v${saved.revision}：${saved.plan.plan_version}（旧版本 ${saved.previous_plan_id} 保持不变）`);
      setDraftTasks((current) => current === draftTasks ? null : current);
    } catch (caught) {
      if (caught instanceof PlanRevisionConflict) {
        setPlanConflict({ error: caught, planId: meta.plan_id, base: tasks });
      } else {
        setPlanNotice(`保存失败：${caught instanceof Error ? caught.message : String(caught)}`);
      }
    } finally {
      setSavingPlan(false);
    }
  }, [apiBase, draftTasks, meta, tasks]);

  const handleRebasePlan = useCallback(async () => {
    if (!planConflict || !draftTasks) return;
    setRebasing(true);
    setRebaseError(null);
    try {
      const latest = await fetchLatestPlan(apiBase, planConflict.planId);
      if (latest.revision < planConflict.error.currentRevision || !latest.planId) {
        throw new Error('服务未返回最新计划。');
      }
      const reapplied = reapplyPlanDraft(planConflict.base, draftTasks, latest.tasks);
      const created = await createTaskRunFromPlan(apiBase, latest.planId);
      setRunIdInput(created.run.run_id);
      setSubmittedRunId(created.run.run_id);
      setSelectedId(null);
      setDraftTasks(reapplied);
      setPlanConflict(null);
      setPlanNotice(`已切换到 v${latest.revision}，请检查草稿后保存。`);
    } catch (caught) {
      setRebaseError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setRebasing(false);
    }
  }, [apiBase, draftTasks, planConflict]);

  const handleCreateFromSpec = useCallback(async () => {
    setLaunching(true);
    try {
      const created = await createTaskRunFromSpec({
        baseUrl: apiBase, specPath, decompositionMode, deliveryType,
      });
      setDecompositionNotice(created.decomposition_meta || null);
      setRunIdInput(created.run.run_id);
      setSubmittedRunId(created.run.run_id);
      setSource('real');
      setSelectedId(null);
      setDraftTasks(null);
      setStage('orchestrate');
    } catch (caught) {
      window.alert(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setLaunching(false);
    }
  }, [apiBase, specPath, decompositionMode, deliveryType]);

  const activeRunId = submittedRunId || meta?.run_id || '';
  // meta 可能是演示数据（字段更少），用类型守卫收窄到真实运行元数据。
  const deliveryMeta = meta && 'delivery_type' in meta ? meta : null;
  const runtimeMeta = deliveryMeta?.runtime ?? null;
  const previewUrl = meta && 'deliverable_url' in meta ? meta.deliverable_url : null;
  const packageUrl = deliveryMeta?.package_url ?? null;
  const notesUrl = deliveryMeta?.notes_url ?? null;
  const resolvedDeliveryType = deliveryMeta?.delivery_type || deliveryType;

  /** DEL-01/03：交付脚手架、打包与受控进程操作，全部经后端 owner_token 校验。 */
  const handleDeliveryAction = useCallback(async (
    action: 'scaffold' | 'package' | 'start' | 'stop' | 'restart',
  ) => {
    if (!activeRunId) {
      setDeliveryNotice('请先加载或创建一个任务运行。');
      return;
    }
    const token = ownerToken || runtimeMeta?.owner_token || '';
    setDeliveryBusy(action);
    setDeliveryNotice('');
    try {
      if (action === 'scaffold') {
        const result = await generateDeliveryScaffold(apiBase, activeRunId);
        const written = Array.isArray(result.written) ? result.written.length : 0;
        setDeliveryNotice(`已写入 ${written} 个脚手架文件。`);
      } else if (action === 'package') {
        await packageDelivery(apiBase, activeRunId);
        setDeliveryNotice('源码包与清单已生成，可下载。');
      } else if (action === 'start') {
        const result = await startRuntime(apiBase, activeRunId);
        setOwnerToken(result.process?.owner_token || '');
        setDeliveryNotice(`后端已启动：PID ${result.process?.pid}，端口 ${result.process?.port}。`);
      } else if (action === 'stop') {
        if (!token) throw new Error('缺少 owner_token，无法停止进程。');
        const result = await stopRuntime(apiBase, activeRunId, token);
        setOwnerToken('');
        setDeliveryNotice(`停止结果：${String(result.status || 'unknown')}。`);
      } else if (action === 'restart') {
        if (!token) throw new Error('缺少 owner_token，无法重启进程。');
        const result = await restartRuntime(apiBase, activeRunId, token);
        const next = (result as { process?: { owner_token?: string; pid?: number } }).process;
        setOwnerToken(next?.owner_token || token);
        setDeliveryNotice(`已受控重启：PID ${next?.pid ?? '?'}。`);
      }
    } catch (caught) {
      setDeliveryNotice(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setDeliveryBusy('');
    }
  }, [apiBase, activeRunId, ownerToken, runtimeMeta]);

  /** 从项目总览 / 历史项目进入某个任务运行。 */
  const handleOpenRun = useCallback((runId: string) => {
    setRunIdInput(runId);
    setSubmittedRunId(runId);
    setSource('real');
    setSelectedId(null);
    setDraftTasks(null);
    setStage('orchestrate');
  }, []);

  /** 从项目总览 / 历史项目进入某次需求讨论。 */
  const handleOpenDiscussion = useCallback((runId: string) => {
    setChatDraft(null);
    setWorkbenchError('');
    setDiscussionRunId(runId);
    setSourceRunId(runId);
    setStage('roundtable');
  }, []);

  const handleSelectSpecificationRun = useCallback((runId: string) => {
    setDiscussionRunId(runId);
    setSourceRunId(runId);
  }, []);

  /** 项目主理人提交想法：真实写入 B02 讨论服务。 */
  const handleCreateDiscussion = useCallback(async (payload: {
    idea: string;
    constraints: string;
    scenario: string;
    max_rounds: number;
  }) => {
    const created = await createDiscussionRun(apiBase, payload);
    setChatDraft(null);
    setDiscussion(created.run);
    setDiscussionRunId(created.run.run_id);
    setSourceRunId(created.run.run_id);
    setDesignSpec(null);
    setLoadedSpecification(null);
    setWorkbenchError('');
    setStage('roundtable');
  }, [apiBase]);

  const handleAdvanceDiscussion = useCallback(async (command: 'advance' | 'step' | 'recover' = 'advance') => {
    if (!discussion) return;
    const { run_id: runId } = discussion;
    setDiscussionBusy(true);
    setWorkbenchError('');
    try {
      const advanced = command === 'recover'
        ? await recoverDiscussion(apiBase, runId, discussion.events?.at(-1)?.event_id ?? '')
        : await (command === 'step' ? stepDiscussion : advanceDiscussion)(apiBase, runId);
      setDiscussion((current) => current?.run_id === runId ? advanced.run : current);
      await refreshMessages();
    } catch (caught) {
      setWorkbenchError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setDiscussionBusy(false);
    }
  }, [apiBase, discussion, refreshMessages]);

  async function handleRoundtableSend(runId: string, request: DiscussionMessageRequest) {
    const result = request.action
      ? await sendRoundtableAction(apiBase, runId, request)
      : await sendMessage(apiBase, runId, request.text);
    setChatDraft((current) => current?.runId === runId && current.text.trim() === request.text ? null : current);
    const receipt = result.message;
    setMessages((current) => current.some((message) => message.message_id === receipt.message_id)
      ? current : [receipt, ...current]);
    return result;
  }

  /** agent 角色互相确认 → 发布 R1。前端不勾选，只触发一次确认指令。 */
  const handleConfirmDiscussion = useCallback(async () => {
    if (!discussion) return;
    setDiscussionBusy(true);
    setWorkbenchError('');
    try {
      const confirmed = await confirmDiscussionByConsensus(apiBase, discussion.run_id, AGENT_ROLES);
      setDiscussion(confirmed.run);
    } catch (caught) {
      setWorkbenchError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setDiscussionBusy(false);
    }
  }, [apiBase, discussion]);

  /** 已确认 R1 → 设计规格 → 任务运行（阶段桥接）。 */
  const handleBridgeDiscussion = useCallback(async (runId?: string) => {
    const target = (runId ?? discussion?.run_id ?? discussionRunId).trim();
    if (!target) return;
    setDiscussionBusy(true);
    setWorkbenchError('');
    try {
      const created = await createTaskRunFromDiscussion(apiBase, target);
      setDesignSpec(created.source);
      setSourceRunId(target);
      setRunIdInput(created.run.run_id);
      setSubmittedRunId(created.run.run_id);
      setSource('real');
      setSelectedId(null);
      setDraftTasks(null);
      setStage('orchestrate');
    } catch (caught) {
      setWorkbenchError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setDiscussionBusy(false);
    }
  }, [apiBase, discussion?.run_id, discussionRunId]);

  const handleLoadDesignSpec = useCallback(async () => {
    const runId = sourceRunId.trim();
    if (!runId) return;
    setSpecLoading(true);
    setWorkbenchError('');
    try {
      const review = await getSpecificationReview(apiBase, runId);
      setLoadedSpecification(review);
    } catch (caught) {
      setWorkbenchError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setSpecLoading(false);
    }
  }, [apiBase, sourceRunId]);

  const handleSaveLlmConfig = useCallback(async () => {
    setLlmSaving(true);
    setWorkbenchError('');
    try {
      const updated = await updateLlmConfig(apiBase, {
        base_url: llmBaseUrl,
        model: llmModel,
        api_key: llmApiKey,
        enabled: true,
      });
      setLlmConfig(updated);
      setLlmApiKey('');
    } catch (caught) {
      setWorkbenchError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setLlmSaving(false);
    }
  }, [apiBase, llmApiKey, llmBaseUrl, llmModel]);

  // 导出上下文在"点击导出时"构造：时间戳必须反映真实导出时刻，
  // 不能在渲染期求值（否则每次重渲染都会变，且违反 React 纯函数约束）。
  const buildExportContext = useCallback(
    (): ExportContext => ({
      source,
      runId: meta?.run_id ?? 'N/A',
      specVersion: meta?.spec_version ?? 'S1',
      contractVersion: meta?.contract_version ?? 'C1',
      exportedAt: new Date().toISOString(),
      executionMode,
    }),
    [source, meta, executionMode],
  );

  const selectTask = useCallback((taskId: string) => {
    setSelectedId(taskId);
    setPanelOpen(true);
  }, []);

  const openTaskInGraph = useCallback((taskId: string) => {
    setStage('orchestrate');
    setPlanView('dag');
    selectTask(taskId);
  }, [selectTask]);

  const connectionLabel = isReal
    ? real.error
      ? '真实接口 · 连接失败'
      : real.connection === 'offline'
        ? '真实接口 · 已离线（最近快照）'
        : real.connection === 'degraded'
          ? '真实接口 · 重连中'
          : real.connection === 'syncing'
            ? '真实接口 · 同步中…'
            : '真实接口 · 已同步'
    : simRunKey === 'large' ? '模拟数据 · 大图基准' : '模拟数据 · 真实编排器产物';

  const exportButtons = (withWorkflow: boolean) => (
    <div className="exports">
      <span className="exports-label">成果导出</span>
      <button onClick={() => exportSnapshot(tasks, buildExportContext())}>快照 JSON</button>
      {withWorkflow && (
        <>
          <button onClick={() => exportWorkflow(tasks, buildExportContext())}>workflow.json</button>
          <button onClick={() => exportTaskMarkdown(tasks, buildExportContext())}>task.md</button>
        </>
      )}
      <button onClick={() => exportTraceability(tasks, buildExportContext())}>追溯表 CSV</button>
      <button onClick={() => exportDefects(tasks, buildExportContext())}>缺陷清单</button>
      <button onClick={() => exportRunReport(tasks, reportLogs, reportAcks, buildExportContext())}>运行报告</button>
    </div>
  );

  const planViewLabel: Record<PlanView, string> = {
    dag: '依赖 DAG',
    gantt: '甘特排期',
    timeline: '时间线',
    activity: '事件流',
  };

  const discussionReady = discussion?.status === 'COMPLETED';
  const atConfirmPoint = discussion?.stage === 'HUMAN_CONFIRMATION';

  return (
    <div className="app-shell">
      <header className="app-header">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">SE</span>
          <span className="brand-text">
            <b>多智能体协作开发平台</b>
            <small>想法 → 设计规格 → 编排 → 执行 → 观测</small>
          </span>
        </div>
        <div className="header-crumb" aria-current="page">
          <i>／</i>
          <b>{STAGE_TITLES[stage]}</b>
          {meta ? <><i>·</i><span className="mono" style={{ fontSize: 11 }}>{meta.plan_version}</span></> : null}
        </div>

        <div className="header-right">
          {frontendVersion?.version ? (
            <span
              className="badge sim"
              title={`构建于 ${frontendVersion.built_at || '未知'}；入口 ${frontendVersion.entry || 'index.html'}`}
            >
              前端版本 {frontendVersion.version}
            </span>
          ) : null}
          {isReal ? (
            <div className="header-inputs">
              <input
                aria-label="后端地址"
                value={apiBase}
                onChange={(event) => setApiBase(event.target.value)}
                placeholder="http://127.0.0.1:7100"
                size={20}
              />
              <input
                aria-label="任务运行编号"
                value={runIdInput}
                onChange={(event) => setRunIdInput(event.target.value)}
                placeholder="TASK-RUN-XXXXXXXX"
                size={16}
              />
              <button onClick={handleLoadRun}>加载运行</button>
            </div>
          ) : (
            <div className="project-picker">
              <select
                aria-label="模拟运行"
                value={simRunKey}
                onChange={(event) => selectRun(event.target.value)}
              >
                {runs.map((run) => (
                  <option key={run.key} value={run.key}>
                    {run.label}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div className="source-switch" role="group" aria-label="数据源切换">
            <button className={!isReal ? 'active' : ''} onClick={() => switchSource('simulation')}>
              模拟推演
            </button>
            <button className={isReal ? 'active real' : ''} onClick={() => switchSource('real')}>
              真实接口
            </button>
          </div>

          <span className={`badge ${isReal ? (real.error ? 'real offline' : 'real') : 'sim'}`}>
            <i />
            {connectionLabel}
          </span>
        </div>
      </header>

      <StageNav value={stage} onChange={setStage} doneKeys={doneKeys} />

      {workbenchError && (
        <div className="global-workbench-error" role="alert" style={{ gridColumn: '2' }}>
          工作台操作失败：{workbenchError}
          <button type="button" onClick={() => setWorkbenchError('')}>关闭</button>
        </div>
      )}

      <div className="app-main" style={{ gridColumn: '2' }}>
        <div className="app-content">
          {stage === 'overview' && (
            <div className="page">
              <ProjectOverview
                key={`overview-${source}`}
                apiBase={apiBase}
                source={source}
                currentProject={currentProject}
                simulationProjects={simulationProjects}
                selectedRunId={submittedRunId}
                onOpenRun={handleOpenRun}
                onOpenDiscussion={handleOpenDiscussion}
                onCreate={handleCreateDiscussion}
              />
            </div>
          )}

          {stage === 'discussion' && (
            <div className="stage-panel">
              <div className="stage-panel-head">
                <h2>项目主理人</h2>
                <p>
                  一句话想法交给四个评审角色讨论。推进会由系统自动完成，分歧由评审们辩论；
                  需求确认由他们互相确认完成——你不需要逐项审批，随时可补充意见。
                </p>
              </div>

              <section className="card discussion-stage-card">
                <div className="card-head">
                  <div>
                    <h3>提交想法</h3>
                    <p>一句话描述你想做的产品。讨论开始后，你随时可以在「需求讨论」页补充想法，流程不会因为等你而暂停。</p>
                  </div>
                  <span className={`badge ${llmConfig?.enabled ? 'ready' : 'local'}`}>
                    <i />{llmConfig?.enabled ? `模型已连接 · ${llmConfig.model}` : '离线演示'}
                  </span>
                </div>

                <div className="discussion-layout">
                  <div className="idea-composer">
                    <div className="field">
                      <label htmlFor="discussion-idea">用户想法</label>
                      <textarea
                        id="discussion-idea"
                        aria-label="用户想法"
                        value={discussionIdea}
                        onChange={(event) => setDiscussionIdea(event.target.value)}
                        placeholder="例如：我想制作一个校园失物招领系统"
                        rows={3}
                      />
                    </div>
                    <div className="field" style={{ marginTop: 10 }}>
                      <label htmlFor="discussion-constraints">约束与目标（可选）</label>
                      <input
                        id="discussion-constraints"
                        aria-label="第一阶段约束"
                        value={discussionConstraints}
                        onChange={(event) => setDiscussionConstraints(event.target.value)}
                        placeholder="例如：首期只做 MVP，不接入支付"
                      />
                    </div>
                    <div className="composer-actions">
                      <div className="btn-row">
                        <button
                          type="button"
                          className="btn primary"
                          onClick={() => void handleCreateDiscussion({
                            idea: discussionIdea,
                            constraints: discussionConstraints,
                            scenario: 'normal',
                            max_rounds: 2,
                          })}
                          disabled={discussionBusy || !discussionIdea.trim()}
                        >
                          开始讨论
                        </button>
                        <button type="button" className="btn" onClick={() => void handleAdvanceDiscussion()} disabled={discussionBusy || !discussion || discussionReady}>
                          {atConfirmPoint ? '推进讨论' : '运行到下一步'}
                        </button>
                        <button type="button" className="btn" onClick={() => void handleConfirmDiscussion()} disabled={discussionBusy || !atConfirmPoint}>
                          评审达成一致 → 生成需求定稿
                        </button>
                        <button type="button" className="btn primary" onClick={() => void handleBridgeDiscussion()} disabled={discussionBusy || !discussionReady}>
                          进入开发阶段
                        </button>
                      </div>
                      <span className="composer-hint">
                        {discussion ? `${discussion.run_id} · ${discussion.stage} · ${discussion.status}` : '尚未创建讨论运行'}
                      </span>
                    </div>
                  </div>

                  <aside style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                    <section className="card card-pad">
                      <div className="card-head" style={{ marginBottom: 8 }}>
                        <h3>本次讨论</h3>
                        <span className="badge neutral">讨论记录</span>
                      </div>
                      <dl className="kv">
                        <dt>需求定稿</dt><dd>{discussion?.blackboard?.r1 ? '已生成' : '未生成'}</dd>
                        <dt>阶段</dt><dd>{discussion ? discussion.stage : '—'}</dd>
                        <dt>轮次</dt><dd>{discussion ? `${discussion.round ?? 0} / ${discussion.max_rounds ?? '—'}` : '—'}</dd>
                        <dt>观点 / 异议</dt><dd>{discussion ? `${discussion.blackboard?.claims?.length ?? 0} / ${discussion.blackboard?.objections?.length ?? 0}` : '—'}</dd>
                      </dl>
                    </section>
                    <section className="card card-pad" aria-label="你的补充">
                      <div className="card-head" style={{ marginBottom: 8 }}>
                        <h3>你的补充</h3>
                        <span className="badge neutral">{messages.length} 条</span>
                      </div>
                      <p className="muted">已收到，会在下一阶段边界应用到讨论中。</p>
                      {messages.length === 0 ? (
                        <p className="empty-state">暂无补充记录</p>
                      ) : (
                        <ul className="plain-list">
                          {messages.slice(-5).reverse().map((message) => (
                            <li key={message.message_id} style={{ marginBottom: 10 }}>
                              <div>{message.content}</div>
                              <small className="muted">{message.created_at}</small>
                              <div>
                                <span className={`badge ${message.consumed_at ? 'ready' : 'neutral'}`}>
                                  {message.consumed_at ? `已应用于 ${message.applied_to || '当前阶段'}` : '待下一阶段边界应用'}
                                </span>
                              </div>
                            </li>
                          ))}
                        </ul>
                      )}
                    </section>
                    <section className="card card-pad">
                      <div className="card-head" style={{ marginBottom: 8 }}>
                        <h3>继续已有项目</h3>
                      </div>
                      <div className="spec-source-row">
                        <input
                          aria-label="讨论运行编号"
                          value={discussionRunId}
                          onChange={(event) => setDiscussionRunId(event.target.value)}
                          placeholder="RUN-XXXXXXXXXX"
                        />
                        <button type="button" onClick={() => void handleBridgeDiscussion(discussionRunId)} disabled={discussionBusy || !discussionRunId.trim()}>
                          桥接
                        </button>
                      </div>
                      <div className="btn-row" style={{ marginTop: 8 }}>
                        <button type="button" className="btn ghost" onClick={() => setStage('requirements')} disabled={!discussionRunId.trim()}>
                          查看需求与方案 →
                        </button>
                      </div>
                    </section>
                  </aside>
                </div>
              </section>
            </div>
          )}

          {stage === 'roundtable' && (
            <div className="page">
              <RoundTableView
                key={discussionRunId}
                discussion={discussion?.run_id === discussionRunId ? discussion : null}
                designSpec={designSpec}
                chatDraft={chatDraft?.runId === discussionRunId ? chatDraft.text : ''}
                onChatDraftChange={(text) => setChatDraft({ runId: discussionRunId, text })}
                messages={messages.filter((message) => message.run_id === discussionRunId)}
                onSend={handleRoundtableSend}
                onStep={() => void handleAdvanceDiscussion('step')}
                onContinue={() => void handleAdvanceDiscussion()}
                onRecover={() => void handleAdvanceDiscussion('recover')}
                stepping={discussionBusy}
                stepError={workbenchError}
                onOpenRequirements={() => setStage('requirements')}
                onOpenDiscussion={() => setStage('discussion')}
              />
            </div>
          )}

          {stage === 'requirements' && (
            <div className="stage-panel">
              <RequirementsView
                key={`requirements-${source}`}
                apiBase={apiBase}
                source={source}
                selectedRunId={discussionRunId}
                onSelectRun={handleSelectSpecificationRun}
                onCreateTaskRun={(runId) => void handleBridgeDiscussion(runId)}
              />
            </div>
          )}

          {stage === 'spec' && (
            <div className="stage-panel">
              <div className="page-head">
                <div className="page-head-text">
                  <h2>规格与计划</h2>
                  <p>审查设计规格，或从已确认的需求基线生成任务计划。</p>
                </div>
                <div className="page-head-actions">
                  <span className={`badge ${llmConfig?.enabled ? 'ready' : 'local'}`}>
                    <i />{llmConfig?.enabled ? `模型已连接 · ${llmConfig.model}` : '离线演示'}
                  </span>
                </div>
              </div>

              <BaselineCard spec={baselineForReview} planVersion={meta?.plan_version} specVersion={meta?.spec_version} />

              <section className="card">
                <div className="card-head">
                  <div>
                    <h3>设计规格查看</h3>
                    <p>输入讨论运行编号，即可阅读和下载该版本的设计规格。</p>
                  </div>
                </div>
                <div className="spec-source-row">
                  <input
                    aria-label="第一阶段运行编号"
                    value={sourceRunId}
                    disabled={specLoading}
                    onChange={(event) => setSourceRunId(event.target.value)}
                    placeholder="RUN-XXXXXXXXXX"
                  />
                  <button type="button" onClick={() => void handleLoadDesignSpec()} disabled={specLoading || !sourceRunId.trim()}>
                    {specLoading ? '读取中…' : '查看规格'}
                  </button>
                </div>
                {specification?.design && (
                  <div className="btn-row specification-actions">
                    <button type="button" className="btn primary" disabled={discussionBusy} onClick={() => void handleBridgeDiscussion(specification.run_id)}>
                      为此讨论生成任务计划
                    </button>
                    <button type="button" className="btn" onClick={() => { handleSelectSpecificationRun(specification.run_id); setStage('requirements'); }}>
                      查看需求与细化选项
                    </button>
                  </div>
                )}
                {specification && !specification.design && <p className="empty-state">该讨论尚未确认 R1。</p>}
              </section>
              {specification?.design && <SpecificationDocumentView key={specification.design.filename} doc={specification.design} kind="设计规格" />}

              <VersionChain meta={meta} sourceLabel={isReal ? '真实运行' : '模拟运行'} />

              <details className="card card-pad">
                <summary className="config-summary">模型设置（可选）</summary>
                <p className="muted" style={{ margin: '6px 0 10px' }}>可接入 DeepSeek 等大模型服务；不配置时，讨论使用本地规则。</p>
                <div className="config-grid">
                  <input
                    aria-label="模型 API 地址"
                    value={llmBaseUrl}
                    onChange={(event) => setLlmBaseUrl(event.target.value)}
                    placeholder="https://api.deepseek.com"
                  />
                  <input
                    aria-label="模型名称"
                    value={llmModel}
                    onChange={(event) => setLlmModel(event.target.value)}
                    placeholder="deepseek-chat"
                  />
                  <input
                    aria-label="模型 API Key"
                    type="password"
                    value={llmApiKey}
                    onChange={(event) => setLlmApiKey(event.target.value)}
                    placeholder={llmConfig?.key_configured ? '已配置，输入新 Key 可替换' : '输入 API Key'}
                  />
                  <button type="button" onClick={() => void handleSaveLlmConfig()} disabled={llmSaving || !llmApiKey.trim()}>
                    {llmSaving ? '保存中…' : '保存并启用'}
                  </button>
                </div>
              </details>

              <details className="card spec-import">
                <summary>导入已有规格生成计划</summary>
                <div className="spec-launch-bar">
                  <div>
                    <strong>第二阶段入口：设计规格 → PM Agent → 编排器</strong>
                    <span>输入规格路径后创建真实任务运行，可逐步执行或运行至完成。</span>
                  </div>
                  <input
                    aria-label="设计规格路径"
                    value={specPath}
                    onChange={(event) => setSpecPath(event.target.value)}
                    placeholder="b01-spec-planner/docs/fixtures/your.spec.json"
                  />
                  <select
                    aria-label="任务分解模式"
                    value={decompositionMode}
                    onChange={(event) => setDecompositionMode(event.target.value as 'base' | 'enhanced' | 'hybrid')}
                  >
                    <option value="base">base（确定性基线）</option>
                    <option value="enhanced">enhanced（规则增强）</option>
                    <option value="hybrid">hybrid（模型补充）</option>
                  </select>
                  <select
                    aria-label="交付类型"
                    value={deliveryType}
                    onChange={(event) => setDeliveryType(event.target.value as 'single-page' | 'full-web-project')}
                  >
                    <option value="single-page">单页网页交付</option>
                    <option value="full-web-project">完整前后端项目</option>
                  </select>
                  <button type="button" onClick={() => void handleCreateFromSpec()} disabled={launching || !specPath.trim()}>
                    {launching ? '正在生成计划…' : '从设计规格启动'}
                  </button>
                </div>
              </details>
              {decompositionNotice && (
                <div className="muted" style={{ fontSize: 12 }}>
                  分解模式 {decompositionNotice.mode} · 应用规则：{decompositionNotice.applied_rules.join('、') || '无'}
                  {decompositionNotice.model ? ` · 模型 ${decompositionNotice.model}` : ''}
                </div>
              )}
              {workbenchError && <div className="alert error" role="alert">{workbenchError}</div>}
            </div>
          )}

          {stage === 'orchestrate' && (
            <div className="stage-panel" style={{ gap: 10 }}>
              <div className="toolbar">
                <div className="stats">
                  <StatCard label="已通过" value={stats.done} tone="success" />
                  <StatCard label="进行中" value={stats.active} tone="warning" />
                  <StatCard label="失败/阻塞" value={stats.problems} tone="danger" />
                  <StatCard label="累计重试" value={stats.retries} tone="purple" />
                  <StatCard label="未关闭缺陷" value={stats.defects} tone="danger" />
                </div>
                {meta && (
                  <div className="meta-line">
                    <span>{meta.run_id}</span>
                    <span>{meta.spec_version} / {meta.contract_version}</span>
                    <span className="mono" title="输入快照">snap {meta.input_snapshot.slice(0, 12)}</span>
                    <span>完成 {meta.completed}/{meta.total}</span>
                  </div>
                )}
                {exportButtons(true)}
              </div>

              <div className="run-controls">
                <strong>运行控制</strong>
                <button onClick={() => void real.step()} disabled={!canDriveTaskRun}>推进一步</button>
                <button onClick={() => void real.runToCompletion()} disabled={!canDriveTaskRun}>运行至完成</button>
                <button onClick={() => void real.changeControl('pause')} disabled={!canStopTaskRun || !taskRunActive}>暂停</button>
                <button onClick={() => void real.changeControl('resume')} disabled={!canStopTaskRun || !taskRunPaused}>继续</button>
                <button onClick={() => void real.changeControl('abort')} disabled={!canStopTaskRun}>中止</button>
                {taskRunPaused && <span role="status">运行已暂停，已派发任务可以收尾。</span>}
                {taskRunStatus === 'ABORTED' && <span role="status">运行已中止，已派发任务可以收尾。</span>}
                <button onClick={() => void real.replay()} disabled={!isReal || !submittedRunId || real.loading}>回放校验</button>
                <button onClick={() => void real.restore()} disabled={!isReal || !submittedRunId || real.loading}>断点恢复</button>
                <span className="hint">
                  事件游标 #{real.eventCursor} · {isReal && real.lastUpdated
                    ? `最近同步 ${new Date(real.lastUpdated).toLocaleTimeString()}`
                    : '模拟数据不发送控制指令'}
                </span>
              </div>

              {real.replayResult && isReal && (
                <div className={`alert ${real.replayResult.consistent ? 'success-alert' : 'error'}`}>
                  回放校验：{real.replayResult.consistent
                    ? '与快照一致'
                    : `发现 ${real.replayResult.mismatches.length} 处不一致`}
                  （{real.replayResult.eventCount} 条事件，末序号 #{real.replayResult.lastSequence}）
                </div>
              )}

              {isReal && real.error && (
                <div className="alert error" role="alert">
                  无法读取真实任务运行：{real.error}
                  <div className="muted detail-hint">
                    请确认 B02 服务已启动（python -m backend.app），并已通过
                    <code> POST /api/task-runs</code> 创建该运行编号。
                    {tasks.length > 0 ? ' 当前显示的是最近一次成功同步的快照。' : ''}
                  </div>
                </div>
              )}

              <div className="graph-area">
                <div className="plan-view-switch" role="group" aria-label="任务计划视图">
                  <strong>任务计划视图</strong>
                  {(['dag', 'gantt', 'timeline', 'activity'] as PlanView[]).map((option) => (
                    <button
                      key={option}
                      className={planView === option ? 'active' : ''}
                      onClick={() => setPlanView(option)}
                    >
                      {planViewLabel[option]}
                    </button>
                  ))}
                  <span>{tasks.length} 个任务 · {new Set(tasks.flatMap((task) => task.depends_on)).size} 条依赖引用</span>
                  {dirtyCount > 0 && <span className="draft-badge">有未保存的修改 ({dirtyCount})</span>}
                  <button type="button" disabled={dirtyCount === 0 || !isReal || !meta?.plan_id || savingPlan} onClick={() => void handleSavePlan()}>
                    {savingPlan ? '保存中…' : '保存为新版本'}
                  </button>
                  {planNotice && <span className="plan-notice">{planNotice}</span>}
                </div>
                {planView === 'dag' && (
                  <div className="legend">
                    <strong>状态图例：</strong>
                    {ALL_STATUSES.map((status) => (
                      <span key={status} className="legend-item">
                        <i style={{ background: statusColors[status] }} />
                        {statusLabels[status]}
                      </span>
                    ))}
                  </div>
                )}

                <div className="canvas">
                  {tasks.length === 0 ? (
                    <div className="canvas-empty">
                      {isReal
                        ? '尚未加载真实任务运行：请输入运行编号后点击「加载运行」。'
                        : simulationError ? `无法读取模拟数据：${simulationError}` : '正在等待任务数据…'}
                    </div>
                  ) : planView === 'dag' ? (
                    <Suspense fallback={<div className="canvas-empty">正在加载任务图…</div>}>
                      <TaskGraph
                        key={isReal ? `real:${submittedRunId}` : `sim:${simRunKey}`}
                        tasks={draftTasks ?? tasks}
                        runId={meta?.run_id}
                        selectedId={selectedId}
                        onDraftChange={setDraftTasks}
                        onNodeClick={(task) => selectTask(task.task_id)}
                      />
                    </Suspense>
                  ) : planView === 'gantt' ? (
                    <TaskTimeline
                      tasks={tasks}
                      selectedId={selectedId}
                      onTaskClick={(task) => selectTask(task.task_id)}
                    />
                  ) : planView === 'timeline' ? (
                    <TimelineView
                      tasks={tasks}
                      selectedId={selectedId}
                      onSelect={(task) => selectTask(task.task_id)}
                    />
                  ) : (
                    <ActivityLog events={activityEvents} cursor={real.eventCursor} />
                  )}
                </div>
              </div>

              <div className="agent-bar">
                <strong>Block 状态：</strong>
                {['B01', 'B02', 'B03', 'B04', 'B05', 'B06'].map((block) => {
                  const owned = tasks.filter((task) => task.block_id === block);
                  const running = owned.filter((task) => task.status === 'RUNNING' || task.status === 'REVIEWING').length;
                  return (
                    <span key={block} className={`agent-chip ${running > 0 ? 'busy' : ''}`}>
                      {block}: {owned.length === 0 ? '无任务' : running > 0 ? `进行中 ${running}` : `${owned.length} 个任务`}
                    </span>
                  );
                })}
                <button type="button" className="text-link" onClick={() => setStage('agents')}>
                  查看 Agent 执行中心 →
                </button>
              </div>
            </div>
          )}

          {stage === 'agents' && (
            <div className="stage-panel">
              <AgentExecutionView
                tasks={tasks}
                events={activityEvents}
                source={source}
                onSelectTask={openTaskInGraph}
              />
              {isReal && hasCurrentRun && (
                <ExecutionRoundTable
                  key={[apiBase, submittedRunId].join('/')}
                  baseUrl={apiBase} runId={submittedRunId} tasks={tasks}
                  open={taskRunActive || taskRunPaused}
                />
              )}
            </div>
          )}

          {stage === 'delivery' && (
            <div className="stage-panel">
              <div className="page-head">
                <div className="page-head-text">
                  <h2>成果交付</h2>
                  <p>展示项目代码、生成文件、测试报告和最终交付物。真实产物来自任务快照。</p>
                </div>
                <div className="page-head-actions">
                  <span className={`badge ${isReal ? 'real' : 'sim'}`}><i />{isReal ? '真实数据' : '演示数据'}</span>
                  {meta && 'deliverable_url' in meta && meta.deliverable_url && (
                    <a className="btn" href={meta.deliverable_url} target="_blank" rel="noopener noreferrer">
                      打开预览 ↗
                    </a>
                  )}
                </div>
              </div>

              {tasks.length === 0 ? (
                <div className="stage-card">
                  <p>尚未加载任务运行，没有可展示的交付物。请到「编排与执行」输入运行编号。</p>
                </div>

              ) : (
                <div className="delivery-grid">
                  <section className="requirement-section">
                    <h3>交付类型与受控运行</h3>
                    <p className="muted">当前交付类型：<b>{resolvedDeliveryType}</b></p>
                    <div className="toolbar">
                      {previewUrl ? (
                        <a className="btn" href={previewUrl} target="_blank" rel="noopener noreferrer">打开预览 ↗</a>
                      ) : null}
                      {packageUrl ? (
                        <a className="btn" href={deliveryPackageUrl(apiBase, activeRunId)}>下载源码包</a>
                      ) : null}
                      {notesUrl ? (
                        <a className="btn" href={notesUrl} target="_blank" rel="noopener noreferrer">交付说明</a>
                      ) : null}
                    </div>
                    <div className="toolbar">
                      {resolvedDeliveryType === 'full-web-project' ? (
                        <button type="button" onClick={() => void handleDeliveryAction('scaffold')} disabled={Boolean(deliveryBusy)}>
                          生成完整项目脚手架
                        </button>
                      ) : null}
                      <button type="button" onClick={() => void handleDeliveryAction('package')} disabled={Boolean(deliveryBusy)}>
                        打包源码与清单
                      </button>
                      {resolvedDeliveryType === 'full-web-project' ? (
                        <>
                          <button type="button" onClick={() => void handleDeliveryAction('start')} disabled={Boolean(deliveryBusy || runtimeMeta)}>
                            启动后端
                          </button>
                          <button type="button" onClick={() => void handleDeliveryAction('stop')} disabled={Boolean(deliveryBusy || !(ownerToken || runtimeMeta?.owner_token))}>
                            停止后端
                          </button>
                          <button type="button" onClick={() => void handleDeliveryAction('restart')} disabled={Boolean(deliveryBusy || !(ownerToken || runtimeMeta?.owner_token))}>
                            受控重启
                          </button>
                        </>
                      ) : null}
                    </div>
                    {runtimeMeta ? (
                      <p className="muted">后端进程：PID {runtimeMeta.pid} · {runtimeMeta.host}:{runtimeMeta.port} · 日志 {runtimeMeta.log_path}</p>
                    ) : null}
                    {deliveryNotice ? <div className="alert" role="status">{deliveryNotice}</div> : null}
                  </section>

                  <section className="requirement-section">
                    <h3>生成文件与产物（{deliverables.length}）</h3>
                    {deliverables.length === 0 ? (
                      <p className="empty-state">当前运行还没有登记产物</p>
                    ) : (
                      <div className="table-wrap">
                        <table>
                          <thead><tr><th>任务</th><th>路径</th><th>版本 / 哈希</th><th>说明</th></tr></thead>
                          <tbody>
                            {deliverables.map((item, index) => (
                              <tr key={`${item.task_id}-${item.path}-${index}`}>
                                <td>
                                  <button type="button" className="text-link" onClick={() => openTaskInGraph(item.task_id)}>
                                    {item.task_id}
                                  </button>
                                </td>
                                <td className="mono">{item.path}</td>
                                <td className="mono">{item.version}</td>
                                <td>{item.desc || '—'}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </section>

                  <section className="requirement-section">
                    <h3>测试报告（{deliveryEvidences.length} 项证据）</h3>
                    {deliveryEvidences.length === 0 ? (
                      <p className="empty-state">当前运行还没有登记测试证据</p>
                    ) : (
                      <ul className="delivery-evidence">
                        {deliveryEvidences.map((item, index) => (
                          <li key={`${item.task_id}-${item.case_id}-${index}`}>
                            <span className={item.passed ? 'ok' : 'bad'}>{item.passed ? '通过' : '未通过'}</span>
                            <strong>{item.case_id}</strong>
                            <small>{item.task_id}</small>
                            <span>{item.detail || '—'}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </section>

                  <section className="requirement-section">
                    <h3>运行导出</h3>
                    {exportButtons(true)}
                  </section>
                </div>
              )}
            </div>
          )}

          {stage === 'observation' && (
            <div className="page">
              <ObservationView
                key={[source, apiBase, submittedRunId, sourceDiscussionId].join('/')}
                source={source}
                executionMode={executionMode}
                onQueryCalls={isReal && hasCurrentRun ? observation.queryCalls : undefined}
                tasks={tasks}
                eventCount={activityEvents.length}
                observations={observation.observations}
                modelCalls={observation.modelCalls}
                loading={observation.loading}
                error={observation.error}
                onReplay={isReal ? () => void real.replay() : undefined}
                onExport={isReal && hasCurrentRun && observationSampledAt
                  ? () => exportObservationSnapshot(buildExportContext(), observationSampledAt,
                    observation.observations, observation.modelCalls, sourceDiscussionId)
                  : undefined}
              />
            </div>
          )}

          {stage === 'history' && (
            <div className="stage-panel">
              <HistoryView
                key={`history-${source}`}
                apiBase={apiBase}
                source={source}
                onOpenDiscussion={handleOpenDiscussion}
                onOpenRun={handleOpenRun}
              />
            </div>
          )}
        </div>

        {panelOpen && stage === 'orchestrate' && (
          <TaskDetailPanel
            task={selectedTask}
            dataSource={source}
            onClose={() => setPanelOpen(false)}
            onSelectTask={selectTask}
            onStep={() => void real.step()}
            onRun={() => void real.runToCompletion()}
            canControl={canDriveTaskRun}
            busy={real.loading}
          />
        )}
      </div>
      {planConflict && draftTasks && meta?.plan_id === planConflict.planId && (
        <PlanConflictDialog
          conflict={planConflict.error}
          busy={rebasing}
          error={rebaseError}
          onRebase={() => void handleRebasePlan()}
          onDiscard={() => {
            setDraftTasks(null);
            setPlanConflict(null);
          }}
          onClose={() => setPlanConflict(null)}
        />
      )}
    </div>
  );
}

export default App;
