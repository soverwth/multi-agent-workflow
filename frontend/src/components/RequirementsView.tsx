import { useEffect, useMemo, useState, type ReactNode } from 'react';
import {
  acceptSemanticRisks,
  exportDiscussion,
  getDiscussionRun,
  getInterventionLog,
  getSpecificationReview,
  getVisualization,
  listDiscussionRuns,
  refineDesignContract,
  reviewDesignSemantics,
  updatePrdDocument,
  type DiscussionRun,
  type InterventionEntry,
  type PrdDocument,
  type RequirementItem,
  type SpecificationReview,
  type VisualizationData,
} from '../api/workbenchApi';
import {
  formatDateTime,
  narrativeForDiscussionStage,
  narrativeForDiscussionStatus,
} from '../constants/naturalLanguage';
import type { DataSource } from '../types/task';
import { download, downloadSpecification } from '../utils/export';
import { SpecificationBlocks, SpecificationDocumentView } from './SpecificationDocumentView';

/** 异议状态的中文文案；``deferred`` 是有条件收敛时带条件放行、待验证的异议。 */
const OBJECTION_STATUS_LABEL: Record<string, string> = {
  open: '待复核',
  responded: '已回应 · 暂缓',
  resolved: '已复核关闭',
  deferred: '带条件放行 · 待验证',
};

interface Props {
  apiBase: string;
  source: DataSource;
  selectedRunId: string;
  onSelectRun: (runId: string) => void;
  onCreateTaskRun: (runId: string) => void;
  onReturnToDiscussion: (runId: string) => void;
}

interface PrdEditorState {
  title: string;
  constraints: string;
  problem: string;
  assumptions: string;
  proposal: string;
  openQuestions: string;
  requirements: RequirementItem[];
}

type WorkspaceTab = 'document' | 'discussion' | 'design';

const PROPOSAL_LABELS: Record<string, string> = {
  user_context: '用户补充', frontend: '客户端', backend: '服务端', storage: '存储', api: '主要接口',
  title: '方案名称', background: '背景', summary: '方案说明', objectives: '产品目标',
  mvp: '首期范围', scope_in: '首期包含', scope_out: '首期不做', key_flows: '核心流程',
  privacy_and_security: '隐私与安全', architecture: '技术方案', risks: '风险与应对',
  risk: '风险', level: '等级', mitigation: '应对措施', validation_plan: '验证计划',
  hypotheses: '待验证假设', experiments: '验证方式', success_metrics: '成功指标',
  exit_criteria: '调整条件', open_questions: '开放问题',
};

function asText(value: string | string[] | undefined): string {
  return Array.isArray(value) ? value.join('\n') : value ?? '';
}

function asList(value: string | string[] | undefined): string[] {
  return Array.isArray(value) ? value : asText(value).split('\n').map((item) => item.trim()).filter(Boolean);
}

function sourceLabel(source: string): string {
  const labels: Record<string, string> = {
    llm: '真实模型讨论',
    'user-edit': '用户修订',
    'local-heuristic': '离线规则讨论',
    'local-offline-fallback': '离线规则讨论',
  };
  return labels[source] || source || '未记录';
}

function statusLabel(status: string): string {
  return { CONFIRMED: '已确认', IN_REVIEW: '讨论中', DRAFT: '草稿' }[status] || status;
}

function semanticRiskText(risk: string | Record<string, unknown>): string {
  if (typeof risk === 'string') return risk;
  const text = risk.content ?? risk.message ?? risk.summary ?? risk.detail;
  return typeof text === 'string' && text.trim() ? text.trim() : JSON.stringify(risk);
}

function proposalText(value: unknown): string {
  if (Array.isArray(value)) return value.map((item) => proposalText(item)).join('\n');
  if (value && typeof value === 'object') {
    const entries = Object.entries(value);
    if (entries.length === 1 && entries[0][0] === 'summary') return proposalText(entries[0][1]);
    return entries.map(([key, item]) => `${PROPOSAL_LABELS[key] || key}\n${proposalText(item)}`).join('\n\n');
  }
  return String(value ?? '');
}

function editorFromPrd(prd: PrdDocument): PrdEditorState {
  return {
    title: prd.title,
    constraints: prd.overview.constraints,
    problem: prd.overview.problem,
    assumptions: prd.overview.assumptions.join('\n'),
    proposal: proposalText(prd.proposal),
    openQuestions: prd.open_questions.join('\n'),
    requirements: prd.requirements.map((item) => ({
      ...item,
      acceptance: asList(item.acceptance),
      constraints: asList(item.constraints),
    })),
  };
}

function scalarText(value: unknown): string {
  if (value === null || value === undefined || value === '') return '未填写';
  if (typeof value === 'boolean') return value ? '是' : '否';
  return String(value);
}

function renderInlineMarkdown(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0];
    if (token.startsWith('**')) {
      nodes.push(<strong key={`${match.index}-b`}>{token.slice(2, -2)}</strong>);
    } else {
      nodes.push(<code key={`${match.index}-c`}>{token.slice(1, -1)}</code>);
    }
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function joinParagraphLines(lines: string[]): string {
  return lines.reduce((current, line) => {
    if (!current) return line.trim();
    const next = line.trim();
    if (!next) return current;
    const needsSpace = /[A-Za-z0-9,.;:!?)]$/.test(current) && /^[A-Za-z0-9(]/.test(next);
    return current + (needsSpace ? ' ' : '') + next;
  }, '');
}

