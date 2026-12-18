/**
 * B05 版本链面包屑：把快照里已有的版本字段串成一条可追溯链路。
 * 纯展示，不需要后端新增接口；缺失字段显示 — 而不是编造版本号。
 */

export interface VersionMeta {
  run_id: string;
  spec_version?: string | null;
  contract_version?: string | null;
  plan_version?: string | null;
  input_snapshot?: string | null;
  project_id?: string | null;
}

interface Props {
  meta: VersionMeta | null;
  sourceLabel: string;
}

export function VersionChain({ meta, sourceLabel }: Props) {
  if (!meta) {
    return <div className="version-chain muted">还没有运行记录，暂时看不到版本链</div>;
  }

  const nodes = [
    { label: '项目', value: meta.project_id },
    { label: '需求规格', value: meta.spec_version },
    { label: '设计规格', value: meta.contract_version },
    { label: '开发计划', value: meta.plan_version },
    { label: '本次运行', value: meta.run_id },
  ];

  return (
    <div className="version-chain" aria-label="版本追溯链">
      <span className="version-source">{sourceLabel}</span>
      {nodes.map((node, index) => (
        <span className="version-segment" key={node.label}>
          {index > 0 ? <i aria-hidden="true">→</i> : null}
          <span className="version-node">
            <small>{node.label}</small>
            <b className={node.value ? 'mono' : 'muted'}>{node.value || '—'}</b>
          </span>
        </span>
      ))}
    </div>
  );
}
