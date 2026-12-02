# 阶段二成员 C 分支评审记录

> 评审人：成员 C　·　基线：`integration` (`c6fdd18`)　·　日期：2026-11-29
> 对象：`feature/b03-platform-store`（本地可见）；`feature/b04-agent-integration` 本地未拉取到，
> 仅能基于 `integration` 上的 B04 代码评审，需有网络的同学补充分支 diff 评论。

## 评论 1（阻塞）恢复时把其他运行的事件也回放进来了

- 位置：`b03/b03_implementation/platform_store.py:607-618`
- 问题：`recover_run(project_id, run_id)` 取到本运行的 checkpoint 后调用
  `self.replay_project(project_id, after_seq=processed_seq)`，只按 `project_id` + `seq` 过滤，
  没有传 `run_id`。`seq` 是项目级自增（`004_platform_core.sql:111`），同一项目里其他 run
  的事件只要序号更大就会被当作“未处理事件”返回，恢复后可能重复派发别人的任务。
- 建议：`replay_project` 增加 `run_id` 参数，SQL 改为
  `WHERE project_id=? AND run_id=? AND seq>? ORDER BY seq`；`recover_run` 传入当前 `run_id`，
  并补一条“两个 run 交错写事件后只恢复本 run”的测试。

## 评论 2（重要）版本表与计划级 CAS 是两套真值

- 位置：`b03/b03_implementation/migrations/004_platform_core.sql:14-21`
- 问题：新建 `project_versions` 用 `UNIQUE(project_id, version_kind, version_label)` 做版本控制，
  但阶段二 `docs/TASK_ORCHESTRATION.md` 与 `docs/contracts/task-plan.schema.json` 已约定
  `revision` / `input_hash` / `base_plan_id`，PATCH 用 `expected_revision` 做 CAS（409）。
  两套版本机制并存时，B02 的计划编辑结果无法被 B03 平台层识别，容易出现“平台显示 v3、编排器仍按 v1 派发”。
- 建议：把计划版本统一到 `task_plans` + C-2 的字段；`project_versions` 仅保留规格版本
  （`version_kind='spec'`），不要另存 plan 版本，或在表中补 `revision/input_hash/base_plan_id`
  并在写入时与 B02 走同一个 `RevisionConflict`。

## 评论 3（重要）用墙钟时间选“最新检查点”不稳定

- 位置：`b03/b03_implementation/platform_store.py:35-36, 587-593`；
  `004_platform_core.sql:129`
- 问题：`latest_checkpoint` 用 `ORDER BY created_at DESC, checkpoint_id DESC`，而 `created_at`
  来自 `datetime.now(timezone.utc).isoformat()`。同一毫秒内写入、时钟回拨或导入旧检查点时，
  可能选中较旧的 `processed_event_seq`，导致重复回放或漏事件。
- 建议：以事件序号为准：`ORDER BY processed_event_seq DESC`；
  `checkpoint_id` 只作并列时的确定性 tie-break。时间戳继续保留用于展示，不参与排序。

## 评论 4（一般）状态词表与九态契约不一致

- 位置：`b03/b03_implementation/migrations/004_platform_core.sql:25-29`
- 问题：`task_runs.status` 注释写 `RUNNING | PAUSED | COMPLETED | CANCELLED`，而
  `docs/TASK_ORCHESTRATION.md` §1 的唯一状态词表是九态
  `PENDING/READY/RUNNING/WAITING_DEPENDENCY/REVIEWING/FAILED/RETRYING/BLOCKED/SUCCEEDED`。
  虽然 run 状态与 task 状态不是同一列，但复用 `COMPLETED/CANCELLED` 会让前端与网关的映射产生歧义。
- 建议：run 状态单独定义并写进 Schema，例如 `RUNNING/BLOCKED/FAILED/SUCCEEDED`，
  与任务九态明确区分；或在注释里写清“本列不是任务状态”，并加入 `CHECK` 约束。

## 结论

`feature/b03-platform-store` 的项目隔离与参数化 SQL 做得比较扎实（`platform_store.py:35-43, 492-516`
使用 `?` 占位符），但恢复路径必须先修评论 1 才能与 B02 的事件流一起上线。评论 2、3 建议在合入
`integration` 前解决；评论 4 可作为文档级跟进。
