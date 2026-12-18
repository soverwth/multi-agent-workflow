import { createElement, useEffect, useMemo, useState, type ReactNode } from 'react';
import type { ArchivedDocument, ArchivedRun } from '../api/workbenchApi';
import { STAGE_TITLES, type StageKey } from '../constants/stages';

type ArchiveStage = Exclude<StageKey, 'history'>;

const REPORT_SECTIONS: Record<ArchiveStage, string[]> = {
  overview: [],
  discussion: [],
  roundtable: ['disc', 'objections'],
  requirements: ['r1'],
  spec: [],
  orchestrate: ['orch'],
  agents: ['gate'],
  delivery: [],
  observation: ['llm', 'gate'],
};
const REPORT_ELEMENTS = new Set([
  'h3', 'h4', 'p', 'div', 'span', 'strong', 'em', 'b', 'i', 'small', 'code', 'br',
  'ul', 'ol', 'li', 'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td',
]);

interface ArchiveRead {
  url: string;
  text?: string;
  error?: string;
}

function useArchiveText(url: string) {
  const [read, setRead] = useState<ArchiveRead>();
  useEffect(() => {
    if (!url) return undefined;
    const controller = new AbortController();
    void fetch(url, { signal: controller.signal, referrerPolicy: 'no-referrer' })
      .then((response) => {
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.text();
      })
      .then((text) => {
        if (!controller.signal.aborted) setRead({ url, text });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) setRead({ url, error: error instanceof Error ? error.message : String(error) });
      });
    return () => controller.abort();
  }, [url]);
  return read?.url === url ? read : undefined;
}

function readHtml(text: string | undefined) {
  if (text === undefined) return null;
  // Keep the archive markup in an inert fragment. Only the data read from it enters the workbench.
  const template = document.createElement('template');
  template.innerHTML = text;
  return template.content;
}

function renderReportNode(node: Node, key: number): ReactNode {
  if (node.nodeType === Node.TEXT_NODE) return node.textContent?.trim() ? node.textContent : null;
  if (node.nodeType !== Node.ELEMENT_NODE) return null;
  const element = node as Element;
  const tag = element.localName === 'h2' ? 'h3' : element.localName;
  if (!REPORT_ELEMENTS.has(tag)) return null;
  const props = { key, className: Array.from(element.classList, (name) => 'report-' + name).join(' ') };
  const rendered = createElement(tag, props, tag === 'br' ? undefined : Array.from(element.childNodes, renderReportNode));
  return tag === 'table' ? <div className="table-wrap" key={key}>{rendered}</div> : rendered;
}

function ArchiveReadStatus({ read }: { read: ArchiveRead | undefined }) {
  if (!read) return <p className="empty-state" role="status">正在读取成果归档…</p>;
  if (read.error) return <div className="alert error" role="alert">读取成果归档失败（{read.error}）</div>;
  return null;
}

function ArchiveDocuments({ title, apiBase, documents }: {
  title: string;
  apiBase: string;
  documents: ArchivedDocument[];
}) {
  const [selected, setSelected] = useState('');
  const current = documents.find((file) => file.url === selected) ?? documents[0];
  const read = useArchiveText(current ? apiBase + current.url : '');
  return (
    <section className="requirement-section archive-section">
      <h3>{title}（{documents.length}）</h3>
      {current ? (
        <>
          <select aria-label={title} value={current.url} onChange={(event) => setSelected(event.target.value)}>
            {documents.map((file) => <option key={file.url} value={file.url}>{file.path}</option>)}
          </select>
          <ArchiveReadStatus read={read} />
          {read?.text !== undefined && <pre className="archive-document" aria-label={current.path}>{read.text}</pre>}
        </>
      ) : <p className="empty-state">成果包中暂无此类文档。</p>}
    </section>
  );
}

function readDemos(source: string | undefined, deliveryUrl: string) {
  const index = readHtml(source);
  if (!index) return [];
  const directory = new URL('.', new URL(deliveryUrl, window.location.href));
  return Array.from(index.querySelectorAll('main a[href]')).flatMap((link) => {
    const relative = link.getAttribute('href') ?? '';
    if (!URL.canParse(relative, directory)) return [];
    const url = new URL(relative, directory);
    const title = link.querySelector('h2')?.textContent?.trim();
    if (!title || !url.href.startsWith(directory.href + 'src/') || !url.pathname.endsWith('.html')) return [];
    return [{ url: url.href, title, description: link.querySelector('p')?.textContent?.trim() }];
  });
}

