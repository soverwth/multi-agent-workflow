/**
 * 工作台侧边栏导航：按三个阶段分组。
 *
 * 只是界面叙事层，不改变后端流程；各页面内容由 App 决定。
 */

import { STAGE_GROUPS, type StageKey } from '../constants/stages';

const ARCHIVE_HINTS: Record<StageKey, string> = {
  overview: '项目想法 / 运行编号',
  discussion: '原始项目想法',
  roundtable: '讨论流程 / 异议',
  requirements: '需求定稿',
  spec: '接口契约 / 任务计划',
  orchestrate: '任务目标 / 角色 / 状态',
  agents: '质量门 / 重试 / 测试报告',
  delivery: '功能演示 / 集成测试',
  observation: '事件节选 / 模型调用',
  history: '需求 / 任务 / 运行记录',
};

interface Props {
  value: StageKey;
  onChange: (stage: StageKey) => void;
  viewingArchive?: boolean;
  /** 已完成的页面（由 App 根据运行状态推断），用于显示绿色完成态。 */
  doneKeys?: Set<StageKey>;
}

export function StageNav({ value, onChange, viewingArchive = false, doneKeys }: Props) {
  return (
    <nav className="sidebar" aria-label="工作台页面导航">
      {STAGE_GROUPS.map((group) => (
        <div className="sidebar-section" data-phase={group.phase} key={group.phase}>
          <div className="sidebar-section-title">
            <i aria-hidden="true" />
            {group.title}
          </div>
          {group.items.map((stage) => {
            const active = stage.key === value;
            const done = !active && Boolean(doneKeys?.has(stage.key));
            return (
              <button
                type="button"
                key={stage.key}
                className={`stage-item${active ? ' active' : ''}${done ? ' done' : ''}`}
                aria-current={active ? 'page' : undefined}
                onClick={() => onChange(stage.key)}
              >
                <span className="stage-no">{stage.no}</span>
                <span className="stage-text">
                  <b>{stage.label}</b>
                  <small>{viewingArchive ? ARCHIVE_HINTS[stage.key] : stage.hint}</small>
                </span>
              </button>
            );
          })}
        </div>
      ))}
      <div className="sidebar-foot">
        单端口单网页 · 全程无审批门
        <br />
        用户随时插话，流程不因等待而暂停
      </div>
    </nav>
  );
}