function MarkdownText({ text }: { text: string }) {
  const lines = text.replace(/\r\n?/g, '\n').split('\n');
  const blocks: ReactNode[] = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) {
      index += 1;
      continue;
    }
    const fence = line.match(/^\s*```(.*)$/);
    if (fence) {
      const code: string[] = [];
      index += 1;
      while (index < lines.length && !/^\s*```/.test(lines[index])) {
        code.push(lines[index]);
        index += 1;
      }
      if (index < lines.length) index += 1;
      blocks.push(<pre className="proposal-md-code" key={`code-${index}`}><code>{code.join('\n')}</code></pre>);
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.+?)\s*#*$/);
    if (heading) {
      const level = Math.min(heading[1].length, 4);
      blocks.push(
        <h4 className={`proposal-md-heading proposal-md-h${level}`} key={`h-${index}`}>
          {renderInlineMarkdown(heading[2])}
        </h4>,
      );
      index += 1;
      continue;
    }
    if (/^\s*[-*+]\s+/.test(line)) {
      const items: string[] = [];
      while (index < lines.length && /^\s*[-*+]\s+/.test(lines[index])) {
        items.push(lines[index].replace(/^\s*[-*+]\s+/, ''));
        index += 1;
      }
      blocks.push(
        <ul className="proposal-md-list" key={`ul-${index}`}>
          {items.map((item, itemIndex) => <li key={itemIndex}>{renderInlineMarkdown(item)}</li>)}
        </ul>,
      );
      continue;
    }
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: string[] = [];
      while (index < lines.length && /^\s*\d+[.)]\s+/.test(lines[index])) {
        items.push(lines[index].replace(/^\s*\d+[.)]\s+/, ''));
        index += 1;
      }
      blocks.push(
        <ol className="proposal-md-list" key={`ol-${index}`}>
          {items.map((item, itemIndex) => <li key={itemIndex}>{renderInlineMarkdown(item)}</li>)}
        </ol>,
      );
      continue;
    }
    if (/^\s*>\s?/.test(line)) {
      const quotes: string[] = [];
      while (index < lines.length && /^\s*>\s?/.test(lines[index])) {
        quotes.push(lines[index].replace(/^\s*>\s?/, ''));
        index += 1;
      }
      blocks.push(
        <blockquote className="proposal-md-quote" key={`quote-${index}`}>
          {renderInlineMarkdown(joinParagraphLines(quotes))}
        </blockquote>,
      );
      continue;
    }
    const paragraph: string[] = [];
    while (index < lines.length && lines[index].trim()
      && !/^\s*(#{1,6}\s+|[-*+]\s+|\d+[.)]\s+|>\s?|```)/.test(lines[index])) {
      paragraph.push(lines[index]);
      index += 1;
    }
    blocks.push(<p className="proposal-md-paragraph" key={`p-${index}`}>{renderInlineMarkdown(joinParagraphLines(paragraph))}</p>);
  }
  return <div className="prd-proposal-markdown">{blocks}</div>;
}

function ProposalValue({ value }: { value: unknown }) {
  if (Array.isArray(value)) {
    if (!value.length) return <p className="prd-empty-inline">暂无</p>;
    return (
      <ul className="prd-proposal-list">
        {value.map((item, index) => (
          <li key={index}>
            {item && typeof item === 'object' && !Array.isArray(item) ? (
              <div className="prd-proposal-object">
                {Object.entries(item).map(([key, nested]) => (
                  <div key={key}>
                    <strong>{PROPOSAL_LABELS[key] || key}</strong>
                    {nested && typeof nested === 'object'
                      ? <ProposalValue value={nested} />
                      : <p>{scalarText(nested)}</p>}
                  </div>
                ))}
              </div>
            ) : renderInlineMarkdown(scalarText(item))}
          </li>
        ))}
      </ul>
    );
  }
  if (value && typeof value === 'object') {
    return (
      <div className="prd-proposal-fields">
        {Object.entries(value).map(([key, nested]) => (
          <section key={key}>
            <h4>{PROPOSAL_LABELS[key] || key}</h4>
            <ProposalValue value={nested} />
          </section>
        ))}
      </div>
    );
  }
  return <MarkdownText text={scalarText(value)} />;
}

function ProposalView({ proposal }: { proposal: Record<string, unknown> }) {
  if (!Object.keys(proposal).length) return <p className="empty-state">尚未形成产品方案。</p>;
  return <div className="prd-proposal"><ProposalValue value={proposal} /></div>;
}