function ArchiveDelivery({ url }: { url: string }) {
  const index = useArchiveText(url);
  const demos = useMemo(() => readDemos(index?.text, url), [index?.text, url]);
  const [selected, setSelected] = useState('');
  const demo = demos.find((item) => item.url === selected);
  const previewUrl = demo?.url ?? (index?.text !== undefined && demos.length === 0 ? url : '');
  return (
    <section className="requirement-section archive-section">
      <h3>功能演示</h3>
      <ArchiveReadStatus read={index} />
      {demos.length > 0 && (
        <div className="grid-auto archive-demo-grid">
          {demos.map((item) => (
            <button type="button" className="archive-demo" key={item.url} aria-pressed={demo?.url === item.url}
              onClick={() => setSelected(item.url)}>
              <strong>{item.title}</strong>
              {item.description && <span>{item.description}</span>}
            </button>
          ))}
        </div>
      )}
      {previewUrl && (
        <iframe
          className="archive-demo-frame"
          title={demo ? '功能演示 · ' + demo.title : '项目成果预览'}
          src={previewUrl}
          sandbox="allow-scripts"
          referrerPolicy="no-referrer"
        />
      )}
    </section>
  );
}

export function ArchivedProjectView({ apiBase, project, stage, onNavigate }: {
  apiBase: string;
  project: ArchivedRun;
  stage: ArchiveStage;
  onNavigate: (stage: StageKey) => void;
}) {
  const base = apiBase.replace(/\/+$/, '');
  const read = useArchiveText(base + project.process_url);
  const report = useMemo(() => readHtml(read?.text), [read?.text]);
  const sections = REPORT_SECTIONS[stage];
  const showsIdea = stage === 'overview' || stage === 'discussion';
  const idea = showsIdea && report
    ? Array.from(report.querySelectorAll('#disc p'), (p) => p.textContent?.trim())
      .find((line) => line?.startsWith('原始想法'))?.replace(/^原始想法[：:]\s*/, '')
    : undefined;
  const documents = project.documents ?? [];

  return (
    <div className="stage-panel archived-project" key={stage}>
      <div className="stage-panel-head">
        <h2>{STAGE_TITLES[stage]}</h2>
        <p>{project.title}</p>
      </div>
      {showsIdea && (
        <section className="requirement-section archive-section">
          <h3>项目想法</h3>
          <ArchiveReadStatus read={read} />
          {report && <p>{idea || '成果包中暂无原始想法。'}</p>}
          <dl className="archive-run-ids">
            {project.source_discussion_run_id && (
              <><dt>需求讨论</dt><dd className="id-text">{project.source_discussion_run_id}</dd></>
            )}
            <dt>任务运行</dt><dd className="id-text">{project.run_id}</dd>
          </dl>
          <button type="button" className="text-link" onClick={() => onNavigate('roundtable')}>查看讨论过程</button>
        </section>
      )}
      {stage === 'roundtable' && (
        <div className="source-note info">归档提供讨论流程和异议摘要。查看逐条对话需要原始讨论记录。</div>
      )}
      {sections.length > 0 && <ArchiveReadStatus read={read} />}
      {report && sections.map((id) => {
        const section = report.getElementById(id);
        return (
          <section key={id} className="requirement-section archive-section archive-report">
            {section ? Array.from(section.childNodes, renderReportNode) : <p className="empty-state">成果包中暂无此阶段的过程报告。</p>}
          </section>
        );
      })}
      {stage === 'spec' && (
        <>
          <ArchiveDocuments title="接口契约" apiBase={base} documents={documents.filter((file) => file.kind === 'contract')} />
          <div className="page-head-actions">
            <button type="button" className="btn" onClick={() => onNavigate('requirements')}>查看需求定稿</button>
            <button type="button" className="btn" onClick={() => onNavigate('orchestrate')}>查看任务计划</button>
          </div>
        </>
      )}
      {stage === 'agents' && (
        <ArchiveDocuments title="测试与验收报告" apiBase={base} documents={documents.filter((file) => file.kind === 'evidence')} />
      )}
      {stage === 'delivery' && (
        <>
          <ArchiveDelivery url={base + project.delivery_url} />
          <ArchiveDocuments title="集成测试报告" apiBase={base}
            documents={documents.filter((file) => file.kind === 'evidence' && file.path.includes('/integration/'))} />
        </>
      )}
    </div>
  );
}
