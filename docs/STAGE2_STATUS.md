# 第二阶段实施记录（B01—B06，2026-12-01 快照）

> 本文是 2026-12-01 的历史快照，不再随代码更新；当前实现以仓库代码与最新提交为准。
> 第一阶段与第二阶段的边界见 `HOMEWORK_SCOPE.md`；字段与接口契约见 `TASK_ORCHESTRATION.md`。

## 一、闭环状态

```text
设计规格输入 → B01 任务分解 → B02 任务编排 → B03 状态持久化
→ B04 Agent 执行 → B06 证据验收 → B05 DAG 可视化 → 集成发布
```

全链路可由 `workflow_runtime/pipeline.py` 复现。已确认的 B02 R1 可导出设计规格，也可通过 `/api/task-runs/from-discussion` 直接创建第二阶段运行。统一工作台提供模型配置、规格查看、任务推进、运行控制、预览和观测入口。

| 工作块 | 已交付能力 | 主要位置 |
| --- | --- | --- |
| B01 | JSON / Markdown 规格输入、动态计划、依赖与版本校验、追溯表 | `b01-spec-planner/src/b01/` |
| B02 | 九态任务状态机、依赖检查、防重复派发、有限重试、阻断传播、HTTP API | `b02-workflow-agent/backend/` |
| B03 | 任务注册表、事件、快照、断点恢复与回放 | `b03/b03_implementation/` |
| B04 | 统一执行 Gateway、确定性 mock、真实 `ModelFileRunner`、结构化执行结果 | `b04-agent-integration/src/b04/` |
| B05 | 十页面统一工作台、DAG / 甘特 / 时间线 / 事件流、真实接口与来源区分 | `frontend/` |
| B06 | 需求覆盖、依赖、产物、日志 / 产物哈希、测试编号、提交与版本质量门 | `b06-quality-consensus/` |
| 集成 | 跨块装配、契约校验、场景 pipeline、真实案例与验收记录 | `workflow_runtime/` |

## 二、关键设计决定

1. **单一状态写入者**：只有 B02 改任务状态。B04 返回执行结果，B06 返回判定与事件。
2. **哈希格式统一**：B04 与 B06 都校验 64 位 SHA-256，跨侧不会因格式不同而误判。
3. **缺陷单点登记与关闭**：阻断 finding 按 `(code, ref)` 去重；同一缺陷不再复现时记录关闭。
4. **每个状态变化都有事件**：包括等待依赖和重试回队；只读查询不写状态。
5. **模拟与真实严格分离**：mock 显式标记 `simulated=true`；runner 模式缺模型时明确失败，不静默回退。
6. **真实失败不伪装成功**：输出截断、无正文、无新提交、语法无效或质量门失败都保留为失败证据，技术恢复不能绕过业务 / 质量失败。
7. **单端口单前端**：B02 在 7100 托管唯一 `frontend/` 生产构建，真实网页通过 `/preview/<run_id>/` 访问。
8. **案例成熟度分层**：手写 fixture、真实讨论规格、真实执行与浏览器实测分别记录；低层证据不能替代高层证据。

## 三、验证基线（2026-12-01）

```powershell
# 全部工作块 + 跨块闭环
python workflow_runtime/run_all_checks.py

# CI 同款契约检查
python workflow_runtime/verify_contracts.py

# 四个确定性演示场景
python -m workflow_runtime pipeline --scenario success
python -m workflow_runtime pipeline --scenario retry
python -m workflow_runtime pipeline --scenario blocked
python -m workflow_runtime pipeline --scenario evidence

# 前端
cd frontend
npm run build
npm run lint
npm run test
```

最近本地回归：B01 54 passed；B02 183 tests OK；B03 56 passed；B04 684 passed / 1 skipped（需要既有 Linux 镜像和 Docker）；B06 80 passed；跨模块 17 项、契约 11 项通过；前端 24 tests、build 与 lint 通过。

教材案例的语义复审与模拟消费记录见 [真实验收报告](testing/REAL_ACCEPTANCE_REPORT.md)。

## 四、已知限制

1. **本地演示不等于生产验收**：真实 SSO、后端持久化、生产并发、安全和性能不能由单页浏览器冒烟自动证明。
2. **B06 签名证据按真实任务配置**。在服务端设置 `B06_EVIDENCE_SUITE` 指向产物目录外的受控测试 JSON，
   并设置至少 32 字节的十六进制 `B06_EVIDENCE_KEY`。有对应测试的 runner 任务会执行并签名，
   B06 核验尝试、输入、候选摘要、测试日志和产物。未配置时质量门记 `EVIDENCE_UNSIGNED`。
3. **真实模型运行有费用和外部依赖**：REAL 运行需显式启用模型；CI 使用确定性测试，不默认调用真实模型。
4. **开发依赖提示需分别判断**：npm audit 的开发依赖提示不能与生产漏洞混为一谈，也不能因此忽略后续升级。
5. **历史失败证据不可覆盖**：技术恢复、重试和后续成功均新增记录，不能改写旧事件或旧产物哈希。

### 独立签名测试套件

套件文件由服务端指定。每条 `cases` 声明任务使用的 `test_id` 和受控命令的参数数组 `command`，
可选 `timeout_seconds`。预期读取的其他文件可列在 `required_artifacts` 中。任务本次生成的文件
自动纳入签名报告。B06 从交付目录重新计算文件和日志摘要，测试失败、上下文变化或摘要不一致都会阻止通过。

## 五、推送与集成

所有功能 PR 先进入 `integration`，完整 `Integration checks` 成功后再合并；`main` 仅用于后续发布。当前本机通过 `http://127.0.0.1:10090` 代理访问 GitHub，代理属于本机环境配置，不写入仓库。
