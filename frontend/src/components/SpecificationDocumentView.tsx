import type { SpecificationBlock, SpecificationDocument, SpecificationSection } from '../api/workbenchApi';
import { downloadSpecification } from '../utils/export';

function ReviewBlock({ block }: { block: SpecificationBlock }) {
  if (block.kind === 'paragraph') return <p>{block.text}</p>;
  if (block.kind === 'list') {
    const List = block.ordered ? 'ol' : 'ul';
    return (
      <div className="spec-document-block">
        {block.title && <strong>{block.title}</strong>}
        <List>{block.items.map((item, index) => <li key={index}>{item}</li>)}</List>
      </div>
    );
  }
  if (block.rows.length === 0) {
    return <div className="spec-document-block"><strong>{block.title}</strong><p className="muted">暂无记录</p></div>;
  }
  if (block.columns.length === 2 && block.rows.every((row) => row.length === 2)) {
    return (
      <div className="spec-document-block spec-kv-block">
        {block.title && <strong className="spec-kv-title">{block.title}</strong>}
        <dl className="spec-kv">
          {block.rows.map((row, rowIndex) => (
            <div key={rowIndex}>
              <dt>{row[0]}</dt>
              <dd>
                {/^[0-9a-f]{16,}$/i.test(row[1]) ? <code className="spec-hash">{row[1]}</code> : row[1]}
              </dd>
            </div>
          ))}
        </dl>
      </div>
    );
  }
  return (
    <div className="table-wrap spec-document-block">
      <table>
        <caption>{block.title}</caption>
        <thead><tr>{block.columns.map((column) => <th key={column} scope="col">{column}</th>)}</tr></thead>
        <tbody>
          {block.rows.map((row, rowIndex) => (
            <tr key={rowIndex}>{row.map((cell, cellIndex) => <td key={cellIndex}>{cell}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function SpecificationBlocks({ blocks }: { blocks: SpecificationBlock[] }) {
  return <>{blocks.map((block, index) => <ReviewBlock block={block} key={index} />)}</>;
}

function ReviewSection({ section, expanded = false, expandFirstChild = false }: {
  section: SpecificationSection;
  expanded?: boolean;
  expandFirstChild?: boolean;
}) {
  return (
    <details className="spec-document-section" open={expanded || undefined}>
      <summary>{section.title}</summary>
      <div className="spec-document-content">
        <SpecificationBlocks blocks={section.blocks} />
        {section.sections.map((child, index) => <ReviewSection key={child.title} section={child} expanded={expandFirstChild && index === 0} />)}
      </div>
    </details>
  );
}

export function SpecificationDocumentView({ doc, kind }: {
  doc: SpecificationDocument;
  kind: '需求规格' | '设计规格';
}) {
  return (
    <article className="card spec-document" aria-label={kind}>
      <header className="card-head spec-document-head">
        <div>
          <h3>{doc.title}</h3>
          <p>{doc.summary}</p>
        </div>
        <button type="button" className="btn primary" onClick={() => downloadSpecification(doc.filename, doc.markdown)}>
          下载{kind} Markdown
        </button>
      </header>
      {doc.sections.map((section, index) => (
        <ReviewSection
          key={section.title}
          section={section}
          expanded={index === 0 || section.title === '功能需求'}
          expandFirstChild={section.title === '功能需求'}
        />
      ))}
    </article>
  );
}
