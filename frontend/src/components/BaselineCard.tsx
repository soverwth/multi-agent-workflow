/**
 * 设计规格基线卡（任务文档 2.3：阶段一→二衔接对象）
 *
 * 面向普通读者优先展示"这份规格里有什么、从哪来、怎么交接"；
 * 编号、哈希、父链等机器字段收进「技术信息」折叠区，不伪造缺失值。
 */

import { useMemo } from 'react';
import { factsFromDesignSpec } from '../utils/baseline';

interface Props {
  spec: Record<string, unknown> | null;
  /** 当前任务运行绑定的计划版本 / 规格版本，用于链尾。 */
  planVersion?: string;
  specVersion?: string;
}

export function BaselineCard({ spec, planVersion, specVersion }: Props) {
  const facts = useMemo(() => factsFromDesignSpec(spec), [spec]);
  const contract = (spec?.contract ?? {}) as Record<string, unknown>;
  const reqCount = Array.isArray(spec?.requirements) ? spec!.requirements.length : 0;
  const operations = Array.isArray(contract.operations) ? contract.operations.length : 0;
  const errorCount = contract.errors && typeof contract.errors === 'object' ? Object.keys(contract.errors).length : 0;
  const boundCount = contract.field_bounds && typeof contract.field_bounds === 'object' ? Object.keys(contract.field_bounds).length : 0;
  const modelCount = Array.isArray(contract.data_model) ? contract.data_model.length : 0;
  const nonfunctionalCount = Array.isArray(contract.nonfunctional) ? contract.nonfunctional.length : 0;

  const sourceLabel = !facts
    ? '尚未加载设计规格'
    : facts.generationSource === 'handwritten'
      ? '手工示例'
      : facts.generationSource === 'llm'
        ? '模型讨论生成'
        : facts.generationSource === 'rules'
          ? '规则生成'
          : facts.generationSource;

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h3>设计规格定稿</h3>
          <p>这份规格由四位评审确认后生成，每次修改都会保留版本记录。</p>
        </div>
        <span className={`badge ${!facts ? 'neutral' : facts.generationSource === 'handwritten' ? 'sim' : 'ready'}`}>
          <i />
          {sourceLabel}
        </span>
      </div>

      {!facts ? (
        <p className="empty-state">还没有规格定稿。先完成需求讨论并生成需求定稿，再回到这里查看。</p>
      ) : (
        <>
          <div className="spec-outline" aria-label="设计规格六块摘要">
            <div className="spec-outline-item"><span className="count">{reqCount}</span><b>需求条目</b><small>编号 · 描述 · 验收条件 · 优先级</small></div>
            <div className="spec-outline-item"><span className="count">{operations}</span><b>功能操作</b><small>方法 · 路径 · 请求 / 响应字段 · 状态码</small></div>
            <div className="spec-outline-item"><span className="count">{errorCount}</span><b>出错提示</b><small>出错时给用户的提示</small></div>
            <div className="spec-outline-item"><span className="count">{boundCount}</span><b>输入限制</b><small>长度 · 格式 · 取值范围</small></div>
            <div className="spec-outline-item"><span className="count">{modelCount}</span><b>数据结构</b><small>实体 · 关系 · 索引</small></div>
            <div className="spec-outline-item"><span className="count">{nonfunctionalCount}</span><b>其他要求</b><small>性能 · 安全 · 并发</small></div>
          </div>

          <div className="baseline-chain" aria-label="版本链" style={{ marginTop: 14 }}>
            <span className="baseline-node current"><small>需求定稿</small><b>{facts.r1Version ?? '—'}</b></span>
            <i>→</i>
            <span className="baseline-node"><small>规格定稿</small><b>{facts.baselineId ?? '—'}</b></span>
            <i>→</i>
            <span className="baseline-node"><small>规格版本</small><b>{specVersion ?? '—'}</b></span>
            <i>→</i>
            <span className="baseline-node"><small>计划版本</small><b>{planVersion ?? '—'}</b></span>
          </div>

          <details className="baseline-technical">
            <summary>版本与确认记录（技术信息）</summary>
            <dl className="kv">
              <dt>规格编号</dt><dd className="mono">{facts.baselineId ?? '待补齐'}</dd>
              <dt>版本</dt><dd className="mono">{facts.revision === undefined ? '待补齐' : `r${facts.revision}`}</dd>
              <dt>上一版</dt><dd className="mono">{facts.revision === 1 ? '首版（无上一版）' : facts.parentId ?? '待补齐'}</dd>
              <dt>需求定稿编号</dt><dd className="mono">{facts.r1Id ?? '未记录'}{facts.r1Revision !== undefined ? ` · r${facts.r1Revision}` : ''}</dd>
              <dt>需求校验码</dt><dd>{facts.r1Sha256 ? <span className="hash-chip" title={facts.r1Sha256}>{facts.r1Sha256.slice(0, 12)}</span> : '未记录'}</dd>
              <dt>规格校验码</dt><dd>{facts.sha256 ? <span className="hash-chip" title={facts.sha256}>{facts.sha256.slice(0, 12)}</span> : '待补齐'}</dd>
              <dt>确认人</dt><dd>{facts.confirmedBy.length ? facts.confirmedBy.join('、') : '评审确认后写入'}</dd>
            </dl>
          </details>
        </>
      )}
    </section>
  );
}
