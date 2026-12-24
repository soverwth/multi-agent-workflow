import { RepairPanel } from './RepairPanel';
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ActivityLog } from './components/ActivityLog';
import { AgentExecutionView } from './components/AgentExecutionView';
import { ArchivedProjectView } from './components/ArchivedProjectView';
import { ExecutionRoundTable } from './components/ExecutionRoundTable';
import { ExecutionMonitor } from './components/ExecutionProgress';
import { executing } from './utils/executionProgress';
import { BaselineCard } from './components/BaselineCard';
import { HistoryView } from './components/HistoryView';
import { ObservationView } from './components/ObservationView';
import { PlanConflictDialog } from './components/PlanConflictDialog';
import { ProjectOverview, type CurrentProject } from './components/ProjectOverview';
import { RequirementsView } from './components/RequirementsView';
import { RoundTableView } from './components/RoundTableView';
import { SpecificationDocumentView } from './components/SpecificationDocumentView';
import { DisambiguationPanel } from './components/DisambiguationPanel';
import { StageNav } from './components/StageNav';
import { STAGE_TITLES, type StageKey } from './constants/stages';
import { discussionDecision, shouldAutoStep } from './utils/discussionFlow';
import { DeliveryReviewPanel } from './components/DeliveryReviewPanel';
import { TaskDetailPanel } from './components/TaskDetailPanel';
import { TaskDecompositionView } from './components/TaskDecompositionView';
import { TaskTimeline } from './components/TaskTimeline';
import { TimelineView } from './components/TimelineView';
import { VersionChain } from './components/VersionChain';
import { ALL_STATUSES, statusColors, statusLabels } from './constants/status';
import {
  controlTaskRun,
  createProgramRun,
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
  pauseDiscussion,
  appendDiscussion,
  confirmDiscussionByConsensus,
  continueDiscussionWithIssues,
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
  listTaskRuns,
  recoverDiscussion,
  resumeDiscussion,
  sendMessage,
  sendRoundtableAction,
  stepDiscussion,
  type ArchivedRun,
  updateDiscussionMaxRounds,
  type AppendDiscussionPayload,
  type ContinueWithIssuesPayload,
  type ConversationMessage,
  type DiscussionMessageRequest,
  type DiscussionRun,
  type HistoryRecordRef,
  type SpecificationReview,
  type TaskRunSummary,
} from './api/workbenchApi';
import { useTaskRun } from './hooks/useTaskRun';
import { useObservation } from './hooks/useObservation';
import type { DataSource, Task } from './types/task';
import { blockName } from './constants/agentLabels';
import { formatDateTime, narrativeForDiscussionStage, narrativeForDiscussionStatus, narrativeForStatus } from './constants/naturalLanguage';
import { reapplyPlanDraft } from './utils/reapplyPlanDraft';
import { taskDraftShape, type TaskContent } from './utils/taskPlanFields';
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
type PlanView = 'decomposition' | 'dag' | 'gantt' | 'timeline' | 'activity';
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
  const [reviewLink] = useState(() => {
    const value = new URLSearchParams(location.search).get('review') || '';
    return /^TASK-RUN-[A-Z0-9-]+$/.test(value) ? value : '';
  });
  const [prdLink] = useState(() => {
    const value = new URLSearchParams(location.search).get('prd') || '';
    return /^RUN-[A-Z0-9-]+$/.test(value) ? value : null;
  });
  const [source, setSource] = useState<DataSource>(reviewLink || prdLink || new URLSearchParams(location.search).has('repairs') ? 'real' : 'simulation');
  const [feedbackTarget, setFeedbackTarget] = useState<{run:string; task:string}>();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [panelOpen, setPanelOpen] = useState(true);
  const [stage, setStage] = useState<StageKey>(() => {
    if (reviewLink) return new URLSearchParams(location.search).get('view') === 'observation' ? 'observation' : 'delivery';
    return prdLink ? 'requirements' : 'overview';
  });
  const [archivedProject, setArchivedProject] = useState<ArchivedRun | null>(null);
  const archiveStage = archivedProject && stage !== 'history' ? stage : null;
  const localStage = archiveStage ? null : stage;
  const [planView, setPlanView] = useState<PlanView>('dag');
  const [maxParallel, setMaxParallel] = useState<1 | 2>(2);
  const modelSettingsRef = useRef<HTMLDetailsElement>(null);
  const [draftTasks, setDraftTasks] = useState<Task[] | null>(null);
  const [savingPlan, setSavingPlan] = useState(false);
  const [planNotice, setPlanNotice] = useState<string | null>(null);
  const [pendingPlan, setPendingPlan] = useState<{ fromPlanId: string; planId: string; revision: number } | null>(null);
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
  const [runIdInput, setRunIdInput] = useState(reviewLink || 'TASK-RUN-DEMO');
  const [submittedRunId, setSubmittedRunId] = useState(reviewLink);
  const [deliveryRuns, setDeliveryRuns] = useState<TaskRunSummary[]>([]);
  const [programBusy, setProgramBusy] = useState(false);
  const [programError, setProgramError] = useState<{ runId: string; message: string } | null>(null);
  const [drivePending, setDrivePending] = useState<'step' | 'run' | null>(null);

  // 第二阶段入口：设计规格 → PM Agent → 编排器
  const [specPath, setSpecPath] = useState('b01-spec-planner/docs/fixtures/campus-lost-found.spec.json');
  const [decompositionMode, setDecompositionMode] = useState<'base' | 'enhanced' | 'hybrid'>('base');
  const [decompositionNotice, setDecompositionNotice] = useState<DecompositionMeta | null>(null);
  const [deliveryType, setDeliveryType] = useState<'single-page' | 'full-web-project' | 'exe'>('exe');
  const [launching, setLaunching] = useState(false);

  // DEL-02/03：前端构建版本与交付动作状态
  const [frontendVersion, setFrontendVersion] = useState<FrontendVersion | null>(null);
  const [deliveryBusy, setDeliveryBusy] = useState('');
  const [copiedPath, setCopiedPath] = useState('');
  const copyDeliveryPath = async (path: string) => {
    try {
      await navigator.clipboard.writeText(path);
      setCopiedPath(path);
      window.setTimeout(() => setCopiedPath(current => current === path ? '' : current), 1500);
    } catch { setDeliveryNotice('无法访问剪贴板，请选中路径手动复制。'); }
  };
  const [deliveryFeedback, setDeliveryFeedback] = useState({ key: '', text: '' });

  // 第一阶段：用户想法 → 讨论 → R1
  const [discussionIdea, setDiscussionIdea] = useState('');
  const [discussionConstraints, setDiscussionConstraints] = useState('');
  const [loadedDiscussion, setDiscussion] = useState<DiscussionRun | null>(null);
  const [discussionMaxRounds, setDiscussionMaxRounds] = useState(2);
  const [discussionBusy, setDiscussionBusy] = useState(false);
  const [autoRun, setAutoRun] = useState<{ id: string; base: string } | null>(null);
  const advancing = useRef(false);
  const [selectedDiscussionId, setDiscussionRunId] = useState<string | null>(prdLink);
  const [discussionView, setDiscussionView] = useState<'live' | 'history'>('live');
  const [discussionReadError, setDiscussionReadError] = useState<{ runId: string; message: string } | null>(null);
  const [discussionMessageError, setDiscussionMessageError] = useState<{ runId: string; message: string } | null>(null);
  const [chatDraft, setChatDraft] = useState<{ runId: string; text: string } | null>(null);
  const [loadedMessages, setMessages] = useState<ConversationMessage[]>([]);
  const [workbenchError, setWorkbenchError] = useState('');

  // 设计规格查看
  const [specDiscussionId, setSourceRunId] = useState<string | null>(null);
  const [designSpec, setDesignSpec] = useState<Record<string, unknown> | null>(null);
  const [loadedSpecification, setLoadedSpecification] = useState<SpecificationReview | null>(null);
  const [specDesign, setSpecDesign] = useState<Record<string, unknown> | null>(null);
  const [specLoading, setSpecLoading] = useState(false);

  // 模型 API 配置
  const [llmConfig, setLlmConfig] = useState<LlmConfigStatus | null>(null);
  const [llmApiKey, setLlmApiKey] = useState('');
  const [llmBaseUrl, setLlmBaseUrl] = useState('');
  const [llmModel, setLlmModel] = useState('');
  const [llmTimeout, setLlmTimeout] = useState('');
  const [llmMaxOutput, setLlmMaxOutput] = useState('');
  const [llmExtraBody, setLlmExtraBody] = useState('');
  const [llmSaving, setLlmSaving] = useState(false);
  const [llmConfigError, setLlmConfigError] = useState('');

  const isReal = source === 'real';
  const watchingDiscussion = localStage === 'discussion' || localStage === 'roundtable';
  const watchingTasks = localStage === 'overview' || localStage === 'orchestrate'
    || localStage === 'agents' || localStage === 'delivery' || localStage === 'observation';
  const real = useTaskRun({
    baseUrl: apiBase,
    runId: submittedRunId,
    enabled: isReal,
    maxParallel,
    pollIntervalMs: watchingTasks ? 3000 : 0,
  });
  const { reload: reloadTaskRun } = real;
  const hasCurrentRun = Boolean(submittedRunId && real.meta?.run_id === submittedRunId);
  const taskRunStatus = hasCurrentRun ? real.meta?.status : undefined;
  const executionMode = hasCurrentRun ? real.meta?.execution_mode : undefined;
  const taskRunActive = taskRunStatus === 'RUNNING' || taskRunStatus === 'READY';
  const taskRunPaused = taskRunStatus === 'PAUSED';
  const canStopTaskRun = isReal && (taskRunActive || taskRunPaused) && !real.controlPending;
  const sourceDiscussionId = hasCurrentRun ? real.meta?.source_discussion_run_id : null;
  const discussionRunId = selectedDiscussionId ?? sourceDiscussionId ?? '';
  const activeDiscussionId = isReal ? discussionRunId.trim() : '';
  const discussion = activeDiscussionId && loadedDiscussion?.run_id === activeDiscussionId ? loadedDiscussion : null;
  const automatic = autoRun?.id === activeDiscussionId && autoRun.base === apiBase;
  const messages = useMemo(() => loadedMessages.filter((message) => message.run_id === activeDiscussionId),
    [activeDiscussionId, loadedMessages]);
  const sourceRunId = specDiscussionId ?? discussionRunId;
  const specification = loadedSpecification?.run_id === sourceRunId.trim() ? loadedSpecification : null;
  const designSource = designSpec?.phase1_source as { run_id?: string } | undefined;
  const baselineForReview = specification?.design_baseline ? { baseline: specification.design_baseline }
    : designSource?.run_id === sourceRunId.trim() ? designSpec : null;
  const observation = useObservation({
    baseUrl: apiBase,
    runId: submittedRunId,
    discussionRunId: sourceDiscussionId,
    enabled: isReal && localStage === 'observation' && hasCurrentRun,
    pollIntervalMs: 3000,
  });
  const observationSampledAt = observation.lastUpdated;

  useEffect(() => {
    if (stage !== 'delivery' || !isReal) return undefined;
    const controller = new AbortController();
    void listTaskRuns(apiBase, controller.signal)
      .then((data) => { if (!controller.signal.aborted) setDeliveryRuns(data.runs ?? []); })
      .catch(() => { /* 空状态仍可前往编排与执行加载运行。 */ });
    return () => controller.abort();
  }, [apiBase, isReal, stage, submittedRunId]);

  const tasks = useMemo<Task[]>(
    () => (isReal ? (hasCurrentRun ? real.tasks : []) : simulation?.tasks ?? []),
    [hasCurrentRun, isReal, real.tasks, simulation],
  );
  const meta = useMemo(
    () => (isReal ? (hasCurrentRun ? real.meta : null) : simulation?.meta ?? null),
    [hasCurrentRun, isReal, real.meta, simulation],
  );
  const deliveryPackage = isReal && hasCurrentRun ? real.meta?.delivery_package : undefined;
  const hasActiveTask = tasks.some(executing);
  const programInProgress = programBusy || (executionMode === 'runner' && hasActiveTask)
    || (executionMode === 'runner' && real.commandPending);
  const stoppedProgram = executionMode === 'runner' && (taskRunStatus === 'FAILED' || taskRunStatus === 'BLOCKED');
  const legacyRunner = hasCurrentRun && tasks.length > 0 && !tasks.some((task) => task.progress !== undefined);
  const failures = tasks.filter((task) => task.status === 'FAILED');
  const retryProgram = legacyRunner || (failures.length > 0 && failures.every((task) => task.can_retry_program));
  const hasProgramTask = tasks.some((task) => !task.removed && (task.node_type ?? 'task') === 'task'
    && (task.write_scope.includes('index.html') || (task.write_scope.includes('backend/**') && task.write_scope.includes('frontend/**'))));
  // 计划草稿只覆盖可编辑字段，执行状态仍跟随后端轮询。
  const planTasks = useMemo(() => {
    if (!draftTasks) return tasks;
    const latest = new Map(tasks.map((task) => [task.task_id, task]));
    return draftTasks.map((draft) => {
      const current = latest.get(draft.task_id);
      if (!current) return draft;
      const { goal, inputs, planned_outputs, acceptance, required_test_ids, priority, depends_on, removed } = draft;
      return { ...current, goal, inputs, planned_outputs, acceptance, required_test_ids, priority, depends_on, removed };
    });
  }, [draftTasks, tasks]);
  const selectedTask = planTasks.find((task) => task.task_id === selectedId) ?? null;
  const savedToOpen = pendingPlan && pendingPlan.fromPlanId === meta?.plan_id ? pendingPlan : null;
  const dirtyCount = useMemo(() => {
    if (!draftTasks) return 0;
    const base = new Map(tasks.map((task) => [task.task_id, taskDraftShape(task)]));
    const changed = draftTasks.filter((task) => base.get(task.task_id) !== taskDraftShape(task)).length;
    return changed + tasks.filter((task) => !draftTasks.some((draft) => draft.task_id === task.task_id)).length;
  }, [draftTasks, tasks]);
  const canDriveTaskRun = isReal && taskRunActive && !real.loading && !real.controlPending
    && !programBusy && !hasActiveTask && !savingPlan && dirtyCount === 0 && !drivePending;
  const handleDriveStep = async () => {
    if (!canDriveTaskRun) return;
    setDrivePending('step');
    try { await real.step(); } finally { setDrivePending(null); }
  };
  const handleDriveRun = async () => {
    if (!canDriveTaskRun) return;
    setDrivePending('run');
    try { await real.runToCompletion(); } finally { setDrivePending(null); }
  };



  useEffect(() => {
    let cancelled = false;
    void getFrontendVersion(apiBase)
      .then((version) => { if (!cancelled) setFrontendVersion(version); })
      .catch(() => { if (!cancelled) setFrontendVersion(null); });
    return () => { cancelled = true; };
  }, [apiBase]);
  const reportLogs = eventLogs(isReal ? real.events : simulation?.events ?? []);
  const reportAcks: AckEntry[] = [];
  const activityEvents = isReal ? real.events : simulation?.events ?? [];

  useEffect(() => {
    let cancelled = false;
    if (isReal) return;
    void import('./data/simulationRuns').then((data) => {
      if (!cancelled) setSimulationData(data);
    }).catch((error: unknown) => {
      if (!cancelled) setSimulationError(error instanceof Error ? error.message : String(error));
    });
    return () => { cancelled = true; };
  }, [isReal]);

  useEffect(() => {
    let cancelled = false;
    void fetchLlmConfig(apiBase)
      .then((config) => {
        if (cancelled) return;
        setLlmConfig(config);
        setLlmApiKey('');
        setLlmBaseUrl(config.base_url ?? '');
        setLlmModel(config.model ?? '');
        setLlmTimeout(String(config.timeout_seconds ?? ''));
        setLlmMaxOutput(String(config.max_output_tokens ?? ''));
        setLlmExtraBody(config.extra_body && Object.keys(config.extra_body).length ? JSON.stringify(config.extra_body) : '');
      })
      .catch(() => { if (!cancelled) setLlmConfig(null); });
    return () => { cancelled = true; };
  }, [apiBase]);

  useEffect(() => {
    const runId = activeDiscussionId;
    if (!runId) return undefined;
    const controller = new AbortController();
    let inFlight = false;
    const refresh = () => {
      if (inFlight) return;
      inFlight = true;
      void getDiscussionRun(apiBase, runId, controller.signal)
        .then(({ run }) => {
          if (controller.signal.aborted) return;
          setDiscussion((current) =>
            current?.run_id === runId && (current.events?.length ?? 0) > (run.events?.length ?? 0) ? current : run);
          setDiscussionReadError(null);
        })
        .catch((error: unknown) => {
          if (!controller.signal.aborted) setDiscussionReadError({ runId, message: error instanceof Error ? error.message : String(error) });
        })
        .finally(() => { inFlight = false; });
    };
    refresh();
    const timer = watchingDiscussion ? window.setInterval(refresh, 3000) : undefined;
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [apiBase, activeDiscussionId, watchingDiscussion]);

  const refreshMessages = useCallback(async () => {
    if (!activeDiscussionId) return;
    try {
      const runId = activeDiscussionId;
      const data = await listMessages(apiBase, runId);
      setMessages((current) => mergeDiscussionMessages(current, data.messages, runId));
    } catch {
      // 一次刷新失败时保留已收到的回执。
    }
  }, [apiBase, activeDiscussionId]);

  useEffect(() => {
    if (!activeDiscussionId || !watchingDiscussion) return undefined;
    const controller = new AbortController();
    const runId = activeDiscussionId;
    let inFlight = false;
    const refresh = () => {
      if (inFlight) return;
      inFlight = true;
      void listMessages(apiBase, runId, controller.signal)
        .then((data) => {
          if (controller.signal.aborted) return;
          setMessages((current) => mergeDiscussionMessages(current, data.messages, runId));
          setDiscussionMessageError(null);
        })
        .catch((error: unknown) => {
          if (!controller.signal.aborted) setDiscussionMessageError({ runId, message: error instanceof Error ? error.message : String(error) });
        })
        .finally(() => { inFlight = false; });
    };
    refresh();
    const timer = window.setInterval(refresh, 3000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [apiBase, activeDiscussionId, watchingDiscussion]);

  const hasR1 = Boolean(discussion?.blackboard?.r1);
  useEffect(() => {
    if (!activeDiscussionId || !hasR1 || (localStage !== 'roundtable' && localStage !== 'spec')) return;
    let cancelled = false;
    void getDesignSpec(apiBase, activeDiscussionId)
      .then((data) => { if (!cancelled) setDesignSpec(data.design_spec); })
      .catch(() => { if (!cancelled) setDesignSpec(null); });
    return () => { cancelled = true; };
  }, [apiBase, activeDiscussionId, hasR1, localStage]);

  useEffect(() => {
    if (stage !== 'spec' || !hasR1 || discussion?.run_id !== sourceRunId.trim()) return undefined;
    const controller = new AbortController();
    void Promise.all([
      getSpecificationReview(apiBase, discussion.run_id, controller.signal),
      getDesignSpec(apiBase, discussion.run_id, controller.signal).catch(() => null),
    ])
      .then(([review, design]) => {
        if (controller.signal.aborted) return;
        setLoadedSpecification(review);
        setSpecDesign(design?.design_spec ?? null);
      })
      .catch(() => { /* “查看规格”可在需要时重试并显示错误。 */ });
    return () => controller.abort();
  }, [apiBase, discussion?.run_id, hasR1, sourceRunId, stage]);

  const stats = useMemo(() => {
    const done = tasks.filter((task) => task.status === 'SUCCEEDED').length;
    const active = tasks.filter(executing).length;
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

  const simulationProjects = useMemo<(CurrentProject & { scenarioKey: string })[]>(
    () => runs.flatMap((item) => {
      if (item.key === 'large') return [];
      const data = simulationData?.loadSimulationRun(item.key);
      if (!data) return [];
      return [{
        scenarioKey: item.key,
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
    if (deliveryPackage || (!isReal && tasks.some((task) => task.outputs.length > 0))) set.add('delivery');
    if (activityEvents.length > 0) set.add('observation');
    return set;
  }, [discussion, meta, tasks, activityEvents.length, deliveryPackage, isReal]);

  const selectRun = useCallback((key: string) => {
    setSimRunKey(key);
    setSelectedId(null);
    setDraftTasks(null);
    setPlanNotice(null);
  }, []);

  const switchSource = useCallback((next: DataSource) => {
    setSource(next);
    setArchivedProject(null);
    setSelectedId(null);
    setDraftTasks(null);
  }, []);

  const handleOpenSimulation = useCallback((key: string) => {
    selectRun(key);
    setStage('orchestrate');
  }, [selectRun]);

  const selectTaskRun = useCallback((runId: string) => {
    setRunIdInput(runId);
    setSubmittedRunId(runId);
    setSelectedId(null);
    setDraftTasks(null);
    setPlanNotice(null);
  }, []);

  const followTaskDiscussion = useCallback(() => {
    setDiscussionRunId(null);
    setSourceRunId(null);
    setDiscussionView('history');
    setChatDraft(null);
    setWorkbenchError('');
  }, []);

  const handleLoadRun = useCallback(() => {
    setArchivedProject(null);
    selectTaskRun(runIdInput.trim());
    followTaskDiscussion();
    setStage((current) => current === 'overview' ? 'orchestrate' : current);
    setSource('real');
  }, [followTaskDiscussion, runIdInput, selectTaskRun]);

  const handleSavePlan = useCallback(async () => {
    if ((!draftTasks && !savedToOpen) || !meta?.plan_id || savingPlan) return;
    let savedVersion = savedToOpen;
    setSavingPlan(true);
    setPlanNotice(null);
    setPlanConflict(null);
    setRebaseError(null);
    try {
      if (!savedVersion && draftTasks) {
        const saved = await patchPlan(apiBase, meta.plan_id, {
          tasks: draftTasks,
          reason: '用户在工作台调整任务或依赖',
        });
        savedVersion = { fromPlanId: meta.plan_id, planId: saved.plan.plan_id, revision: saved.revision };
        setPendingPlan(savedVersion);
      }
      if (!savedVersion) return;
      const created = await createTaskRunFromPlan(apiBase, savedVersion.planId);
      setRunIdInput(created.run.run_id);
      setSubmittedRunId(created.run.run_id);
      setPendingPlan(null);
      setDraftTasks(null);
      setPlanNotice(`已保存为 v${savedVersion.revision}，已打开新版本 ${created.run.plan_version}。`);
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      if (savedVersion) {
        setPlanNotice(`已保存为 v${savedVersion.revision}，打开新版本失败。${message}`);
      } else if (caught instanceof PlanRevisionConflict) {
        setPlanConflict({ error: caught, planId: meta.plan_id, base: tasks });
      } else {
        setPlanNotice(`保存计划失败。${message}`);
      }
    } finally {
      setSavingPlan(false);
    }
  }, [apiBase, draftTasks, meta, savedToOpen, savingPlan, tasks]);

  const editTask = useCallback((taskId: string, changes: TaskContent) => {
    setDraftTasks((draft) => (draft ?? tasks).map((task) => task.task_id === taskId ? { ...task, ...changes } : task));
    setPlanNotice(null);
  }, [tasks]);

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
      setPlanNotice(`计划已更新到 v${latest.revision}，请检查修改后保存。`);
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
      selectTaskRun(created.run.run_id);
      followTaskDiscussion();
      setSource('real');
      setStage('orchestrate');
      setPlanView('decomposition');
    } catch (caught) {
      window.alert(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setLaunching(false);
    }
  }, [apiBase, decompositionMode, followTaskDiscussion, selectTaskRun, specPath, deliveryType]);

  const activeRunId = submittedRunId || meta?.run_id || '';
  // meta 可能是演示数据（字段更少），用类型守卫收窄到真实运行元数据。
  const deliveryMeta = meta && 'delivery_type' in meta ? meta : null;
  const runtimeMeta = deliveryMeta?.runtime ?? null;
  const previewUrl = meta && 'deliverable_url' in meta ? meta.deliverable_url : null;
  const packageUrl = deliveryMeta?.package_url ?? null;
  const notesUrl = deliveryMeta?.notes_url ?? null;
  const resolvedDeliveryType = deliveryMeta?.delivery_type ?? (tasks.some(t => t.write_scope.includes('application.exe')) ? 'exe' : 'single-page');
  // 本机进程接口只支持内置任务管理示例，不能管理模型生成或独立启动的应用。
  const showTaskExample = resolvedDeliveryType === 'full-web-project' && executionMode === 'mock';
  const deliveryLabel = resolvedDeliveryType === 'exe' ? 'Windows EXE' : resolvedDeliveryType === 'full-web-project' ? '完整前后端项目' : '单页网页';
  const reloadRun = real.reload;
  const deliveryKey = JSON.stringify([apiBase, activeRunId]);
  const deliveryNotice = deliveryFeedback.key === deliveryKey ? deliveryFeedback.text : '';
  const setDeliveryNotice = useCallback((text: string) => {
    setDeliveryFeedback({ key: deliveryKey, text });
  }, [deliveryKey]);
  const ownerToken = runtimeMeta?.owner_token || '';
  const manifestUrl = deliveryMeta?.manifest_url ?? null;
  const deliveryRoot = deliveryMeta?.delivery_root ?? null;
  const packagePath = deliveryMeta?.package_path ?? null;
  const manifestPath = deliveryMeta?.manifest_path ?? null;
  const notesPath = deliveryMeta?.notes_path ?? null;

  /** DEL-01/03：交付脚手架、打包与受控进程操作，全部经后端 owner_token 校验。 */
  const handleDeliveryAction = async (
    action: 'scaffold' | 'package' | 'start' | 'stop' | 'restart',
  ) => {
    if (!activeRunId) {
      setDeliveryNotice('请先加载或创建一个任务运行。');
      return;
    }
    const token = ownerToken;
    setDeliveryBusy(action);
    setDeliveryNotice('');
    try {
      if (action === 'scaffold') {
        const result = await generateDeliveryScaffold(apiBase, activeRunId);
        const written = result.written ?? [];
        const fileList = result.files ?? written;
        setDeliveryNotice([
          `已生成完整项目脚手架：${fileList.length} 个文件，写入交付目录：`,
          result.delivery_root || deliveryRoot || 'work/deliverables/' + activeRunId,
          ...fileList.slice(0, 8).map((file) => `  · ${file}`),
          fileList.length > 8 ? `  · 其余 ${fileList.length - 8} 个文件已写入同目录` : '',
          result.notes_path ? `交付说明：${result.notes_path}` : '',
        ].filter(Boolean).join('\n'));
      } else if (action === 'package') {
        const result = await packageDelivery(apiBase, activeRunId);
        const sizeKb = typeof result.bytes === 'number' ? (result.bytes / 1024).toFixed(1) + ' KB' : '';
        setDeliveryNotice([
          `源码包与清单已生成${result.file_count ? `（${result.file_count} 个文件${sizeKb ? '，约 ' + sizeKb : ''}）` : ''}：`,
          result.package_path ? `源码包：${result.package_path}` : '',
          result.manifest_path ? `打包清单：${result.manifest_path}` : '',
          result.notes_path ? `交付说明：${result.notes_path}` : '',
          result.delivery_root ? `交付目录：${result.delivery_root}` : '',
          '可在下方“下载源码包 / 交付清单 / 交付说明”直接打开或下载。',
        ].filter(Boolean).join('\n'));
      } else if (action === 'start') {
        const result = await startRuntime(apiBase, activeRunId);
        setDeliveryNotice(`后端已启动：PID ${result.process?.pid}，端口 ${result.process?.port}。`);
      } else if (action === 'stop') {
        if (!token) throw new Error('缺少 owner_token，无法停止进程。');
        const result = await stopRuntime(apiBase, activeRunId, token);
        setDeliveryNotice(`停止结果：${String(result.status || 'unknown')}。`);
      } else if (action === 'restart') {
        if (!token) throw new Error('缺少 owner_token，无法重启进程。');
        const result = await restartRuntime(apiBase, activeRunId, token);
        const next = (result as { process?: { owner_token?: string; pid?: number } }).process;
        setDeliveryNotice(`已受控重启：PID ${next?.pid ?? '?'}。`);
      }
    } catch (caught) {
      setDeliveryNotice(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setDeliveryBusy('');
      reloadRun();
    }
  };

  const handleOpenDeliveryRun = useCallback((runId: string) => {
    setFeedbackTarget(undefined);
    setRunIdInput(runId);
    setSubmittedRunId(runId);
    setSource('real');
    setSelectedId(null);
    setDraftTasks(null);
    setStage('delivery');
  }, []);

  /** 从项目总览 / 历史项目进入某个任务运行。 */
  const handleOpenRun = useCallback((runId: string, view: 'orchestrate' | 'delivery' = 'orchestrate') => {
    setArchivedProject(null);
    setFeedbackTarget(undefined);
    selectTaskRun(runId);
    followTaskDiscussion();
    setSource('real');
    setStage(view);
  }, [followTaskDiscussion, selectTaskRun]);

  const startProgram = async () => {
    if (!isReal || !hasCurrentRun || !hasProgramTask || !meta?.run_id || programBusy || dirtyCount || savingPlan) return;
    let target = meta.run_id;
    setProgramBusy(true);
    setProgramError(null);
    try {
      const { run } = await createProgramRun({ baseUrl: apiBase, runId: target });
      target = run.run_id;
      setRunIdInput(target);
      setSubmittedRunId(target);
      setSelectedId(null);
      setDraftTasks(null);
      if (run.status === 'READY' || run.status === 'RUNNING') {
        await controlTaskRun({ baseUrl: apiBase, runId: target }, 'run', 200, undefined, maxParallel);
      }
      reloadTaskRun();
    } catch (caught) {
      setProgramError({ runId: target, message: caught instanceof Error ? caught.message : String(caught) });
      reloadTaskRun();
    } finally {
      setProgramBusy(false);
    }
  };

  /** 从项目总览 / 历史项目进入某次需求讨论。 */
  const handleOpenDiscussion = useCallback((runId: string, linkedTaskRunId?: string, view: 'live' | 'history' | 'requirements' = 'live') => {
    setAutoRun(null);
    setArchivedProject(null);
    setSource('real');
    setChatDraft(null);
    setWorkbenchError('');
    setDiscussionRunId(runId);
    setSourceRunId(null);
    setDiscussionView(view === 'live' ? 'live' : 'history');
    if (sourceDiscussionId !== runId) selectTaskRun(linkedTaskRunId ?? '');
    setStage(view === 'requirements' ? 'requirements' : 'roundtable');
  }, [selectTaskRun, sourceDiscussionId]);

  const handleOpenArchive = useCallback((archive: ArchivedRun, view: StageKey) => {
    setArchivedProject(archive);
    setStage(view);
  }, []);

  const handleNavigate = useCallback((view: StageKey) => {
    if (view === 'history') {
      setArchivedProject(null);
      setSource('real');
    }
    setStage(view);
  }, []);

  const handleHistoryDeleted = (entries: HistoryRecordRef[]) => {
    const deletedDiscussions = new Set(entries.filter((record) => record.kind === 'discussion').map((record) => record.run_id));
    const deletedTasks = new Set(entries.filter((record) => record.kind === 'task').map((record) => record.run_id));
    if (deletedDiscussions.has(discussionRunId.trim())) {
      setDiscussionRunId('');
      setDiscussion(null);
      setChatDraft(null);
      setMessages([]);
      setWorkbenchError('');
    }
    setSourceRunId((current) => current !== null && deletedDiscussions.has(current.trim()) ? '' : current);
    setLoadedSpecification((current) => current && deletedDiscussions.has(current.run_id) ? null : current);
    if (designSource?.run_id && deletedDiscussions.has(designSource.run_id)) setDesignSpec(null);
    setRunIdInput((current) => deletedTasks.has(current.trim()) ? '' : current);
    if (deletedTasks.has(submittedRunId)) {
      if (selectedDiscussionId === null && sourceDiscussionId && !deletedDiscussions.has(sourceDiscussionId)) {
        setDiscussionRunId(sourceDiscussionId);
      }
      setSubmittedRunId('');
      setSelectedId(null);
      setDraftTasks(null);
      setPlanNotice(null);
    }
  };

  const handleSelectSpecificationRun = useCallback((runId: string) => {
    setSource('real');
    setDiscussionRunId(runId);
    setSourceRunId(null);
    if (submittedRunId && runId.trim() !== sourceDiscussionId) selectTaskRun('');
  }, [selectTaskRun, sourceDiscussionId, submittedRunId]);

  /** 项目主理人提交想法：真实写入 B02 讨论服务。 */
  const handleCreateDiscussion = useCallback(async (payload: {
    idea: string;
    constraints: string;
    scenario: string;
    max_rounds: number;
  }, startAutomatically = true) => {
    const created = await createDiscussionRun(apiBase, payload);
    setAutoRun(startAutomatically ? { id: created.run.run_id, base: apiBase } : null);
    setSource('real');
    selectTaskRun('');
    setChatDraft(null);
    setDiscussion(created.run);
    setDiscussionRunId(created.run.run_id);
    setDiscussionView('live');
    setSourceRunId(null);
    setDesignSpec(null);
    setLoadedSpecification(null);
    setWorkbenchError('');
    setStage('roundtable');
  }, [apiBase, selectTaskRun]);

  const handleAdvanceDiscussion = useCallback(async (command: 'auto' | 'step' | 'recover' | 'resume' | 'pause' | 'approve') => {
    if (!discussion || advancing.current || discussionBusy) return;
    const { run_id: runId } = discussion;
    const eventId = discussion.events?.at(-1)?.event_id;
    advancing.current = true;
    if (command !== 'auto') {
      setAutoRun(command === 'pause' || command === 'step' ? null : { id: runId, base: apiBase });
    }
    setDiscussionBusy(true);
    setWorkbenchError('');
    try {
      const advance = async () => {
        if (command === 'recover') {
          const snapshot = await getDiscussionRun(apiBase, runId);
          if (!snapshot.supports_resume_only && !window.confirm('当前服务恢复后将连续执行，评审通过会直接定稿。是否同意继续？')) {
            return snapshot;
          }
          return recoverDiscussion(apiBase, runId, eventId ?? '', true);
        }
        if (command === 'resume') return resumeDiscussion(apiBase, runId);
        if (command === 'pause') return pauseDiscussion(apiBase, runId);
        // 旧服务也要在发送指令前核对快照，避免两个标签页重复推进。
        if (eventId) {
          const { run } = await getDiscussionRun(apiBase, runId);
          if (run.events?.at(-1)?.event_id !== eventId || run.status !== 'READY') {
            throw new Error('讨论进度已变化，已停止自动推进。请核对最新进度。');
          }
        }
        return stepDiscussion(apiBase, runId, eventId, command === 'approve' ? discussion.stage : undefined);
      };
      const { run } = navigator.locks
        ? await navigator.locks.request(`discussion:${apiBase}:${runId}`, { ifAvailable: true }, lock => {
          if (!lock) throw new Error('另一个标签页正在推进这条讨论。');
          return advance();
        }) : await advance();
      setDiscussion((current) => current?.run_id === runId && (current.events?.length ?? 0) <= (run.events?.length ?? 0) ? run : current);
      if (command === 'auto' && run.status === 'READY' && run.stage === discussion.stage
        && run.events?.at(-1)?.event_id === eventId) throw new Error('阶段没有变化，已停止自动推进。');
      if (!shouldAutoStep(run)) setAutoRun(null);
      await refreshMessages();
    } catch (caught) {
      setAutoRun(null);
      setWorkbenchError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      advancing.current = false;
      setDiscussionBusy(false);
    }
  }, [apiBase, discussion, discussionBusy, refreshMessages]);

  useEffect(() => {
    if (!autoRun) return;
    if (automatic && (!discussion || discussionBusy || advancing.current)) return;
    const timer = window.setTimeout(() => {
      if (!automatic || !discussion || !shouldAutoStep(discussion)) setAutoRun(null);
      else void handleAdvanceDiscussion('auto');
    }, automatic ? 200 : 0);
    return () => window.clearTimeout(timer);
  }, [autoRun, automatic, discussion, discussionBusy, handleAdvanceDiscussion]);

  const handleContinueWithIssues = useCallback(async (runId: string, payload: ContinueWithIssuesPayload) => {
    setDiscussionBusy(true);
    setWorkbenchError('');
    try {
      const continued = await continueDiscussionWithIssues(apiBase, runId, payload);
      setDiscussion((current) => current?.run_id === runId ? continued.run : current);
      setAutoRun(shouldAutoStep(continued.run) ? { id: runId, base: apiBase } : null);
      await refreshMessages();
    } catch (caught) {
      setWorkbenchError(caught instanceof Error ? caught.message : String(caught));
      throw caught;
    } finally {
      setDiscussionBusy(false);
    }
  }, [apiBase, refreshMessages]);

  const handleAppendDiscussion = useCallback(async (runId: string, payload: AppendDiscussionPayload) => {
    setDiscussionBusy(true);
    setWorkbenchError('');
    try {
      const appended = await appendDiscussion(apiBase, runId, payload);
      setDiscussion((current) => current?.run_id === runId ? appended.run : current);
      setAutoRun(shouldAutoStep(appended.run) ? { id: runId, base: apiBase } : null);
      await refreshMessages();
    } catch (caught) {
      setWorkbenchError(caught instanceof Error ? caught.message : String(caught));
      throw caught;
    } finally {
      setDiscussionBusy(false);
    }
  }, [apiBase, refreshMessages]);

  const handleUpdateMaxRounds = useCallback(async (runId: string, maxRounds: number) => {
    setDiscussionBusy(true);
    setWorkbenchError('');
    try {
      const updated = await updateDiscussionMaxRounds(apiBase, runId, maxRounds);
      setDiscussion((current) => current?.run_id === runId ? updated.run : current);
    } catch (caught) {
      setWorkbenchError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setDiscussionBusy(false);
    }
  }, [apiBase]);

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
      setDiscussion((current) => current?.run_id === confirmed.run.run_id ? confirmed.run : current);
    } catch (caught) {
      setWorkbenchError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setDiscussionBusy(false);
    }
  }, [apiBase, discussion]);

  /** 已确认 R1 → 设计规格 → 任务运行（阶段桥接）。 */
  const deliverySelector = (
    <label className="inline-select">交付类型
                  <select
                    aria-label="交付类型"
                    value={deliveryType}
                    onChange={(event) => setDeliveryType(event.target.value as typeof deliveryType)}
                  >
                    <option value="exe">Windows EXE 与网页</option>
                    <option value="single-page">单页网页交付</option>
                    <option value="full-web-project">完整前后端项目</option>
                  </select>
    </label>
  );
  const handleBridgeDiscussion = useCallback(async (runId?: string) => {
    const target = (runId ?? discussion?.run_id ?? discussionRunId).trim();
    if (!target) return;
    setDiscussionBusy(true);
    setWorkbenchError('');
    try {
      const created = await createTaskRunFromDiscussion(apiBase, target, deliveryType);
      setDesignSpec(created.source);
      setDiscussionRunId(target);
      setSourceRunId(null);
      selectTaskRun(created.run.run_id);
      setSource('real');
      setStage('orchestrate');
      setPlanView('decomposition');
    } catch (caught) {
      setWorkbenchError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setDiscussionBusy(false);
    }
  }, [apiBase, deliveryType, discussion?.run_id, discussionRunId, selectTaskRun]);

  const handleLoadDesignSpec = useCallback(async () => {
    const runId = sourceRunId.trim();
    if (!runId) return;
    setSpecLoading(true);
    setWorkbenchError('');
    try {
      const [review, design] = await Promise.all([
        getSpecificationReview(apiBase, runId),
        getDesignSpec(apiBase, runId).catch(() => null),
      ]);
      setLoadedSpecification(review);
      setSpecDesign(design?.design_spec ?? null);
    } catch (caught) {
      setWorkbenchError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setSpecLoading(false);
    }
  }, [apiBase, sourceRunId]);

  const handleSaveLlmConfig = useCallback(async () => {
    setLlmSaving(true);
    setLlmConfigError('');
    try {
      let extraBody: Record<string, unknown> = {};
      try {
        const parsed = JSON.parse(llmExtraBody || '{}');
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) extraBody = parsed;
        else throw new Error('不是对象');
      } catch {
        throw new Error('高级参数格式不正确，请填写合法的 JSON 对象。');
      }
      const timeout = Number(llmTimeout || 45);
      if (!Number.isFinite(timeout) || timeout < 5 || timeout > 1200) {
        throw new Error('超时必须在 5—1200 秒之间');
      }
      const maxOutput = Number(llmMaxOutput || 8192);
      if (!Number.isInteger(maxOutput) || maxOutput < 256 || maxOutput > 131072) {
        throw new Error('最大回复长度必须在 256—131072 之间');
      }
      const updated = await updateLlmConfig(apiBase, {
        base_url: llmBaseUrl,
        model: llmModel,
        api_key: llmApiKey.trim() || undefined,
        enabled: true,
        timeout_seconds: timeout,
        max_output_tokens: maxOutput,
        extra_body: extraBody,
      });
      setLlmConfig(updated);
      setLlmApiKey('');
    } catch (caught) {
      setLlmConfigError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setLlmSaving(false);
    }
  }, [apiBase, llmApiKey, llmBaseUrl, llmExtraBody, llmMaxOutput, llmModel, llmTimeout]);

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

  const goToResolution = (view: StageKey) => {
    if ((view === 'spec' || view === 'requirements') && sourceDiscussionId) {
      handleSelectSpecificationRun(sourceDiscussionId);
    }
    setStage(view);
    if (view === 'overview') {
      requestAnimationFrame(() => modelSettingsRef.current?.scrollIntoView({ block: 'start' }));
    } else if (view === 'agents' || view === 'delivery') {
      requestAnimationFrame(() => document.querySelector(view === 'agents' ? '.agent-problems' : '.delivery-release')
        ?.scrollIntoView({ block: 'nearest' }));
    }
  };
  const recoverNode = isReal && !real.commandPending && !real.controlPending && !programBusy
    && !hasActiveTask && !taskRunPaused && taskRunStatus !== 'ABORTED' && !dirtyCount && !real.error
    ? (taskId: string, attempt?: number) => void real.recover(taskId, attempt) : undefined;
  const executionMonitor = isReal && hasCurrentRun && (
    <>
      {legacyRunner && executionMode === 'runner' && <div className="alert info">
        当前后端只提供节点状态。请在本次运行结束后重启后端，新运行将支持分步计时和并行执行。
      </div>}
      <ExecutionMonitor tasks={tasks} stale={Boolean(real.error)} onNavigate={goToResolution}
        onSelect={localStage === 'orchestrate' ? selectTask : openTaskInGraph}
        onRecover={localStage === 'orchestrate' ? recoverNode : undefined} />
    </>
  );
  const parallelSelector = !legacyRunner && (
    <label className="parallel-selector">执行方式
      <select value={maxParallel} disabled={hasActiveTask || programBusy || real.commandPending}
        onChange={(event) => setMaxParallel(event.target.value === '1' ? 1 : 2)}>
        <option value="2">独立任务并行（最多 2 个）</option>
        <option value="1">串行（适合限流接口）</option>
      </select>
    </label>
  );

  const connectionLabel = isReal
    ? real.error
      ? '真实接口 · 连接失败'
      : real.connection === 'offline'
        ? '真实接口 · 已离线（显示最近数据）'
        : real.connection === 'degraded'
          ? '真实接口 · 重连中'
          : real.connection === 'syncing'
            ? '真实接口 · 同步中…'
            : '真实接口 · 已同步'
    : simRunKey === 'large' ? '模拟数据 · 大型任务图' : '模拟数据 · 本地计划样本';

  const exportButtons = (withWorkflow: boolean) => (
    <div className="exports">
      <span className="exports-label">导出</span>
      <button onClick={() => exportSnapshot(tasks, buildExportContext())}>导出数据</button>
      {withWorkflow && (
        <>
          <button onClick={() => exportWorkflow(tasks, buildExportContext())}>流程文件 workflow.json</button>
          <button onClick={() => exportTaskMarkdown(tasks, buildExportContext())}>任务清单 task.md</button>
        </>
      )}
      <button onClick={() => exportTraceability(tasks, buildExportContext())}>导出追溯表</button>
      <button onClick={() => exportDefects(tasks, buildExportContext())}>导出缺陷清单</button>
      <button onClick={() => exportRunReport(tasks, reportLogs, reportAcks, buildExportContext())}>导出运行报告</button>
    </div>
  );

  const planViewLabel: Record<PlanView, string> = {
    decomposition: '任务分解',
    dag: '依赖 DAG',
    gantt: '甘特排期',
    timeline: '时间线',
    activity: '事件流',
  };

  const discussionReady = discussion?.status === 'COMPLETED';

  const modelSettings = (
    <details className="card card-pad model-settings" open ref={modelSettingsRef}>
      <summary className="config-summary">自定义模型设置</summary>
      <p className="muted">默认使用本地规则。模型配置只在本次服务运行期间生效，重启后清空。</p>
      <div className="btn-row model-settings-toolbar">
        <button type="button" className="btn" onClick={() => {
          setLlmBaseUrl('https://api.deepseek.com');
          setLlmModel('deepseek-chat');
          setLlmTimeout('45');
          setLlmMaxOutput('8192');
          setLlmExtraBody('{}');
        }}>
          DeepSeek 预设
        </button>
        <span role="status" className={'badge ' + (llmConfig?.enabled ? 'ready' : 'local')}>
          <i />{llmConfig?.enabled ? '已启用 · ' + llmConfig.model : '使用本地规则'}
        </span>
      </div>
      <form className="config-grid" autoComplete="off" onSubmit={(event) => { event.preventDefault(); void handleSaveLlmConfig(); }}>
        <label>
          模型服务地址
          <input
            aria-label="模型 API 地址"
            value={llmBaseUrl}
            onChange={(event) => setLlmBaseUrl(event.target.value)}
            required
          />
        </label>
        <label>
          模型名称
          <input
            aria-label="模型名称"
            value={llmModel}
            onChange={(event) => setLlmModel(event.target.value)}
            required
          />
        </label>
        <label>
          访问密钥（API Key）
          <input
            aria-label="模型 API Key"
            type="password"
            value={llmApiKey}
            onChange={(event) => setLlmApiKey(event.target.value)}
            autoComplete="new-password"
            placeholder={llmConfig?.key_configured ? '已配置，输入新的密钥可替换' : ''}
          />
        </label>
        <label>
          单次超时（5—1200 秒，可选）
          <input
            aria-label="超时（秒）"
            type="number"
            min={5}
            max={1200}
            step="any"
            value={llmTimeout}
            onChange={(event) => setLlmTimeout(event.target.value)}
          />
        </label>
        <label>
          最大回复长度（token，可选）
          <input
            aria-label="最大输出 token"
            type="number"
            min={256}
            max={131072}
            value={llmMaxOutput}
            onChange={(event) => setLlmMaxOutput(event.target.value)}
            title="每次回复最多生成的 token 数"
          />
        </label>
        <details className="config-advanced">
          <summary>高级设置（通常不用填）</summary>
          <label>
            扩展请求参数（JSON）
            <input
              aria-label="扩展请求参数（JSON）"
              value={llmExtraBody}
              onChange={(event) => setLlmExtraBody(event.target.value)}
            />
          </label>
        </details>
        {llmConfigError && <div className="alert error config-actions" role="alert">{llmConfigError}</div>}
        <div className="config-actions">
          <button type="submit" disabled={llmSaving || (!llmApiKey.trim() && !llmConfig?.key_configured)}>
            {llmSaving ? '保存中…' : '保存并启用'}
          </button>
        </div>
      </form>
    </details>
  );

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
        </div>

        {archiveStage && (
          <div className="header-right">
            <span className="badge neutral">只读归档</span>
            <button type="button" className="btn" onClick={() => handleNavigate('history')}>返回历史项目</button>
          </div>
        )}
        {!archiveStage && <div className="header-right">
          {frontendVersion?.version ? (
            <span
              className="badge sim"
              title={`构建于 ${frontendVersion.built_at || '未知'}；入口 ${frontendVersion.entry || 'index.html'}`}
            >
              前端版本 {frontendVersion.version}
            </span>
          ) : null}
          {isReal && <RepairPanel />}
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
        </div>}
      </header>

      <StageNav value={stage} onChange={handleNavigate} viewingArchive={Boolean(archiveStage)}
        doneKeys={archiveStage ? undefined : doneKeys} />

      {!archiveStage && workbenchError && (
        <div className="global-workbench-error" role="alert" style={{ gridColumn: '2' }}>
          工作台操作失败：{workbenchError}
          <button type="button" onClick={() => setWorkbenchError('')}>关闭</button>
        </div>
      )}

      <div className="app-main" style={{ gridColumn: '2' }}>
        <div className="app-content">
          {archivedProject && archiveStage && (
            <ArchivedProjectView key={archivedProject.process_url} apiBase={apiBase} project={archivedProject}
              stage={archiveStage} onNavigate={handleNavigate} />
          )}
          {localStage === 'overview' && (
            <div className="page">
              <ProjectOverview
                key={`overview-${source}`}
                apiBase={apiBase}
                source={source}
                currentProject={currentProject}
                simulationProjects={simulationProjects}
                selectedRunId={isReal ? submittedRunId : simulation?.meta.run_id ?? ''}
                onOpenSimulation={handleOpenSimulation}
                onOpenRun={handleOpenRun}
                onOpenDiscussion={handleOpenDiscussion}
                onCreate={handleCreateDiscussion}
                onDeleted={handleHistoryDeleted}
                modelSettings={modelSettings}
              />
            </div>
          )}

          {localStage === 'discussion' && (
            <div className="stage-panel">
              <div className="stage-panel-head">
                <h2>项目主理人</h2>
                <p>
                  提交后自动展开需求讨论。遇到必须澄清的问题、重大取舍或定稿前会询问你，期间可随时补充意见或暂停自动推进。
                </p>
              </div>

              <section className="card discussion-stage-card">
                <div className="card-head">
                  <div>
                    <h3>提交想法</h3>
                    <p>到「需求讨论」回答问题、补充约束。评审达成一致并定稿后，可进入开发阶段。</p>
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
                        placeholder="例如：首期只做核心功能，不接入支付"
                      />
                    </div>
                    <div className="field" style={{ marginTop: 10 }}>
                      <label htmlFor="discussion-max-rounds">最多讨论几轮（到上限自动停止并列出待处理问题）</label>
                      <select
                        id="discussion-max-rounds"
                        aria-label="讨论轮数上限"
                        value={discussionMaxRounds}
                        onChange={(event) => setDiscussionMaxRounds(Number(event.target.value))}
                      >
                        {[1, 2, 3, 4, 5].map((value) => (
                          <option key={value} value={value}>{value} 轮</option>
                        ))}
                      </select>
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
                            max_rounds: discussionMaxRounds,
                          })}
                          disabled={discussionBusy || !discussionIdea.trim()}
                        >
                          开始讨论
                        </button>
                        <button type="button" className="btn" disabled={!discussion}
                          onClick={() => { setDiscussionView('live'); setStage('roundtable'); }}>
                          {discussion && discussionDecision(discussion) ? '查看待确认事项' : '查看讨论进度'}
                        </button>
                        {deliverySelector}
                        <button type="button" className="btn primary" onClick={() => void handleBridgeDiscussion()} disabled={discussionBusy || !discussionReady}>
                          进入开发阶段
                        </button>
                      </div>
                      <span className="composer-hint" title={discussion?.run_id}>
                        {discussion
                          ? `${narrativeForDiscussionStage(discussion.stage)} · ${narrativeForDiscussionStatus(discussion.status)}`
                          : '尚未创建讨论'}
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
                        <dt>当前阶段</dt><dd>{discussion ? narrativeForDiscussionStage(discussion.stage) : '—'}</dd>
                        <dt>讨论轮次</dt><dd>{discussion ? `${discussion.round ?? 0} / ${discussion.max_rounds ?? '—'}` : '—'}</dd>
                        <dt>观点 / 异议</dt><dd>{discussion ? `${discussion.blackboard?.claims?.length ?? 0} / ${discussion.blackboard?.objections?.length ?? 0}` : '—'}</dd>
                      </dl>
                    </section>
                    <section className="card card-pad" aria-label="你的补充">
                      <div className="card-head" style={{ marginBottom: 8 }}>
                        <h3>你的补充</h3>
                        <span className="badge neutral">{messages.length} 条</span>
                      </div>
                      <p className="muted">已收到，会带入后续讨论。</p>
                      {messages.length === 0 ? (
                        <p className="empty-state">暂无补充记录</p>
                      ) : (
                        <ul className="plain-list">
                          {messages.slice(0, 5).map((message) => (
                            <li key={message.message_id} style={{ marginBottom: 10 }}>
                              <div>{message.content}</div>
                              <small className="muted">{formatDateTime(message.created_at)}</small>
                              <div>
                                <span className={`badge ${message.consumed_at ? 'ready' : 'neutral'}`}>
                                  {message.consumed_at ? '已带入后续讨论' : '待处理'}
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
                          aria-label="讨论编号"
                          value={discussionRunId}
                          onChange={(event) => handleSelectSpecificationRun(event.target.value)}
                          placeholder="RUN-XXXXXXXXXX"
                        />
                        <button type="button" onClick={() => void handleBridgeDiscussion(discussionRunId)} disabled={discussionBusy || !discussionRunId.trim()}>
                          载入项目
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

          {localStage === 'roundtable' && (
            <div className="page">
              <RoundTableView
                key={`${discussionRunId}:${discussionView}`}
                runId={activeDiscussionId}
                initialView={discussionView}
                discussion={discussion}
                readError={discussionReadError?.runId === activeDiscussionId ? discussionReadError.message : ''}
                messageError={discussionMessageError?.runId === activeDiscussionId ? discussionMessageError.message : ''}
                designSpec={designSource?.run_id === activeDiscussionId ? designSpec : null}
                chatDraft={chatDraft?.runId === discussionRunId ? chatDraft.text : ''}
                onChatDraftChange={(text) => setChatDraft({ runId: discussionRunId, text })}
                messages={messages}
                onSend={handleRoundtableSend}
                onStep={() => void handleAdvanceDiscussion('step')}
                automatic={automatic}
                onContinue={() => setAutoRun({ id: activeDiscussionId, base: apiBase })}
                onStopAuto={() => setAutoRun(null)}
                onApprove={() => void handleAdvanceDiscussion('approve')}
                onPause={() => void handleAdvanceDiscussion('pause')}
                onRecover={() => void handleAdvanceDiscussion('recover')}
                onConfirm={() => void handleConfirmDiscussion()}
                onResume={() => void handleAdvanceDiscussion('resume')}
                onContinueWithIssues={handleContinueWithIssues}
                onUpdateMaxRounds={(maxRounds) => discussion && void handleUpdateMaxRounds(discussion.run_id, maxRounds)}
                apiBase={apiBase}
                onAppendDiscussion={handleAppendDiscussion}
                stepping={discussionBusy}
                stepError={workbenchError}
                onOpenRequirements={() => setStage('requirements')}
                onOpenDiscussion={() => setStage('discussion')}
              />
            </div>
          )}

          {localStage === 'requirements' && (
            <div className="stage-panel">
              {deliverySelector}
              <RequirementsView
                key={`requirements-${source}`}
                apiBase={apiBase}
                source={source}
                selectedRunId={discussionRunId}
                onSelectRun={handleSelectSpecificationRun}
                onReturnToDiscussion={(runId) => handleOpenDiscussion(runId)}
                onCreateTaskRun={(runId) => void handleBridgeDiscussion(runId)}
              />
            </div>
          )}

          {localStage === 'spec' && (
            <div className="stage-panel">
              <div className="page-head">
                <div className="page-head-text">
                  <h2>规格与计划</h2>
                  <p>查看设计规格与版本记录，或从已确认的需求生成任务计划。</p>
                </div>
                <div className="page-head-actions">
                  <span className={`badge ${llmConfig?.enabled ? 'ready' : 'local'}`}>
                    <i />{llmConfig?.enabled ? `模型已连接 · ${llmConfig.model}` : '离线演示'}
                  </span>
                </div>
              </div>

              {deliverySelector}
              <BaselineCard spec={baselineForReview} planVersion={meta?.plan_version} specVersion={meta?.spec_version} />

              <section className="card">
                <div className="card-head">
                  <div>
                    <h3>设计规格查看</h3>
                    <p>输入讨论编号，查看或下载该版本的设计规格。</p>
                  </div>
                </div>
                <div className="spec-source-row">
                  <input
                    aria-label="讨论编号"
                    value={sourceRunId}
                    disabled={specLoading}
                    onChange={(event) => setSourceRunId(event.target.value)}
                    placeholder="输入讨论编号，如 RUN-XXXX"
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
                {specification && !specification.design && <p className="empty-state">该讨论还没有生成需求定稿。</p>}
              </section>
              {specification?.design && specDesign && (
                <DisambiguationPanel
                  apiBase={apiBase}
                  runId={specification.run_id}
                  designSpec={specDesign}
                  onDesignSpecChange={(next) => {
                    setSpecDesign(next);
                    if (designSpec?.phase1_source && (designSpec.phase1_source as { run_id?: string }).run_id === specification.run_id) {
                      setDesignSpec(next);
                    }
                  }}
                />
              )}
              {specification?.design && <SpecificationDocumentView key={specification.design.filename} doc={specification.design} kind="设计规格" />}

              <VersionChain meta={meta} sourceLabel={isReal ? '真实运行' : '模拟运行'} />

              <details className="card spec-import">
                <summary>导入已有规格生成计划</summary>
                <div className="spec-launch-bar">
                  <div>
                    <strong>从设计规格直接生成任务计划</strong>
                    <span>填写规格文件路径，生成后可逐步执行或一次跑完。</span>
                  </div>
                  <input
                    aria-label="设计规格路径"
                    value={specPath}
                    onChange={(event) => setSpecPath(event.target.value)}
                    placeholder="例如：docs/spec.json"
                  />
                  <select
                    aria-label="任务分解模式"
                    value={decompositionMode}
                    onChange={(event) => setDecompositionMode(event.target.value as 'base' | 'enhanced' | 'hybrid')}
                  >
                    <option value="base">标准模式（稳定）</option>
                    <option value="enhanced">增强模式（规则补充）</option>
                    <option value="hybrid">混合模式（模型补充）</option>
                  </select>
                  <button type="button" onClick={() => void handleCreateFromSpec()} disabled={launching || !specPath.trim()}>
                    {launching ? '正在生成计划…' : '从设计规格启动'}
                  </button>
                </div>
              </details>
              {decompositionNotice && (
                <div className="muted" style={{ fontSize: 12 }}>
                  已生成任务计划（{decompositionNotice.mode}{decompositionNotice.model ? ` · ${decompositionNotice.model}` : ''}）
                </div>
              )}
              {workbenchError && <div className="alert error" role="alert">{workbenchError}</div>}
            </div>
          )}

          {localStage === 'orchestrate' && (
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
                    <span title="运行编号">{meta.run_id}</span>
                    <span>完成 {meta.completed}/{meta.total}</span>
                  </div>
                )}
                {exportButtons(true)}
              </div>

              <div className="run-controls">
                <strong>运行控制</strong>
                {executionMode === 'runner' && parallelSelector}
                <button onClick={() => void handleDriveStep()} disabled={!canDriveTaskRun}>推进一步</button>
                <button onClick={() => void handleDriveRun()} disabled={!canDriveTaskRun}>运行至完成</button>
                <button onClick={() => void real.changeControl('pause')} disabled={!canStopTaskRun || !taskRunActive}>暂停</button>
                <button onClick={() => void real.changeControl('resume')} disabled={!canStopTaskRun || !taskRunPaused}>继续</button>
                <button onClick={() => void real.changeControl('abort')} disabled={!canStopTaskRun}>中止</button>
                {taskRunPaused && <span role="status">运行已暂停，已派发任务可以收尾。</span>}
                {taskRunStatus === 'ABORTED' && <span role="status">运行已中止，已派发任务可以收尾。</span>}
                <button onClick={() => void real.replay()} disabled={!isReal || !submittedRunId || real.loading}>回放校验</button>
                <button onClick={() => void real.restore()} disabled={!isReal || !submittedRunId || real.loading}>断点恢复</button>
                {real.commandPending && !hasActiveTask && <span role="status">正在处理运行指令…</span>}
                <span className="hint">
                  {drivePending && <span className="run-active-hint">{drivePending === 'run' ? '正在执行并同步进度' : '正在推进当前任务'} · </span>}
                  事件游标 #{real.eventCursor} · {isReal && real.lastUpdated
                    ? `最近同步 ${new Date(real.lastUpdated).toLocaleTimeString()}`
                    : isReal ? '等待首次同步' : '模拟数据不发送控制指令'}
                </span>
              </div>

              {real.replayResult && isReal && (
                <div className={`alert ${real.replayResult.consistent ? 'success-alert' : 'error'}`}>
                  回放校验：{real.replayResult.consistent
                    ? '与记录一致'
                    : `发现 ${real.replayResult.mismatches.length} 处不一致`}
                  （共 {real.replayResult.eventCount} 条事件）
                </div>
              )}

              {isReal && real.error && (
                <div className="alert error" role="alert">
                  无法读取真实任务运行：{real.error}
                  <div className="muted detail-hint">
                    请确认后端服务已启动，并已创建对应的任务运行。
                    {tasks.length > 0 ? ' 当前显示的是最近一次成功同步的数据。' : ''}
                  </div>
                </div>
              )}

              {isReal && real.commandError && (
                <div className="alert error" role="alert">运行操作失败：{real.commandError}</div>
              )}

              {executionMonitor}
              <div className="graph-area">
                <div className="plan-view-switch" role="group" aria-label="任务计划视图">
                  <strong>任务计划视图</strong>
                  {(['decomposition', 'dag', 'gantt', 'timeline', 'activity'] as const).map((option) => (
                    <button
                      key={option}
                      type="button"
                      className={planView === option ? 'active' : ''}
                      aria-pressed={planView === option}
                      onClick={() => setPlanView(option)}
                    >
                      {planViewLabel[option]}
                    </button>
                  ))}
                  <span>{planTasks.length} 个任务 · {planTasks.reduce((total, task) => total + task.depends_on.length, 0)} 条依赖</span>
                  {dirtyCount > 0 && !savedToOpen && <span className="draft-badge">有未保存的修改 ({dirtyCount})</span>}
                  <button type="button" disabled={(!savedToOpen && dirtyCount === 0) || !isReal || !meta?.plan_id || savingPlan} onClick={() => void handleSavePlan()}>
                    {savingPlan ? '保存中…' : savedToOpen ? '打开已保存计划' : '保存为新版本'}
                  </button>
                  {planNotice && <span className="plan-notice" role="status">{planNotice}</span>}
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
                  ) : planView === 'decomposition' ? (
                    <TaskDecompositionView
                      key={`${apiBase}:${meta?.plan_id ?? simRunKey}`}
                      apiBase={apiBase}
                      planId={isReal ? meta?.plan_id : undefined}
                      planVersion={meta?.plan_version}
                      tasks={planTasks}
                      selectedId={selectedId}
                      onSelectTask={selectTask}
                    />
                  ) : planView === 'dag' ? (
                    <Suspense fallback={<div className="canvas-empty">正在加载任务图…</div>}>
                      <TaskGraph
                        key={isReal ? `real:${submittedRunId}` : `sim:${simRunKey}`}
                        tasks={planTasks}
                        runId={meta?.run_id}
                        selectedId={selectedId}
                        editingDisabled={savingPlan || Boolean(savedToOpen)}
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
                <strong>模块进度：</strong>
                {['B01', 'B02', 'B03', 'B04', 'B05', 'B06'].map((block) => {
                  const owned = tasks.filter((task) => task.block_id === block);
                  const running = owned.filter((task) => task.status === 'RUNNING' || task.status === 'REVIEWING').length;
                  return (
                    <span key={block} className={`agent-chip ${running > 0 ? 'busy' : ''}`} title={block}>
                      {blockName(block)}：{owned.length === 0 ? '无任务' : running > 0 ? `进行中 ${running}` : `${owned.length} 个任务`}
                    </span>
                  );
                })}
                <button type="button" className="text-link" onClick={() => setStage('agents')}>
                  查看智能体执行 →
                </button>
              </div>
            </div>
          )}

          {localStage === 'agents' && (
            <div className="stage-panel">
              {executionMonitor}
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

          {localStage === 'delivery' && (
            <div className="stage-panel delivery-page">
              <div className="page-head">
                <div className="page-head-text">
                  <h2>成果交付</h2>
                  <p>查看网页预览、下载源码压缩包，并查看测试结果与运行记录。</p>
                </div>
                <div className="page-head-actions">
                  <span className={`badge ${isReal ? 'real' : 'sim'}`}><i />{isReal ? '真实数据' : '演示数据'}</span>
                </div>
              </div>

              {tasks.length === 0 ? (
                <div className="stage-card delivery-empty">
                  {programBusy ? <p role="status">正在启动真实生成…</p> : (
                    <>
                      {programError?.runId === submittedRunId && <p className="alert error" role="alert">{programError.message}</p>}
                      <div className="delivery-empty-head">
                        <span className="delivery-empty-mark" aria-hidden="true">交付</span>
                        <div>
                          <h3>还没有加载项目运行</h3>
                          <p>选择一个已跑通的项目查看交付成果，或前往「编排与执行」输入运行编号加载。</p>
                        </div>
                      </div>
                      {isReal && deliveryRuns.length > 0 && (
                        <div className="delivery-run-list" aria-label="已跑通的项目运行">
                          {deliveryRuns.filter((run) => run.status === 'SUCCEEDED').slice(0, 6).map((run) => (
                            <button
                              type="button"
                              key={run.run_id}
                              className="delivery-run-card"
                              onClick={() => handleOpenDeliveryRun(run.run_id)}
                            >
                              <strong>{run.plan_title?.trim() || run.project_id || run.run_id}</strong>
                              <small>{run.run_id} · {narrativeForStatus(run.status ?? 'SUCCEEDED')}</small>
                            </button>
                          ))}
                        </div>
                      )}
                      <div className="btn-row delivery-empty-actions">
                        <button type="button" className="btn" onClick={() => setStage('orchestrate')}>打开编排与执行</button>
                      </div>
                    </>
                  )}
                </div>
              ) : (
                <div className="delivery-grid">
                  {executionMode === 'runner' && !deliveryPackage && executionMonitor}
                  {isReal && hasCurrentRun && <DeliveryReviewPanel
                    key={apiBase+submittedRunId} base={apiBase} runId={submittedRunId} runStatus={taskRunStatus}
                    taskId={feedbackTarget?.run===submittedRunId ? feedbackTarget.task : undefined}
                    onVersion={handleOpenDeliveryRun} onExecute={handleOpenRun}
                    onRequirements={()=>setStage('requirements')} />}
                  <section className="requirement-section delivery-card delivery-release">
                    <h3>项目程序</h3>
                    {deliveryPackage ? (
                      <>
                        <p>{deliveryPackage.filename} · {(deliveryPackage.bytes / 1024).toFixed(0)} KB · Windows x64</p>
                        {deliveryPackage.verification && <p className="muted">{deliveryPackage.verification === 'signed'
                          ? '打包节点通过 · 签名测试已校验'
                          : '打包节点通过 · 本地声明式检查'}</p>}
                        <p className="mono muted">SHA-256 {deliveryPackage.sha256}</p>
                        <div className="btn-row delivery-actions">
                          <a className="btn primary" href={deliveryPackage.url} download={deliveryPackage.filename}>下载 Windows EXE</a>
                        </div>
                      </>
                    ) : !isReal ? (
                      <>
                        <p className="muted">加载项目运行后可生成 Windows EXE。</p>
                        <div className="btn-row delivery-actions">
                          <button type="button" className="btn" onClick={() => setStage('orchestrate')}>打开编排与执行</button>
                        </div>
                      </>
                    ) : !hasProgramTask ? (
                      <>
                        <p className="muted">此计划缺少可生成的交付节点。可从设计规格创建新版计划。</p>
                        <div className="btn-row delivery-actions">
                          <button type="button" className="btn" onClick={() => {
                            if (sourceDiscussionId) setSourceRunId(sourceDiscussionId);
                            setStage(sourceDiscussionId ? 'spec' : 'orchestrate');
                          }}>前往生成新版计划</button>
                        </div>
                      </>
                    ) : (
                      <>
                        {programInProgress ? (
                          <div className="program-progress" role="status">
                            <p>{taskRunPaused ? '已暂停派发，当前任务正在收尾'
                              : taskRunStatus === 'ABORTED' ? '已停止派发，当前任务正在收尾' : `正在生成 ${deliveryLabel}`}
                              {executionMode === 'runner' && meta ? ` · 已完成 ${meta.completed}/${meta.total} 个任务` : '…'}</p>
                            {executionMode === 'runner' && meta && <progress aria-label="生成进度" value={meta.completed} max={meta.total} />}
                          </div>
                        ) : (
                          <p className="muted">{taskRunPaused && executionMode === 'runner'
                            ? '生成已暂停。可在「编排与执行」恢复运行。'
                            : executionMode === 'mock'
                              ? `当前为模拟运行。生成时会根据同一版计划新建真实运行并调用${llmConfig?.enabled ? ` ${llmConfig.model}` : '已配置的模型'}。`
                              : stoppedProgram
                                ? retryProgram ? '处理上方问题后可重试失败任务，已通过的节点会保留。'
                                  : '请先查看上方问题并调整任务计划或验收条件。'
                                : `使用已配置的模型生成${deliveryLabel}。`}</p>
                        )}
                        {dirtyCount > 0 && <p className="muted">请先在「编排与执行」保存节点修改。</p>}
                        {programError && programError.runId === meta?.run_id && <p role="alert" className="danger-text">{programError.message}</p>}
                        <div className="btn-row delivery-actions">
                          {parallelSelector}
                          <button type="button" className="btn primary"
                            disabled={programInProgress || savingPlan || dirtyCount > 0 || (executionMode === 'runner' && taskRunPaused)
                              || (stoppedProgram && !retryProgram)}
                            onClick={() => void startProgram()}>
                            {programInProgress ? '生成中…' : executionMode === 'runner' && (taskRunStatus === 'FAILED' || taskRunStatus === 'BLOCKED')
                              ? '重试失败任务' : executionMode === 'runner' && taskRunActive ? '继续生成项目程序' : '生成项目程序'}
                          </button>
                          {llmConfig?.enabled === false && <button type="button" className="btn" onClick={() => goToResolution('overview')}>打开模型设置</button>}
                          {(executionMode === 'runner' || dirtyCount > 0) && <button type="button" className="btn" onClick={() => setStage('orchestrate')}>查看编排进度</button>}
                        </div>
                      </>
                    )}
                  </section>
                  <section className="requirement-section delivery-card delivery-local">
                    <h3>预览与打包</h3>
                    <p className="muted">当前交付类型：<b>{deliveryLabel}</b></p>
                    {resolvedDeliveryType === 'full-web-project' && previewUrl && (
                      <p className="muted">静态预览仅展示前端页面。登录、数据读写等操作请在已启动的应用中验证。</p>
                    )}
                    <div className="delivery-primary-actions">
                      {previewUrl ? (
                        <a className="btn primary" href={previewUrl} target="_blank" rel="noopener noreferrer">{resolvedDeliveryType === 'full-web-project' ? '静态预览' : '打开预览'} ↗</a>
                      ) : null}
                      <button type="button" className="btn" onClick={() => void handleDeliveryAction('package')} disabled={Boolean(deliveryBusy)}>
                        {deliveryBusy === 'package' ? '打包中…' : '打包源码与清单'}
                      </button>
                      {packageUrl ? (
                        <a className="btn primary" href={deliveryPackageUrl(apiBase, activeRunId)} download={activeRunId+"-source.zip"}>下载源码包</a>
                      ) : null}
                      {manifestUrl ? (
                        <a className="btn" href={manifestUrl} target="_blank" rel="noopener noreferrer">查看打包清单</a>
                      ) : null}
                      {notesUrl ? (
                        <a className="btn" href={notesUrl} target="_blank" rel="noopener noreferrer">交付说明</a>
                      ) : null}
                    </div>
                    {showTaskExample && (
                      <div className="delivery-primary-actions" role="group" aria-label="内置任务管理示例">
                        {runtimeMeta ? (
                          <>
                            <a className="btn" href={`http://127.0.0.1:${runtimeMeta.port}/`} target="_blank" rel="noopener noreferrer">打开任务管理示例 ↗</a>
                            {ownerToken && <>
                              <button type="button" className="btn" onClick={() => void handleDeliveryAction('stop')} disabled={Boolean(deliveryBusy)}>停止示例后端</button>
                              <button type="button" className="btn" onClick={() => void handleDeliveryAction('restart')} disabled={Boolean(deliveryBusy)}>重启示例后端</button>
                            </>}
                            <span className="muted">PID {runtimeMeta.pid} · {runtimeMeta.host}:{runtimeMeta.port} · 日志 {runtimeMeta.log_path}</span>
                          </>
                        ) : previewUrl ? (
                          <button type="button" className="btn" onClick={() => void handleDeliveryAction('start')} disabled={Boolean(deliveryBusy)}>启动示例后端</button>
                        ) : (
                          <button type="button" className="btn" onClick={() => void handleDeliveryAction('scaffold')} disabled={Boolean(deliveryBusy)}>生成任务管理示例项目</button>
                        )}
                      </div>
                    )}
                    {(deliveryRoot || packagePath || manifestPath || notesPath) && (
                      <dl className="kv delivery-paths">
                        {deliveryRoot && <><dt>交付目录</dt><dd><code>{deliveryRoot}</code></dd></>}
                        {packagePath && <><dt>源码包</dt><dd className="delivery-file-row"><code>{packagePath}</code>
                          <button className="btn sm" onClick={() => void copyDeliveryPath(packagePath)}>{copiedPath === packagePath ? '已复制' : '复制路径'}</button>
                        </dd></>}
                        {manifestPath && <><dt>打包清单</dt><dd><code>{manifestPath}</code></dd></>}
                        {notesPath && <><dt>交付说明</dt><dd><code>{notesPath}</code></dd></>}
                      </dl>
                    )}
                    {deliveryNotice ? <div className="alert delivery-notice" role="status">{deliveryNotice}</div> : null}
                  </section>

                  <section className="requirement-section delivery-card">
                    <h3>过程产物（{deliverables.length}）</h3>
                    {deliverables.length === 0 ? (
                      <p className="empty-state">当前运行还没有登记产物</p>
                    ) : (
                      <div className="table-wrap">
                        <table>
                          <thead><tr><th>任务</th><th>路径</th><th>版本</th><th>说明</th></tr></thead>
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

                  <section className="requirement-section delivery-card">
                    <div className="card-head">
                      <div>
                        <h3>测试报告</h3>
                        <p>任务验收证据与检查结果。</p>
                      </div>
                      <span className="badge neutral">{deliveryEvidences.length} 项证据</span>
                    </div>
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

                  <section className="requirement-section delivery-card delivery-export-card">
                    <div className="card-head">
                      <div>
                        <h3>导出运行数据</h3>
                        <p>导出运行数据，便于留档或分享。</p>
                      </div>
                    </div>
                    {exportButtons(true)}
                  </section>
                </div>
              )}
            </div>
          )}

          {localStage === 'observation' && (
            <div className="page">
              <ObservationView
                key={[source, apiBase, submittedRunId, sourceDiscussionId].join('/')}
                source={source}
                executionMode={executionMode}
                apiBase={isReal ? apiBase : undefined}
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

          {localStage === 'history' && (
            <div className="stage-panel">
              <HistoryView
                key={`history-${source}`}
                apiBase={apiBase}
                source={source}
                onOpenDiscussion={(runId, linkedTaskRunId) => handleOpenDiscussion(runId, linkedTaskRunId, 'history')}
                onOpenRequirements={(runId, linkedTaskRunId) => handleOpenDiscussion(runId, linkedTaskRunId, 'requirements')}
                onOpenRun={handleOpenRun}
                onOpenArchive={handleOpenArchive}
                onDeleted={handleHistoryDeleted}
              />
            </div>
          )}
        </div>

        {panelOpen && localStage === 'orchestrate' && (
          <TaskDetailPanel
            key={`${source}:${meta?.run_id ?? ''}`}
            task={selectedTask}
            onFeedback={isReal && hasCurrentRun ? task => {
              setFeedbackTarget({run:submittedRunId,task});
              setPanelOpen(false);
              setStage('delivery');
            } : undefined}
            tasks={tasks}
            onNavigate={goToResolution}
            onRecover={recoverNode}
            dataSource={source}
            onClose={() => setPanelOpen(false)}
            onSelectTask={selectTask}
            onStep={() => void handleDriveStep()}
            onRun={() => void handleDriveRun()}
            canControl={canDriveTaskRun}
            busy={real.loading || Boolean(drivePending)}
            onEditTask={isReal && meta?.plan_id && !savingPlan && !savedToOpen ? editTask : undefined}
          />
        )}
      </div>
      {!archiveStage && planConflict && draftTasks && meta?.plan_id === planConflict.planId && (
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