export function RequirementsView({
  apiBase,
  source,
  selectedRunId,
  onSelectRun,
  onCreateTaskRun,
  onReturnToDiscussion,
}: Props) {
  const isReal = source === 'real';
  const [runs, setRuns] = useState<DiscussionRun[]>([]);
  const [loadedRun, setDetail] = useState<DiscussionRun | null>(null);
  const [loadedPrd, setPrd] = useState<PrdDocument | null>(null);
  const [loadedReview, setReview] = useState<SpecificationReview | null>(null);
  const [visualization, setVisualization] = useState<VisualizationData | null>(null);
  const [edition, setEdition] = useState<'standard' | 'brief' | 'full'>('standard');
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('document');
  const [reviewing, setReviewing] = useState<'refine' | 'review' | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [query, setQuery] = useState('');
  const [priority, setPriority] = useState('all');
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [editor, setEditor] = useState<PrdEditorState | null>(null);
  const [saving, setSaving] = useState(false);
  const [interventions, setInterventions] = useState<InterventionEntry[]>([]);
  const [semanticSelection, setSemanticSelection] = useState<Set<string>>(() => new Set());
  const [semanticReason, setSemanticReason] = useState('');
  const [semanticBusy, setSemanticBusy] = useState(false);
  const [semanticError, setSemanticError] = useState('');
  const [snapshotChange, setSnapshotChange] = useState(0);
  const detail = loadedRun?.run_id === selectedRunId ? loadedRun : null;
  const prd = loadedPrd?.run_id === selectedRunId ? loadedPrd : null;
  const specification = loadedReview?.run_id === selectedRunId && loadedReview.prd.revision === prd?.revision ? loadedReview : null;
  const loading = isReal && Boolean(selectedRunId) && !detail && !error;

  useEffect(() => {
    if (!isReal) return undefined;
    const controller = new AbortController();
    void listDiscussionRuns(apiBase, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setRuns(data.runs ?? []);
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : String(caught));
      });
    return () => controller.abort();
  }, [apiBase, isReal]);

  useEffect(() => {
    if (!isReal || !selectedRunId) return undefined;
    const controller = new AbortController();
    void Promise.all([
      getDiscussionRun(apiBase, selectedRunId, controller.signal),
      getSpecificationReview(apiBase, selectedRunId, controller.signal),
      getVisualization(apiBase, selectedRunId, controller.signal),
      getInterventionLog(apiBase, selectedRunId, controller.signal).catch(() => ({
        run_id: selectedRunId, interventions: [] as InterventionEntry[],
      })),
    ])
      .then(([detailData, review, visualData, interventionData]) => {
        if (controller.signal.aborted) return;
        setDetail(detailData.run);
        setPrd(review.prd);
        setReview(review);
        setVisualization(visualData);
        setInterventions(interventionData.interventions ?? []);
        setSemanticSelection(new Set());
        setSemanticReason('');
        setSemanticError('');
        setExpanded(new Set(review.prd.requirements.map((item) => item.req_id)));
        setEditor(null);
        setActiveTab('document');
        setError('');
        setNotice('');
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) {
          setError(caught instanceof Error ? caught.message : String(caught));
          setDetail(null);
          setPrd(null);
        }
      });
    return () => controller.abort();
  }, [apiBase, isReal, selectedRunId, snapshotChange]);

  // A user can open this tab while a step is in flight. Re-read the complete
  // snapshot after the step, without polling finished documents or losing edits.
  useEffect(() => {
    if (!isReal || !detail || editor || saving || reviewing || detail.blackboard?.r1
      || !['READY', 'RUNNING'].includes(detail.status)) return;
    const controller = new AbortController();
    const timer = window.setInterval(async () => {
      try {
        const { run } = await getDiscussionRun(apiBase, detail.run_id, controller.signal);
        if (!controller.signal.aborted && (run.events?.at(-1)?.event_id !== detail.events?.at(-1)?.event_id
          || run.status !== detail.status || run.stage !== detail.stage)) {
          window.clearInterval(timer);
          setSnapshotChange(value => value + 1);
        }
      } catch { /* The current document remains readable while reconnecting. */ }
    }, 2500);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [apiBase, detail, editor, isReal, reviewing, saving]);

  const board = detail?.blackboard;
  const r1 = board?.r1 ?? null;
  const completion = specification?.completion_check ?? board?.completion_check ?? null;
  const canEnterDevelopment = Boolean(r1) && (completion ? completion.ready : true);
  const semanticReview = board?.semantic_review ?? null;
  const semanticStatus = String(semanticReview?.semantic_status || semanticReview?.status || '');
  const semanticRisks = Array.isArray(semanticReview?.risks) ? semanticReview!.risks! : [];
  const semanticRiskIds = semanticRisks.map((_, index) => `SR-${String(index + 1).padStart(2, '0')}`);
  const acceptedRiskIds = new Set(
    completion?.semantic_review?.accepted_risk_ids
    ?? board?.semantic_risk_acceptance?.accepted_risk_ids
    ?? []
  );
  const remainingRiskIds = completion?.semantic_review?.remaining_risk_ids
    ?? semanticRiskIds.filter((id) => !acceptedRiskIds.has(id));
  const semanticPending = Boolean(semanticReview && semanticStatus !== 'PASSED' && semanticStatus !== 'pass');
  const reading = edition === 'full' ? undefined : specification?.[edition] ?? specification?.brief;
  const shown = reading ?? specification?.requirements;
  const activeEdition = !reading ? 'full' : reading === specification?.standard ? 'standard' : 'brief';
  const saveArchive = async (revision:number) => {
    try {
      const file = await exportDiscussion(apiBase, selectedRunId, revision);
      download(file.filename, file.content, file.mime);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '下载讨论归档失败');
    }
  };
  const requirementSections = new Map(shown?.sections
    .flatMap((section) => section.sections)
    .filter((section) => section.requirement_id)
    .map((section) => [section.requirement_id, section.blocks]));
  const priorities = useMemo(
    () => Array.from(new Set(prd?.requirements.map((item) => item.priority).filter(Boolean) ?? [])),
    [prd],
  );
  const filteredRequirements = useMemo(() => {
    if (!prd) return [];
    const keyword = query.trim().toLowerCase();
    return prd.requirements.filter((item) => {
      if (priority !== 'all' && item.priority !== priority) return false;
      if (!keyword) return true;
      const fields = [item.req_id, item.title, item.description, item.actor, asText(item.preconditions),
        asText(item.main_flow), asText(item.exception_flows), asText(item.acceptance), asText(item.constraints)];
      return fields.join(' ').toLowerCase().includes(keyword);
    });
  }, [prd, priority, query]);
  const editorDirty = useMemo(
    () => Boolean(prd && editor && JSON.stringify(editor) !== JSON.stringify(editorFromPrd(prd))),
    [editor, prd],
  );

  const handleDesignReview = async (action: 'refine' | 'review') => {
    if (!selectedRunId || !r1) return;
    setReviewing(action);
    setError('');
    try {
      if (action === 'refine') await refineDesignContract(apiBase, selectedRunId);
      await reviewDesignSemantics(apiBase, selectedRunId);
      setNotice('评审结果已更新。');
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      try {
        const latest = await getSpecificationReview(apiBase, selectedRunId);
        setReview((current) => current?.run_id === latest.run_id ? latest : current);
      } catch (caught) {
        setError((current) => current || (caught instanceof Error ? caught.message : String(caught)));
      }
      setReviewing(null);
    }
  };

  const handleAcceptSemanticRisks = async () => {
    if (!selectedRunId || semanticBusy) return;
    const riskIds = [...semanticSelection].filter((id) => !acceptedRiskIds.has(id));
    if (riskIds.length === 0) {
      setSemanticError('请先勾选要接受的语义风险。');
      return;
    }
    setSemanticBusy(true);
    setSemanticError('');
    try {
      await acceptSemanticRisks(apiBase, selectedRunId, {
        risk_ids: riskIds,
        reason: semanticReason.trim(),
      });
      const [detailData, reviewData, interventionData] = await Promise.all([
        getDiscussionRun(apiBase, selectedRunId),
        getSpecificationReview(apiBase, selectedRunId),
        getInterventionLog(apiBase, selectedRunId).catch(() => ({ run_id: selectedRunId, interventions: [] as InterventionEntry[] })),
      ]);
      setDetail(detailData.run);
      setPrd(reviewData.prd);
      setReview(reviewData);
      setInterventions(interventionData.interventions ?? []);
      setSemanticSelection(new Set());
      setSemanticReason('');
      setNotice(`已接受 ${riskIds.length} 条语义风险并记录理由；确认与当前 R1 哈希绑定，修改需求后会自动失效。`);
    } catch (caught: unknown) {
      setSemanticError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setSemanticBusy(false);
    }
  };

  const updateRequirement = (index: number, changes: Partial<RequirementItem>) => {
    setEditor((current) => current ? {
      ...current,
      requirements: current.requirements.map((item, itemIndex) => itemIndex === index ? { ...item, ...changes } : item),
    } : current);
  };

  const addRequirement = () => {
    setEditor((current) => {
      if (!current) return current;
      const largest = current.requirements.reduce((value, item) => {
        const match = item.req_id.match(/(\d+)$/);
        return Math.max(value, match ? Number(match[1]) : 0);
      }, 0);
      return {
        ...current,
        requirements: [...current.requirements, {
          req_id: `R${largest + 1}`,
          description: '',
          priority: 'P1',
          acceptance: [],
          constraints: [],
          status: r1 ? 'CONFIRMED' : 'IN_REVIEW',
        }],
      };
    });
  };

  const handleSave = async () => {
    if (!prd || !editor || !selectedRunId) return;
    setSaving(true);
    setError('');
    try {
      const result = await updatePrdDocument(apiBase, selectedRunId, {
        expected_revision: prd.revision,
        title: editor.title,
        overview: {
          constraints: editor.constraints,
          problem: editor.problem,
          assumptions: asList(editor.assumptions),
        },
        proposal: editor.proposal === proposalText(prd.proposal) ? prd.proposal : editor.proposal,
        requirements: editor.requirements,
        open_questions: asList(editor.openQuestions),
        note: '你在需求工作区保存修订',
      });
      setDetail(result.run);
      setPrd(result.prd);
      setEditor(null);
      setNotice(`修改已保存为 r${result.prd.revision}。之前的设计与风险确认需要重新生成。`);
      const latest = await getSpecificationReview(apiBase, selectedRunId);
      setReview(latest);
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setSaving(false);
    }
  };

  if (!isReal) {
    return (
      <div className="requirements-workspace">
        <div className="stage-panel-head">
          <h2>需求与方案</h2>
          <p>把讨论结果整理成可阅读、可修改、可下载的产品需求文档。</p>
        </div>
        <div className="prd-empty-guide">
          <h3>三步得到你的需求文档</h3>
          <ol>
            <li>在「项目主理人」中描述想做的产品和约束。</li>
            <li>让四位评审完成讨论、质疑与方案整合。</li>
            <li>回到这里检查、修改并下载需求文档。</li>
          </ol>
        </div>
      </div>
    );
  }

  return (
    <div className="requirements-workspace">
      <div className="requirements-title-row">
        <div className="stage-panel-head">
          <h2>需求与方案 · 产品需求文档</h2>
          <p>先看懂产品要做什么，再决定是否进入开发。所有修改都会保留为新版本。</p>
        </div>
        {prd && <span className={`badge ${prd.status === 'CONFIRMED' ? 'ready' : 'local'}`}>{statusLabel(prd.status)} · r{prd.revision}</span>}
      </div>

      <div className="requirement-select-bar">
        <label htmlFor="discussion-select">选择项目</label>
        <select id="discussion-select" value={selectedRunId} disabled={Boolean(editor) || Boolean(reviewing)}
          onChange={(event) => { setError(''); onSelectRun(event.target.value); }}>
          <option value="">请选择讨论运行</option>
          {runs.map((run) => <option key={run.run_id} value={run.run_id}>{run.idea} · {run.run_id}</option>)}
        </select>
        {selectedRunId && detail && (
          <button
            type="button"
            className="btn"
            onClick={() => onCreateTaskRun(selectedRunId)}
            disabled={!canEnterDevelopment}
            title={!r1 ? '生成需求定稿后才能进入开发' : !canEnterDevelopment ? '仍有待处理问题或阻断项，处理后才能进入开发' : '使用当前已确认需求进入开发阶段'}
          >
            进入开发阶段
          </button>
        )}
      </div>

      {error && <div className="alert error" role="alert"><strong>操作未完成：</strong>{error}</div>}
      {detail && prd && !r1 && !editor && (
        <div className="alert prd-notice" role="status">
          <span><strong>{prd.requirements.length ? '待评审草案' : '尚未生成需求草案'}</strong>
            {prd.requirements.length
              ? ` · ${sourceLabel(prd.generation_source)}。可先编辑并保存，再回到讨论核对并定稿。`
              : '　当前讨论还没有形成可验收的功能，请返回讨论继续推进。'}</span>
          <button type="button" className="btn" onClick={() => onReturnToDiscussion(detail.run_id)}>返回需求讨论</button>
        </div>
      )}
      {completion && r1 && (
        <div className={`alert ${completion.ready ? 'success-alert' : 'blocked'}`} role="status">
          <strong>{completion.ready ? '满足进入开发条件' : '尚未满足进入开发条件'}</strong>
          {!completion.ready && (
            <ul className="plain-list">
              {completion.blockers?.map((item, index) => <li key={index}>{item.message}</li>)}
            </ul>
          )}
          {(completion.accepted_items?.length ?? 0) > 0 && <span> 用户接受保留：{completion.accepted_items?.length} 项。</span>}
          {(completion.deferred_items?.length ?? 0) > 0 && <span> 暂缓待办：{completion.deferred_items?.length} 项。</span>}
        </div>
      )}
      {notice && (
        <div className="alert success-alert prd-notice" role="status">
          <span>{notice}</span>
          <button type="button" className="text-link" onClick={() => setNotice('')}>知道了</button>
        </div>
      )}
      {loading && <div className="prd-loading" role="status">正在整理项目文档…</div>}

      {detail && prd && !loading && (
        <>
          <nav className="prd-tabs" aria-label="需求与方案内容导航">
            <button type="button" className={activeTab === 'document' ? 'active' : ''} aria-current={activeTab === 'document' ? 'page' : undefined} onClick={() => setActiveTab('document')}>需求文档 <span>{prd.requirements.length}</span></button>
            <button type="button" className={activeTab === 'discussion' ? 'active' : ''} aria-current={activeTab === 'discussion' ? 'page' : undefined} onClick={() => setActiveTab('discussion')}>讨论过程 <span>{board?.claims?.length ?? 0}</span></button>
            <button type="button" className={activeTab === 'design' ? 'active' : ''} aria-current={activeTab === 'design' ? 'page' : undefined} onClick={() => setActiveTab('design')}>设计规格 <span>{specification?.design ? '已生成' : '待生成'}</span></button>
          </nav>

          {activeTab === 'document' && (
            <div className="prd-document-layout">
              <main className="prd-document" aria-label="需求规格">
                <header className="prd-document-header">
                  <div>
                    <h3>{prd.title}</h3>
                    <p>{(prd.requirements.length > 0 && reading?.summary) || prd.overview.problem || '尚未形成问题定义，可在编辑模式中补充。'}</p>
                  </div>
                  {!editor && (
                    <div className="prd-document-actions">
                      <button type="button" className="btn" onClick={() => { setEditor(editorFromPrd(prd)); setNotice(''); }}>编辑文档</button>
                      <button type="button" className="btn primary" disabled={!specification || !prd.requirements.length} aria-label="下载需求规格 Markdown"
                        onClick={() => shown && downloadSpecification(shown.filename, shown.markdown)}>{activeEdition === 'standard' ? '下载标准版' : activeEdition === 'brief' ? '下载精简版' : '下载文档'}</button>
                    </div>
                  )}
                </header>

                {!editor && prd.requirements.length > 0 && specification?.brief && (
                  <div className="prd-editions" role="group" aria-label="需求规格版本">
                    {specification.standard && <button type="button" aria-pressed={activeEdition === 'standard'} onClick={() => setEdition('standard')}>标准版</button>}
                    <button type="button" aria-pressed={activeEdition === 'brief'} onClick={() => setEdition('brief')}>精简版</button>
                    <button type="button" aria-pressed={activeEdition === 'full'} onClick={() => setEdition('full')}>详版</button>
                  </div>
                )}
                {(!reading || editor) && <div className="prd-meta-strip">
                  <span>版本 <strong>r{prd.revision}</strong></span>
                  <span>来源 <strong>{sourceLabel(prd.generation_source)}</strong></span>
                  <span>需求 <strong>{prd.requirements.length} 项</strong></span>
                  {prd.r1_id && <span>需求定稿 <strong>已生成</strong></span>}
                </div>}

                {editor ? (
                  <div className="prd-editor">
                    <div className="prd-editor-toolbar">
                      <div><strong>编辑模式</strong><span>{editorDirty ? '有未保存修改' : '内容与当前版本一致'}</span></div>
                      <div className="btn-row">
                        <button type="button" className="btn" onClick={() => setEditor(null)} disabled={saving}>取消</button>
                        <button type="button" className="btn primary" onClick={() => void handleSave()} disabled={saving || !editorDirty}>{saving ? '正在保存…' : '保存为新版本'}</button>
                      </div>
                    </div>
                    <div className="field">
                      <label htmlFor="prd-title">项目名称或想法</label>
                      <input id="prd-title" value={editor.title} onChange={(event) => setEditor({ ...editor, title: event.target.value })} />
                    </div>
                    <div className="grid-2">
                      <div className="field"><label htmlFor="prd-problem">要解决的问题</label><textarea id="prd-problem" value={editor.problem} onChange={(event) => setEditor({ ...editor, problem: event.target.value })} /></div>
                      <div className="field"><label htmlFor="prd-constraints">约束与目标</label><textarea id="prd-constraints" value={editor.constraints} onChange={(event) => setEditor({ ...editor, constraints: event.target.value })} /></div>
                    </div>
                    <div className="field"><label htmlFor="prd-assumptions">关键假设（每行一条）</label><textarea id="prd-assumptions" value={editor.assumptions} onChange={(event) => setEditor({ ...editor, assumptions: event.target.value })} /></div>
                    <div className="field"><label htmlFor="prd-proposal">产品方案</label><textarea id="prd-proposal" className="prd-proposal-editor" value={editor.proposal} onChange={(event) => setEditor({ ...editor, proposal: event.target.value })} /></div>

                    <section className="prd-edit-requirements">
                      <div className="prd-section-heading"><div><h4>功能需求</h4><p>每条需求都要有可检查的验收条件。</p></div><button type="button" className="btn" onClick={addRequirement}>添加需求</button></div>
                      {editor.requirements.map((item, index) => (
                        <div className="prd-requirement-editor" key={`${item.req_id}-${index}`}>
                          <div className="prd-requirement-editor-head">
                            <div className="field"><label htmlFor={`req-id-${index}`}>编号</label><input id={`req-id-${index}`} value={item.req_id} onChange={(event) => updateRequirement(index, { req_id: event.target.value })} /></div>
                            <div className="field"><label htmlFor={`req-priority-${index}`}>优先级</label><select id={`req-priority-${index}`} value={item.priority || 'P1'} onChange={(event) => updateRequirement(index, { priority: event.target.value })}>{!['P0', 'P1', 'P2'].includes(item.priority || '') && <option value={item.priority}>{item.priority}</option>}<option value="P0">P0 · 必须</option><option value="P1">P1 · 重要</option><option value="P2">P2 · 可选</option></select></div>
                            <button type="button" className="btn danger" onClick={() => { if (window.confirm(`确认移除需求 ${item.req_id}？保存后会生成新版本。`)) setEditor({ ...editor, requirements: editor.requirements.filter((_, itemIndex) => itemIndex !== index) }); }}>移除</button>
                          </div>
                          <div className="field"><label htmlFor={`req-description-${index}`}>需求描述</label><textarea id={`req-description-${index}`} value={item.description} onChange={(event) => updateRequirement(index, { description: event.target.value })} /></div>
                          <details className="prd-editor-details">
                            <summary>参与者与业务流程</summary>
                            <div className="grid-2">
                              <div className="field"><label htmlFor={`req-title-${index}`}>需求标题</label><input id={`req-title-${index}`} value={item.title || ''} onChange={(event) => updateRequirement(index, { title: event.target.value })} /></div>
                              <div className="field"><label htmlFor={`req-actor-${index}`}>参与者</label><input id={`req-actor-${index}`} value={item.actor || ''} onChange={(event) => updateRequirement(index, { actor: event.target.value })} /></div>
                            </div>
                            {([
                              ['preconditions', '前置条件'], ['main_flow', '主流程'], ['exception_flows', '异常与边界场景'],
                            ] as const).map(([field, label]) => (
                              <div className="field" key={field}>
                                <label htmlFor={`req-${field}-${index}`}>{label}（每行一条）</label>
                                <textarea id={`req-${field}-${index}`} value={asText(item[field])}
                                  onChange={(event) => updateRequirement(index, { [field]: event.target.value.split('\n') })} />
                              </div>
                            ))}
                          </details>
                          <div className="grid-2">
                            <div className="field"><label htmlFor={`req-acceptance-${index}`}>验收条件（每行一条）</label><textarea id={`req-acceptance-${index}`} value={asText(item.acceptance)} onChange={(event) => updateRequirement(index, { acceptance: event.target.value.split('\n') })} /></div>
                            <div className="field"><label htmlFor={`req-constraints-${index}`}>需求约束（每行一条）</label><textarea id={`req-constraints-${index}`} value={asText(item.constraints)} onChange={(event) => updateRequirement(index, { constraints: event.target.value.split('\n') })} /></div>
                          </div>
                        </div>
                      ))}
                    </section>
                    <div className="field"><label htmlFor="prd-open-questions">开放问题（每行一条）</label><textarea id="prd-open-questions" value={editor.openQuestions} onChange={(event) => setEditor({ ...editor, openQuestions: event.target.value })} /></div>
                    <p className="hint">保存会生成 r{prd.revision + 1} 并记录当前版本；如果其他人已先保存，系统会提示冲突而不会覆盖。</p>
                  </div>
                ) : !prd.requirements.length ? (
                  <section className="prd-doc-section">
                    <h4>讨论中的想法</h4>
                    <p>{prd.overview.problem || prd.title}</p>
                    {prd.open_questions.length > 0 && <><h4>待补充的问题</h4>
                      <ul>{prd.open_questions.map(question => <li key={question}>{question}</li>)}</ul></>}
                  </section>
                ) : (
                  <>
                    {shown?.sections.slice(0, 2).map((section) => (
                      <section className="prd-doc-section" key={section.title}>
                        <h4>{section.title}</h4>
                        <SpecificationBlocks blocks={section.blocks} />
                      </section>
                    ))}

                    {!reading && <section className="prd-doc-section">
                      <div className="prd-section-heading"><div><h4>产品方案</h4><p>范围、流程、风险与验证方式。</p></div></div>
                      <ProposalView proposal={prd.proposal} />
                    </section>}

                    <section className="prd-doc-section prd-requirements-section">
                      <div className="prd-section-heading"><div><h4>功能需求</h4><p>可搜索流程、异常和验收条件，也可按优先级筛选。</p></div><span className="badge neutral">{filteredRequirements.length} / {prd.requirements.length} 项</span></div>
                      <div className="prd-requirement-tools">
                        <div className="field prd-search"><label htmlFor="requirement-search">搜索需求</label><input id="requirement-search" type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="输入编号、功能或验收关键词" /></div>
                        <div className="field"><label htmlFor="priority-filter">优先级</label><select id="priority-filter" value={priority} onChange={(event) => setPriority(event.target.value)}><option value="all">全部优先级</option>{priorities.map((item) => <option key={item} value={item}>{item}</option>)}</select></div>
                        <button type="button" className="btn prd-expand-button" onClick={() => setExpanded(expanded.size === prd.requirements.length ? new Set() : new Set(prd.requirements.map((item) => item.req_id)))}>{expanded.size === prd.requirements.length ? '全部收起' : '全部展开'}</button>
                      </div>
                      <div className="prd-requirement-list">
                        {filteredRequirements.map((item) => {
                          const isOpen = expanded.has(item.req_id);
                          return (
                            <details className="prd-requirement" key={item.req_id} open={isOpen} onToggle={(event) => { const open = event.currentTarget.open; setExpanded((current) => { const next = new Set(current); if (open) next.add(item.req_id); else next.delete(item.req_id); return next; }); }}>
                              <summary><span className="prd-req-id">{item.req_id}</span><span className="prd-req-description">{item.title || item.description}</span><span className={`badge ${item.priority === 'P0' ? 'real offline' : item.priority === 'P1' ? 'info' : 'neutral'}`}>{item.priority || '未分级'}</span></summary>
                              <div className="prd-requirement-body">
                                <SpecificationBlocks blocks={requirementSections.get(item.req_id) ?? []} />
                                <p className="hint">状态：{statusLabel(item.status || 'IN_REVIEW')}</p>
                              </div>
                            </details>
                          );
                        })}
                      </div>
                      {!filteredRequirements.length && <div className="empty-state"><p>没有符合当前条件的需求。</p><button type="button" className="text-link" onClick={() => { setQuery(''); setPriority('all'); }}>清除筛选</button></div>}
                    </section>

                    {reading ? reading.sections.slice(3).map(section =>
                      <section className="prd-doc-section" key={section.title}>
                        <h4>{section.title}</h4><SpecificationBlocks blocks={section.blocks} />
                      </section>) : <section className="prd-doc-section">
                      <h4>开放问题</h4>
                      {prd.open_questions.length ? <ul className="prd-open-questions">{prd.open_questions.map((item, index) => <li key={index}>{item}</li>)}</ul> : <p>暂无开放问题。</p>}
                    </section>}
                  </>
                )}
              </main>

              <aside className="prd-side-panel" aria-label="文档信息与版本记录">
                <section>
                  <h3>阅读指南</h3>
                  <button className="btn sm" onClick={() => void saveArchive(prd.revision)}>下载本版讨论记录</button>
                  <p>来源 · {sourceLabel(prd.generation_source)}</p>
                  <p>优先检查 P0 需求和验收条件。开放问题没有答案时，不应急着进入开发。</p>
                </section>
                <section>
                  <h3>当前状态</h3>
                  <dl className="kv"><dt>文档状态</dt><dd>{statusLabel(prd.status)}</dd><dt>当前版本</dt><dd>r{prd.revision}</dd><dt>确认方式</dt><dd>{prd.confirmed_by.includes('user') ? '用户确认修订' : !prd.confirmed_by.length ? '待确认' : prd.generation_source === 'local-heuristic' ? '离线规则检查通过' : `${prd.confirmed_by.length} 位评审达成一致`}</dd><dt>最后更新</dt><dd>{formatDateTime(prd.edited_at || prd.updated_at)}</dd></dl>
                </section>
                <details className="prd-versions" open={prd.versions.length > 1}>
                  <summary>版本记录 <span>{prd.versions.length}</span></summary>
                  <ol>{prd.versions.map((version, index) => <li key={`${version.revision}-${version.r1_id || index}`}><div><strong>r{version.revision}</strong><span className={index === 0 ? 'current-version' : ''}>{index === 0 ? '当前' : '历史'}</span></div><p>{version.note || '版本快照'}</p><small>{sourceLabel(version.generation_source)} · {version.edited_at || '时间未记录'}</small>{version.r1_id && <code>{version.r1_id}</code>}
                    {index > 0 && (version.archive_sha256
                      ? <button className="btn sm" onClick={() => void saveArchive(version.revision)}>下载 r{version.revision} 讨论归档</button>
                      : <small>历史版本未保存讨论归档</small>)}</li>)}</ol>
                </details>
              </aside>
            </div>
          )}

          {activeTab === 'discussion' && (
            <div className="prd-secondary-view">
              <div className="requirement-summary">
                <div className="metric"><strong>{narrativeForDiscussionStage(detail.stage)}</strong><span>当前阶段</span></div>
                <div className="metric"><strong>{narrativeForDiscussionStatus(detail.status)}</strong><span>运行状态</span></div>
                <div className="metric"><strong>{detail.round ?? 0} / {detail.max_rounds ?? '—'}</strong><span>讨论轮次</span></div>
                <div className="metric"><strong>{board?.claims?.length ?? 0}</strong><span>独立观点</span></div>
              </div>

              <section className="requirement-section">
                <div className="prd-section-heading"><div><h3>四个角色的独立观点</h3><p>这些观点是方案的依据来源，不属于需求文档正文。</p></div></div>
                {board?.claims?.length ? <div className="discussion-card-grid">{board.claims.map((claim) => <article className="discussion-card" key={claim.claim_id}><span>{claim.role}</span><h4>{claim.claim}</h4><p>{claim.reason || '未记录理由'}</p>{claim.evidence && <small>依据：{claim.evidence}</small>}</article>)}</div> : <p className="empty-state">尚未进行独立发散。</p>}
              </section>

              <section className="requirement-section">
                <h3>异议与决定</h3>
                <div className="requirement-grid">
                  <div><b>异议处理</b>{board?.objections?.length ? <ul>{board.objections.map((item) => <li key={item.objection_id}><strong>{item.objection_id} · {item.content}</strong><br />{OBJECTION_STATUS_LABEL[item.status ?? ''] ?? item.status ?? '未记录状态'}{item.response ? ` · ${item.response}` : ''}{item.verification_needed ? <><br /><span className="muted">待验证：{item.verification_needed}</span></> : null}</li>)}</ul> : <p>暂无异议记录。</p>}</div>
                  <div><b>讨论决定</b>{board?.decisions?.length ? <ul>{board.decisions.map((item, index) => <li key={item.decision_id ?? index}>{item.decided_by ? `${item.decided_by}：` : ''}{item.content}{item.response && <><br />回应：{item.response}</>}</li>)}</ul> : <p>暂无决定记录。</p>}</div>
                </div>
              </section>

              <section className="requirement-section">
                <h3>评审达成一致</h3>
                {board?.signoffs?.length ? <div className="stances">{board.signoffs.map((item, index) => { const cls = item.stance === 'Agree' ? 'agree' : item.stance === 'Disagree' ? 'disagree' : item.stance === 'Conditional' ? 'conditional' : 'pending'; return <div className={`stance ${cls}`} key={index}><div className="stance-head"><b>{item.role}</b><span className={`badge ${cls === 'agree' ? 'ready' : cls === 'disagree' ? 'real offline' : cls === 'conditional' ? 'local' : 'neutral'}`}>{item.stance === 'Agree' ? '赞同' : item.stance === 'Disagree' ? '反对' : item.stance === 'Conditional' ? '有条件赞同' : item.stance}</span></div><small>{item.reason || '未给出理由'}</small></div>; })}</div> : <p className="empty-state">尚无角色表态。</p>}
                <p className="hint">需求定稿由四位评审达成一致后生成；你之后编辑的内容会明确标为「你的修订」，不会伪装成评审的新确认。</p>
              </section>

              <section className="requirement-section">
                <h3>讨论过程与质量评分</h3>
                <div className="requirement-grid">
                  <div><b>观点与异议变化</b>{visualization?.visual_history.length ? <ul className="plain-list">{visualization.visual_history.map((item) => <li key={item.change_id}><strong>{item.change_id} · {item.action}</strong>：{item.reason || '未记录原因'}<br /><span className="muted">观点 +{item.added_claims?.length ?? 0} / -{item.removed_claims?.length ?? 0}；异议 +{item.added_objections?.length ?? 0} / -{item.removed_objections?.length ?? 0}</span></li>)}</ul> : <p>尚未记录变化。</p>}</div>
                  <div><b>质量评分（每项 5 分）</b>{visualization?.scorecard.length ? <ul className="plain-list">{visualization.scorecard.map((item, index) => <li key={`${item.stage}-${item.dimension}-${index}`}><strong>{item.stage} · {item.dimension}：{item.score}/5</strong><br /><span className="muted">{item.reason}</span></li>)}</ul> : <p>尚未执行共识评分。</p>}</div>
                  <div><b>追问与回答记录</b>{visualization?.clarification_history.length ? <ul className="plain-list">{visualization.clarification_history.map((item) => <li key={item.round}><strong>第 {item.round} 轮 · {item.generation_source || '来源未记录'}</strong><br />回答：{item.answer || '本轮仅生成问题'}<br />问题：{item.questions.join('；') || '无'}</li>)}</ul> : <p>尚未发起动态澄清。</p>}</div>
                </div>
              </section>
              {detail.failure && <div className="alert error">讨论失败：{detail.failure.message || '未知原因'}（{narrativeForDiscussionStage(detail.failure.stage || detail.stage)}）</div>}
            </div>
          )}

          {activeTab === 'design' && (
            <div className="prd-secondary-view">
              {specification?.design ? (
                <>
                  {semanticPending && semanticRisks.length > 0 && (
                    <section className="card semantic-risk-panel" aria-label="语义评审风险确认">
                      <div className="card-head">
                        <div>
                          <h3>语义评审风险确认</h3>
                          <p>
                            语义评审仍为待确认。请逐条勾选并接受风险，或先重新细化 / 重新评审；未确认的风险会阻止进入开发阶段。
                            接受确认绑定当前设计基线，修改需求或决策后自动失效。
                          </p>
                        </div>
                        <span className={`badge ${remainingRiskIds.length === 0 ? 'ready' : 'local'}`}>
                          {acceptedRiskIds.size} / {semanticRisks.length} 已确认
                        </span>
                      </div>
                      <ul className="semantic-risk-list">
                        {semanticRisks.map((risk, index) => {
                          const riskId = semanticRiskIds[index];
                          const accepted = acceptedRiskIds.has(riskId);
                          return (
                            <li key={riskId} className={accepted ? 'accepted' : ''}>
                              <label>
                                <input
                                  type="checkbox"
                                  checked={accepted || semanticSelection.has(riskId)}
                                  disabled={accepted || semanticBusy}
                                  onChange={(event) => {
                                    setSemanticError('');
                                    setSemanticSelection((current) => {
                                      const next = new Set(current);
                                      if (event.target.checked) next.add(riskId);
                                      else next.delete(riskId);
                                      return next;
                                    });
                                  }}
                                />
                                <div>
                                  <div className="semantic-risk-head">
                                    <strong>{riskId}</strong>
                                    {accepted && <span className="badge ready">已接受</span>}
                                  </div>
                                  <p>{semanticRiskText(risk)}</p>
                                </div>
                              </label>
                            </li>
                          );
                        })}
                      </ul>
                      {remainingRiskIds.length > 0 ? (
                        <>
                          <div className="semantic-risk-toolbar">
                            <button
                              type="button"
                              className="btn sm"
                              disabled={semanticBusy}
                              onClick={() => setSemanticSelection(new Set(remainingRiskIds))}
                            >
                              全选未确认风险（{remainingRiskIds.length}）
                            </button>
                            <button
                              type="button"
                              className="btn sm"
                              disabled={semanticBusy || semanticSelection.size === 0}
                              onClick={() => setSemanticSelection(new Set())}
                            >
                              清空选择
                            </button>
                          </div>
                          <div className="semantic-risk-accept">
                            <label className="field">
                              <span>接受理由（选填）</span>
                              <textarea
                                rows={2}
                                value={semanticReason}
                                disabled={semanticBusy}
                                placeholder="说明为什么接受这些风险、影响范围以及后续如何验证"
                                onChange={(event) => setSemanticReason(event.target.value)}
                              />
                            </label>
                            <button
                              type="button"
                              className="btn primary"
                              disabled={semanticBusy || semanticSelection.size === 0}
                              onClick={() => void handleAcceptSemanticRisks()}
                            >
                              {semanticBusy ? '正在保存…' : `接受所选风险（${semanticSelection.size}）`}
                            </button>
                          </div>
                        </>
                      ) : (
                        <p className="muted">全部语义风险已由用户确认接受；修改需求、范围或设计决策后确认会自动失效。</p>
                      )}
                      {semanticError && <p className="alert error" role="alert">{semanticError}</p>}
                    </section>
                  )}
                  <div className="btn-row design-review-panel">
                    <button type="button" className="btn" onClick={() => void handleDesignReview('refine')} disabled={Boolean(reviewing) || !r1}>
                      {reviewing === 'refine' ? '正在细化与复审…' : '细化设计并复审'}
                    </button>
                    <button type="button" className="btn" onClick={() => void handleDesignReview('review')} disabled={Boolean(reviewing) || !r1}>
                      {reviewing === 'review' ? '正在评审…' : '重新评审'}
                    </button>
                  </div>
                  <SpecificationDocumentView key={specification.design.filename} doc={specification.design} kind="设计规格" />
                </>
              ) : <p className="empty-state">确认需求后可查看设计规格。</p>}
            </div>
          )}
          {interventions.length > 0 && (
            <details className="card intervention-log">
              <summary>阶段一人工干预与决策记录（{interventions.length}）</summary>
              <ul className="intervention-list">
                {[...interventions].reverse().map((item) => (
                  <li key={`${item.sequence}-${item.type}`}>
                    <time>{item.time ? item.time.replace('T', ' ').slice(0, 19) : '时间未记录'}</time>
                    <div>
                      <strong>{item.title || item.type}</strong>
                      {item.detail && <p>{item.detail}</p>}
                      {item.reason && <small>理由：{item.reason}</small>}
                    </div>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
      {!loading && !detail && !error && <div className="empty-state">请选择一个真实讨论项目，或先到「项目主理人」创建项目。</div>}
    </div>
  );
}
