# 第二阶段任务编排闭环契约（B01-B06）

本文是第二阶段（设计规格 → 任务分解 → 编排 → 持久化 → 执行 → 验收 → 可视化 → 发布）
的唯一接口契约。各工作块实现时必须严格匹配本文字段名与取值，不得自行改名或增删必填字段。

总体流程分为两个阶段：

```text
第一阶段：用户想法 → 多智能体讨论 → 建设方案 → R1 需求确认
第二阶段：设计规格 → B01 PM Agent 任务分解 → B02 编排 → B03 持久化
          → B04 执行 → B06 验收 → B05 可视化与控制
```

第一阶段的 R1 是第二阶段的需求来源之一；R1 必须确认后才能通过阶段桥接生成设计规格。
第二阶段也支持直接输入独立的 JSON/Markdown design spec。

第二阶段闭环：

```text
设计规格输入 → B01 任务分解 → B02 任务编排 → B03 状态持久化
→ B04 Agent 执行 → B06 证据验收 → B05 DAG 可视化 → 集成发布
```

## 0. 通用约定

- 全部 JSON 使用 UTF-8、`ensure_ascii=False`。
- 时间统一为带时区的 ISO 8601 字符串（UTC，毫秒或秒均可）。字段名统一 `*_at`。
- 标识：`plan_id`、`run_id`、`task_id`、`attempt_id` 均为非空字符串。
- 除 B02 外，任何工作块**不得**直接改变任务状态；B04/B06 只返回结果与事件。
- 路径使用 POSIX 相对路径（`/` 分隔），禁止 `..`、绝对路径、盘符。

## 1. 任务状态（唯一枚举）

```text
PENDING READY RUNNING WAITING_DEPENDENCY REVIEWING FAILED RETRYING BLOCKED SUCCEEDED
```

| 状态 | 含义 |
| --- | --- |
| `PENDING` | 已登记，尚未评估依赖 |
| `READY` | 依赖全部 `SUCCEEDED`，等待派发 |
| `RUNNING` | 已派发，B04 执行中 |
| `WAITING_DEPENDENCY` | 依赖尚未完成（含依赖处于 RUNNING/REVIEWING/READY） |
| `REVIEWING` | B04 已提交候选结果，等待 B06 验收 |
| `FAILED` | 执行失败且重试预算耗尽 |
| `RETRYING` | 失败但仍在重试预算内，等待重新派发 |
| `BLOCKED` | 上游失败/被阻断或存在阻断缺陷，暂停放行 |
| `SUCCEEDED` | B06 验收通过 |

合法迁移（除此之外一律拒绝，并返回冲突错误）：

```text
PENDING        -> READY | WAITING_DEPENDENCY | BLOCKED
WAITING_DEPENDENCY -> READY | BLOCKED
READY          -> RUNNING | BLOCKED
RUNNING        -> REVIEWING | FAILED | RETRYING | BLOCKED
REVIEWING      -> SUCCEEDED | FAILED | RETRYING | BLOCKED
RETRYING       -> READY | FAILED | BLOCKED
FAILED         -> BLOCKED | READY
BLOCKED        -> READY | WAITING_DEPENDENCY（后者仅用于技术恢复后的依赖下游）
SUCCEEDED      -> （终态，不再迁移）
```

## 2. B01 输出：plan 文档

`plan.json` 顶层字段：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `project_id` | string | 是 | 项目标识 |
| `spec_version` | string | 是 | 规格版本 |
| `contract_version` | string | 是 | 契约版本 |
| `plan_version` | string | 是 | 计划版本，格式 `PLAN-<project>-v<n>.<n>` |
| `generated_by` | string | 是 | 生成者 |
| `generated_at` | string | 是 | 生成时间 |
| `required_requirements` | string[] | 是 | 必须全部被覆盖的需求编号 |
| `tasks` | task[] | 是 | 任务列表，非空 |
| `topological_order` | string[] | 是 | 拓扑序，必须与重算结果一致 |
| `input_snapshot` | object | 是 | 见下 |

`input_snapshot`：

```json
{
  "spec_source": "inline|file",
  "spec_format": "json|markdown",
  "spec_sha256": "<hex>",
  "contract_sha256": "<hex>",
  "spec_version": "...",
  "contract_version": "...",
  "requirement_count": 5,
  "design_entry_count": 14
}
```

task 字段（全部必填，`depends_on` 可为空数组）：

```text
role_id block_id task_id project_id req_refs design_refs
spec_version contract_version goal inputs outputs depends_on
capability write_scope acceptance required_test_ids
priority timeout retry_budget escalation_target
```

约束：

- `task_id` 在计划内唯一；`depends_on` 只能引用已存在任务；不允许自依赖与环。
- `outputs` 不允许同一产物有两个所有者。
- 每个 `required_requirements` 至少被一个任务覆盖（`req_refs`）。
- `timeout` 为正整数秒；`retry_budget` 为非负整数。
- `priority` ∈ {`P0`,`P1`,`P2`}；`capability` 非空字符串。

### 2.1 通用规格输入（B01-D12）

规格输入同时支持 JSON 与 Markdown，归一化为：

```json
{
  "spec_version": "...",
  "contract_version": "...",
  "project_id": "...",
  "title": "...",
  "requirements": [
    {"req_id": "R-001", "title": "...", "description": "...", "priority": "must|should|may",
     "acceptance": ["..."], "constraints": ["..."]}
  ],
  "design_entries": [
    {"design_id": "DS-...", "module": "...", "req_refs": ["R-001"], "contract_refs": ["..."],
     "test_refs": ["..."], "rule": "..."}
  ],
  "contract": {
    "contract_version": "C1-...",
    "operations": [
      {"op_id": "OP-001", "name": "createLostItem", "method": "POST", "path": "/api/lost-items",
       "authenticated": true, "req_refs": ["R-001"],
       "request_fields": [{"name": "title", "type": "string", "required": true, "bounds": "length:1..80"}],
       "response_fields": [{"name": "id", "type": "string"}], "status": 201}
    ],
    "errors": {"ITEM_NOT_FOUND": 404, "TITLE_TOO_LONG": 400},
    "field_bounds": {"title": {"type": "string", "min_length": 1, "max_length": 80, "required": true}},
    "response_envelope": {"data": "object|null", "error": {"code": "string", "message": "string"}, "meta": "object"},
    "data_model": [{"entity": "LostItem", "fields": [{"name": "id", "type": "string", "pk": true}],
                    "relations": ["Claim.lost_item_id -> LostItem.id"], "indexes": ["id"]}],
    "nonfunctional": ["响应时间 p95 < 500ms", "所有写接口需鉴权"]
  },
  "design_review": {
    "structural_status": "PASSED|FAILED",
    "semantic_status": "PENDING_AGENT_REVIEW",
    "checks": [{"check_id": "REQUIREMENT_OPERATION_COVERAGE", "status": "PASS", "detail": "..."}],
    "failed_checks": [],
    "assumptions": [{"field": "payload", "source": "default", "detail": "..."}],
    "summary": "结构审查不代表业务合理性已经通过"
  },
  "baseline": {
    "baseline_id": "BL-RUN-...", "revision": 1, "parent_baseline_id": null,
    "r1_version": "R1", "r1_id": "R1-<hash12>", "r1_revision": 1,
    "parent_r1_id": null, "r1_sha256": "<64hex>", "sha256": "<64hex>",
    "confirmed_by": ["产品经理", "用户研究员", "技术架构师", "质疑者"],
    "generation_source": "llm|rules|handwritten"
  }
}
```

`contract` 六块为 `operations / errors / field_bounds / response_envelope / data_model / nonfunctional`。
由 B02 `phase_bridge` 生成，字段缺省值见 `b01.spec.v1`。桥接只按固定关键词与验收文本做确定性
结构化转换；无法抽取的边界使用 `source: "default"` 的保守值，不调用模型补写精确约束。
真实 `refine-design` 会按每批至多两条需求调用方案整合者，并把请求边界规范为
`op_id.request.<field>`，在请求字段写入对应 `bound_ref` 与 `operation_ref`。因此同名字段可在发布
操作中必填、在查询筛选中可选；不得以全局同名覆盖方式丢掉任一操作的 `required` 语义。计划外泛化字段、
未关联请求字段的边界、重复 `op_id`、冲突错误码与响应信封均拒绝登记新基线。

R1 发布时新增 `r1_id / revision / parent_r1_id / sha256`：哈希覆盖版本、已确认需求、来源与
`decision_refs`，不随角色签名排列变化。设计基线通过 `r1_sha256` 绑定 R1 当前内容；若 R1 内容
事后漂移，重新桥接必须得到不同的 `r1_id / r1_sha256`，不得沿用旧哈希。`BaselineHistory.record_r1`
按讨论运行持久化 R1 的 `r1_revision / parent_r1_id`，同一内容重复读取不新增版本，内容变化时
R1 与设计规格分别形成父链。

`design_review` 是六项机器结构审查，覆盖需求→接口、设计→契约、错误响应、字段边界、数据模型和
非功能约束。`structural_status=PASSED` 只表示结构完整；`semantic_status=PENDING_AGENT_REVIEW`
明确表示业务合理性仍需 agent 评审。外部手写规格可以没有 `design_review / baseline`。

模型未配置时，讨论可以使用明确标记为 `local-offline-fallback` / `local-heuristic` 的离线规则；
模型已配置并启用后，网络错误、超时或结构校验失败必须使当前阶段 `BLOCKED`，不得静默回退并
冒充真实模型结果。独立发散、结构化批判、Proposal 审阅和语义评审均按四个角色分别调用并记录
`run_id / node_id / role`；独立发散的输入不包含其他角色答案。Proposal 起草由方案整合者单次完成。

语义评审只有四角色分别给出带理由的 Agree/Conditional、来源为 `llm`、结构审查已通过且
`reviewed_sha256` 与当前需求、设计条目和契约的重算哈希一致时才可标记 `PASSED`。规格内容变化后，
旧评审自动失效为 `PENDING_AGENT_REVIEW`。前端直接展示真实 diff、评分、澄清历史、用户回应和
写回目标；没有记录的字段保持空态，不用演示数据补齐。

校园失物招领仅作为 fixture（`b01-spec-planner/docs/fixtures/campus-lost-found.*`），
不得写死为核心流程的唯一输入。

### 2.2 动态计划（B01-D13/D14）

- 任务数量与编号由规格动态推导，**不固定** T01—T11。
- `plan_version` 随输入变化递增；`input_snapshot` 记录输入哈希。
- 同时输出 `traceability.json`：`design_id → req_refs → contract_refs → test_refs → task_refs`。

## 3. B02 任务编排 API

前缀与现有讨论控制器一致：同一 HTTP 服务，路径以 `/api/` 开头。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/task-plans/load` | 载入并校验 plan |
| POST | `/api/task-runs/from-spec` | 设计规格 → B01 动态计划 → 创建任务运行 |
| POST | `/api/task-runs/from-discussion` | 已确认 R1 → 设计规格 → 创建任务运行 |
| GET | `/api/task-plans` | 已载入计划列表 |
| GET | `/api/task-plans/{plan_id}` | 计划详情（含 DAG） |
| PATCH | `/api/task-plans/{plan_id}` | 校验完整任务列表并保存为新计划版本 |
| POST | `/api/task-plans/{plan_id}/rederive` | 按新规格重算受影响任务，保留未变化的任务编号 |
| POST | `/api/task-runs` | 由计划创建任务运行 |
| GET | `/api/task-runs` | 运行列表 |
| GET | `/api/task-runs/{run_id}` | 运行快照 |
| POST | `/api/task-runs/{run_id}/program-run` | 从当前保存的计划创建或打开真实的程序生成运行 |
| GET | `/api/task-runs/{run_id}/download` | 下载通过验收的项目 EXE |
| POST | `/api/task-runs/{run_id}/step` | 推进一个调度步 |
| POST | `/api/task-runs/{run_id}/run` | 推进直到收敛、暂停、中止或步数上限 |
| POST | `/api/task-runs/{run_id}/pause` | 暂停新派发 |
| POST | `/api/task-runs/{run_id}/resume` | 恢复派发资格，可继续调用 step 或 run |
| POST | `/api/task-runs/{run_id}/abort` | 终止后续派发，保留已有任务、事件与产物 |
| GET | `/api/task-runs/{run_id}/events` | 事件列表（`after`/`limit`） |
| GET | `/api/task-runs/{run_id}/dag` | DAG 视图（节点+边） |
| GET | `/api/task-runs/{run_id}/roundtable` | 读取执行留言和 Agent 回复 |
| POST | `/api/task-runs/{run_id}/roundtable` | 向尚未派发的执行任务排队留言，返回 202 |
| POST | `/api/task-runs/{run_id}/replay` | 事件回放并与快照比对 |
| POST | `/api/task-runs/{run_id}/recover` | 按 `task_id` 显式恢复已耗尽的模型网络/输出预算故障；普通 JSON 语法、业务/质量失败返回 409 |
| POST | `/api/runs/{run_id}/messages` | 追加用户插话，返回 202 |
| GET | `/api/runs/{run_id}/messages` | 查看消息及 `consumed_at`/`applied_to` |
| POST | `/api/runs/{run_id}/clarify` | 基于想法与回答生成下一轮针对性追问 |
| POST | `/api/runs/{run_id}/roundtable` | 追加圆桌指令，返回 202 |
| POST | `/api/runs/{run_id}/confirm` | agent 四角色共识确认，body 可空 |
| POST | `/api/runs/{run_id}/refine-design` | 方案整合者按每批至多两条需求细化契约，创建带父链的新设计基线并使旧评审失效 |
| POST | `/api/runs/{run_id}/semantic-review` | 执行真实 agent 语义设计评审 |
| GET | `/api/runs/{run_id}/visualization` | 读取观点/异议 diff、评分维度和澄清历史 |

暂停、继续与中止返回 `{"run":{"run_id":"...","status":"..."}}`。控制命令在短暂的派发边界生效，
已派发的任务可以提交执行和验收结果。运行级 `PAUSED`、`ABORTED` 持久化并记录观测，
单任务仍使用九态。暂停和中止期间调用 step/run 不派发新任务。中止后继续返回 HTTP 409，
断点恢复响应中的 `resumable_tasks` 为空，`run_status` 记录当前运行状态。

执行圆桌请求包含 `task_id`、`text` 和可选的 `action`。辩论命令使用
`action=debate` 和 `peer_task_id` 向两个不同角色排队；先执行的角色答复可传给后执行的角色。
留言按派发边界写入 `roundtable_messages`，并记录 `applied_to`。真实 runner 可返回
`roundtable_replies`。编排持续推进，存储的留言保留到重试。

`POST /api/task-plans/load` 请求：

```json
{"plan": { ... }}            // 或 {"plan_path": "b01-spec-planner/docs/plan.json"}
```

`PATCH /api/task-plans/{plan_id}` 接收 `expected_revision` 和完整的 `tasks` 列表。
`POST /api/task-plans/{plan_id}/rederive` 接收 `spec` 对象和可选的 `expected_revision`。
两者成功时返回新 `plan`、`previous_plan_id` 和 `revision`，已有运行继续使用原计划。
版本过期时返回 HTTP 409。 `error.code` 为 `REVISION_CONFLICT`，`error.current_revision` 为当前修订号。`GET /api/task-plans/{plan_id}?latest=true` 读取同一谱系的最新计划，供保留草稿并重新编辑。
计划校验失败时返回 HTTP 422，`error.code` 为 `VALIDATION_FAILED`，校验细节位于 `error.details.findings`。

工作台「任务分解」从计划文档读取需求基线和设计条目，按任务实际引用展示关联及依赖。可在节点详情修改目标、输入、预期输出、验收条件、测试编号和优先级。保存成功后会为新版计划创建并打开一个待执行的运行。

加载已声明 Windows EXE 交付的计划后，在「成果交付 → 项目程序」点击「生成项目程序」。`POST /api/task-runs/{run_id}/program-run` 为同一计划创建或打开独立的 `runner` 运行，工作台使用常规 `/run` 接口启动执行。即使服务默认采用 `mock` 模式，这个显式入口也会使用项目总览中已启用的模型。

#### 第二阶段执行进度与问题处理

`POST /api/task-runs/{run_id}/run` 接受 `max_parallel`。真实执行默认最多同时处理 2 个独立任务，限流接口可在工作台选择串行，或传 `1`。单步始终只派发一个节点。`max_steps` 按派发次数计数，包含自动重试。暂停或中止会阻止后续派发，已经发出的请求可以收尾。

只有依赖已通过验收、写入范围确定互不相交的普通节点可以同时执行。改写已有文件、打包、无法确定范围、待处理的执行圆桌留言以及启用外部验收套件的情形保留串行保护。B02 串行提交结果并应用 B06 结论。B04 只读取本节点上次的候选、依赖链上已验收的产物及明确引用的已验收文件。模型输入和本地检查共用同一份文件快照。

普通节点初始输出预算为 8192 token，较高的模型配置可将初始预算提升至 16384 token。网页交付节点从 16384 token 开始。遇到截断时按上次预算加倍，最多 65536 token。同一运行里，相同角色和能力的后续任务可参考已经成功的较高预算。厂商扩展参数中的更低上限仍有效。程序重试会带上最近一次失败的本地检查，已验收节点继续作为下游输入。

`GET /api/task-runs/{run_id}` 中的 `tasks[].progress` 和 `attempts[].progress` 保存真实执行步骤。每步含 `phase` 和 `started_at`，耗时由下一步的开始时间或本次尝试的结束时间计算。模型步骤另含模型名称、请求超时秒数、输出上限和输入文件数。收到响应头后进入 `receive`，此时仍可能等待模型返回完整内容。工作台不会推测模型内部进度。旧记录缺少步骤时仍可查看尝试与事件。

| 现象 | 处理入口 |
| --- | --- |
| 需求理解有误或技术边界冲突 | 先暂停派发，回到「需求与方案」或「规格与计划」核对并生成新计划 |
| 目标、依赖、验收条件需要改动 | 在「编排与执行」编辑任务并保存为新版本 |
| 模型超时、鉴权失败、限流、输出截断 | 到「项目总览」检查配置和「观测与回溯」查看耗时。`can_recover` 为真时可重新排队并继续运行 |
| 本地检查失败或质量门拒绝 | 在「Agent 执行」和节点详情核对失败断言与验收意见。只有可恢复的程序运行才提供交付重试 |
| 下游等待或阻塞 | 在节点详情跳至未通过的上游，先处理根因 |

`POST /api/task-runs/from-spec` 支持 `spec_path`、`spec_text` 或内嵌 `spec` 对象。
`POST /api/task-runs/from-discussion` 接收 `discussion_run_id`，只允许状态为 `COMPLETED`
且 R1 为 `CONFIRMED` 的运行进入第二阶段。`GET /api/runs/{run_id}/design-spec` 可读取
阶段桥接产生的 design spec。

响应：

```json
{"plan": {"plan_id": "PLAN-...", "plan_version": "...", "project_id": "...",
          "task_count": 11, "topological_order": ["..."], "input_snapshot": { ... },
          "spec_version": "...", "contract_version": "..."}}
```

`POST /api/task-runs` 请求：`{"plan_id": "...", "run_id": "可选"}`；响应 `{"run": <snapshot>}`。

`POST /api/task-runs/{run_id}/step` 每次最多派发一个 `READY` 任务并完成一次
执行→验收→状态推进；响应 `{"run": <snapshot>, "transitions": [<event>]}`。
`POST .../run` 请求 `{"max_steps": 50}`，响应同 `step` 但 `transitions` 为全部新事件。

### 3.1 运行快照

```json
{
  "run_id": "TASK-RUN-XXXXXXXX",
  "plan_id": "...", "plan_version": "...", "input_snapshot": "<spec_sha256>",
  "project_id": "...", "spec_version": "...", "contract_version": "...",
  "status": "READY|RUNNING|SUCCEEDED|BLOCKED|FAILED",
  "created_at": "...", "updated_at": "...",
  "counts": {"PENDING": 0, "READY": 1, "...": 0},
  "completed": 3, "total": 11, "events_count": 12,
  "tasks": [
    {
      "task_id": "...", "goal": "...", "block_id": "...", "role_id": "...",
      "capability": "...", "priority": "P0",
      "depends_on": ["..."], "req_refs": ["..."], "outputs": ["..."],
      "acceptance": ["..."], "required_test_ids": ["..."], "write_scope": ["..."],
      "state": "SUCCEEDED",
      "attempt_id": 2, "retry_count": 1,
      "candidate_commit": "abc1234", "evidence_refs": ["..."],
      "known_issues": [{"code": "...", "message": "...", "severity": "blocking|major|minor"}],
      "blocked_reason": null, "error": null,
      "started_at": "...", "finished_at": "...", "duration_seconds": 0.4,
      "artifacts": [{"path": "...", "kind": "...", "sha256": "..."}],
      "attempts": [{"attempt_id": 1, "retry_count": 0, "state": "FAILED",
                    "started_at": "...", "finished_at": "...", "reason": "..."}]
    }
  ]
}
```

### 3.2 任务事件（B02-D16）

事件类型（唯一枚举）：

```text
TASK_READY TASK_DISPATCHED TASK_STARTED TASK_OUTPUT_SUBMITTED TASK_REVIEW_REQUESTED
TASK_ACCEPTED TASK_REJECTED TASK_RETRY_SCHEDULED TASK_BLOCKED TASK_COMPLETED TASK_FAILED
```

事件结构：

```json
{
  "event_id": "TEV-000001",
  "sequence": 1,
  "type": "TASK_DISPATCHED",
  "run_id": "TASK-RUN-XXXXXXXX",
  "task_id": "T01",
  "attempt_id": 1,
  "plan_version": "PLAN-...-v1.0",
  "input_snapshot": "<spec_sha256>",
  "candidate_commit": null,
  "producer": "B02",
  "occurred_at": "...",
  "payload": {}
}
```

绑定要求：涉及派发/提交/验收/重试/阻断/完成的事件必须同时带
`task_id`、`attempt_id`、`plan_version`、`input_snapshot`；`TASK_OUTPUT_SUBMITTED`
与 `TASK_ACCEPTED` 必须带 `candidate_commit`。

### 3.3 DAG 视图

```json
{
  "run_id": "...", "plan_version": "...",
  "nodes": [{"id": "T01", "label": "...", "block_id": "B01", "state": "SUCCEEDED",
             "priority": "P0", "attempt_id": 1, "retry_count": 0,
             "duration_seconds": 0.4, "blocked_reason": null,
             "acceptance": ["..."], "required_test_ids": ["..."]}],
  "edges": [{"from": "T01", "to": "T02", "revalidation": false}],
  "counts": {"...": 0}, "topological_order": ["..."]
}
```

### 3.4 阶段边界消息与圆桌指令（A-3/A-5）

用户插话与圆桌指令都只写入 `conversation_messages`，返回 202，不推进阶段、不产生等待态。
消息在下一阶段执行开头被消费（`_consume_user_messages`），写入 `consumed_at` 和
`applied_to`，并把内容注入 `extra_context` 供角色适配器使用。

追加用户插话：

```json
POST /api/runs/{run_id}/messages
{"content": "首期优先隐私与可控成本。"}

202 {"message": {"message_id": "MSG-...", "kind": "user", "content": "...", "consumed_at": null}}
```

追加圆桌指令：

```json
POST /api/runs/{run_id}/roundtable
{"action": "call_on", "target_role": "技术架构师", "text": "请说明失败路径边界。", "role": "user"}

202 {"queued": true, "message_id": "MSG-...", "pending_count": 1, "message": {"message_id": "MSG-...", "kind": "roundtable", "action": "call_on", "target_role": "技术架构师"}}
```

`action` 仅允许四种：

| action | 目标 | 阶段边界行为 |
| --- | --- | --- |
| `call_on` | `target_role` | 指定角色以 `Conditional` 立场发言，写入 `stances` |
| `follow_up` | `target_role`、可选 `ref_id` | 追问写入 `open_questions`，标记 `[圆桌追问->角色]` |
| `demand_evidence` | `target_role`、可选 `ref_id` | 对引用观点写入 `category=fact, severity=high` 的开放异议 |
| `debate` | `target_role`、可选 `opponent_role` | 两个角色分别回应。旧请求省略 `opponent_role` 时由目标角色回应 |

`ref_id` 引用当前黑板的 `claim_id`。`opponent_role` 必须与目标角色不同。
消费后，`ROUNDTABLE_*` 事件按 `payload.message_id` 关联请求与 `payload.responses`，每条回复记录角色与来源，调用失败会保留错误。

正文也支持前缀 `[圆桌:action]`，后端会解析前缀并去掉它，避免前端必须显式传 `action`。

消费后查询：

```json
GET /api/runs/{run_id}/messages
{"messages": [{"message_id": "...", "consumed_at": "...", "applied_to": "INTAKE"}]}
```

约束：四种指令都不改变 `stage/status`；`demand_evidence` 产生的高影响异议仍走
`AUTO_DEBATE` 或有限修订路径，不恢复人工审批门。

### 3.5 运行模式（A-4）

`POST /api/runs` 支持可选 `mode`，缺省 `full`：

```json
{"idea": "构建一个可验证的协作流程", "constraints": "...", "mode": "simplified"}
```

| mode | 跳过的阶段 | 结果 |
| --- | --- | --- |
| `full` | 无 | 完整四角色共识并发布 R1 |
| `simplified` | `PROPOSAL_REVIEW`、`HUMAN_CONFIRMATION` | EVALUATE 后进入 COMPLETED；自动生成并发布 R1 和生成源证据 |
| `minimal` | `CRITIQUE`、`EVALUATE`、`PROPOSAL_REVIEW`、`HUMAN_CONFIRMATION` | CLUSTER 后 3 步内进入 COMPLETED；仍发布 R1，可生成设计规格 |

跳阶段只记录 `STAGE_SKIPPED` 事件，不把跳过阶段伪装成已执行：

```json
{
  "type": "STAGE_SKIPPED",
  "payload": {
    "from": "EVALUATE",
    "skipped": ["PROPOSAL_REVIEW", "HUMAN_CONFIRMATION"],
    "to": "COMPLETED",
    "mode": "simplified"
  }
}
```

`run.mode` 会持久化到运行快照。非法 mode 返回 400。按 B 的新要求，简化/极简模式只跳过
中间讨论阶段，不跳终态产物：`_finalize_fast_mode_r1()` 在 COMPLETED 前准备需求草案、
补齐四角色 signoff 并发布 `CONFIRMED` R1，因此 `GET /api/runs/{id}/design-spec` 仍可生成
设计规格。

### 3.6 动态澄清、语义评审与可视化证据

动态澄清：

```json
POST /api/runs/{run_id}/clarify
{"answer": "首期只允许校内实名用户使用。"}

{
  "questions": ["第 2 轮：请确认隐私边界与失败处理要求。"],
  "history": [{"round": 1, "generation_source": "llm"}]
}
```

问题由想法、约束和已回答内容生成；未配置模型时使用离线规则并在
`generation_sources.clarification` 标记为 `local-offline-fallback`。

用户意见消费后，`decisions[]` 同时包含 `response`、`writeback` 和 `applied_to`；
`applied_to` 为 `R1-{hash}` 或 `BL-{run_id}`，不再写阶段名。`conversation_messages`
也同步该 ID，便于前端按产物追踪。

语义评审：

```json
POST /api/runs/{run_id}/semantic-review
{"design_spec": {"design_review": {
  "structural_status": "PASSED",
  "semantic_status": "PASSED",
  "semantic_review": {"review_source": "llm", "reviewed_sha256": "..."}
}}}
```

`semantic_status` 只有在模型启用、四个角色均给出 Agree/Conditional 且理由完整时才允许
从 `PENDING_AGENT_REVIEW` 改为 `PASSED`。结构审查 `structural_status=PASSED` 不能替代语义评审。

可视化证据：

```json
GET /api/runs/{run_id}/visualization
{
  "visual_history": [{
    "change_id": "V001", "action": "claims_added",
    "added_claims": ["C001"], "removed_claims": [],
    "added_objections": [], "removed_objections": [],
    "before": {...}, "after": {...}
  }],
  "scorecard": [{"dimension": "证据充分性", "score": 4, "reason": "..."}],
  "clarification_history": [{"round": 1, "questions": [...]}]
}
```

## 4. B03 状态持久化（D18/D19）

新增/扩展的持久化能力，全部落在黑板库（`BLACKBOARD_DB`）：

- `task_runs`：运行登记（`run_id`、`plan_id`、`plan_version`、`input_snapshot`、`状态`、`时间`）。
- `execution_state`：已存在，需支持 9 态（见 §1）。
- `task_attempts`：历史尝试（`task_id`、`attempt_id`、`retry_count`、`state`、`started_at`、`finished_at`、`reason`）。
- `artifacts` / `test_evidence` / `issues_decisions`：已存在，保持只追加。
- 断点恢复：`write_checkpoint`/`load_checkpoint` 保存 `plan_version`、各任务状态、
  已处理事件序号、产物清单；恢复后不得重复执行已完成任务。
- 进程恢复：`ApplicationService` 启动时及显式调用 `TaskOrchestrator.recover_interrupted(run_id)` 时，
  只回收旧进程遗留的 `RUNNING`/`REVIEWING`，经 `RETRYING -> READY` 恢复；原 attempt 记录为
  `INTERRUPTED`，不增加 `retry_count`，下次派发使用单调递增的新 `attempt_id`。普通 `step`
  不执行此回收，避免误伤正在同步执行的任务；`SUCCEEDED` 任务绝不重跑。
- 模型读取超时、连接失败、HTTP 5xx 或达到 `max_tokens` 上限并耗尽普通重试后，可显式恢复。模型未启用、HTTP 401、403、429 直接停止该节点的自动重试。处理原因后调用
  `POST /api/task-runs/{run_id}/recover`，body 为 `{"task_id":"T21"}`。仅 `FAILED` 且错误
  可识别为上述模型技术故障时允许恢复；普通 JSON 语法错误不在允许范围内。原 FAILED 尝试与 `retry_count` 保留，新增
  `TECHNICAL_RECOVERY` 尝试记录和 `TASK_READY` 事件，下一次使用新的 `attempt_id`。该任务的
  下游若因 `upstream_failed` 被阻断，则回到 `WAITING_DEPENDENCY`，仍须等待正常依赖成功；
  业务失败、质量驳回、条件分支未路径和人工阻断均不得借此恢复。
- 事件回放：按 `occurred_at, event_id` 稳定排序；重复事件幂等；过期 attempt 事件标记 `stale`。

## 5. B04 统一执行 Gateway（D21/D22/D23）

B02 输入（`TaskExecutionRequest`）：

```json
{
  "task_id": "T01", "attempt_id": 1, "plan_version": "PLAN-...-v1.0",
  "input_snapshot": "<spec_sha256>",
  "run_id": "...",
  "role_id": "...", "block_id": "...", "goal": "...",
  "inputs": [{"ref": "...", "kind": "..."}],
  "outputs": ["..."],
  "acceptance": ["..."],
  "required_test_ids": ["..."],
  "write_scope": ["..."],
  "timeout": 600, "retry_budget": 2,
  "candidate_base_commit": null
}
```

B04 输出（`TaskExecutionResult`）：

```json
{
  "task_id": "T01", "attempt_id": 1,
  "status": "SUCCEEDED|FAILED|BLOCKED",
  "artifacts": [{"path": "docs/x.json", "kind": "document", "sha256": "<hex>"}],
  "candidate_commit": "abc1234",
  "evidence_refs": ["..."],
  "known_issues": [{"code": "TOOL_FAILED", "message": "...", "severity": "blocking|major|minor"}],
  "logs": [{"name": "run.log", "sha256": "<hex>"}],
  "test_results": [{"test_id": "TC-01", "status": "PASS|FAIL", "log_sha256": "<hex>", "detail": "..."}],
  "started_at": "...", "finished_at": "...", "duration_seconds": 0.4
}
```

硬性约束：

- B04 **不得**修改 B02 状态，不写黑板库状态表，只返回上述结构。
- `status=SUCCEEDED` 只代表“执行完成并自检通过”，不代表验收通过。
- 每次调用必须返回与请求相同的 `task_id`/`attempt_id`；不一致时 B02 拒绝该结果。
- 网关需支持 `mock`（确定性模拟，可注入失败/超时）与真实 runner 适配两种模式。
- runner 由 `b04.gateway_runner.ModelFileRunner` 调用真实模型；模型只返回 `files` 与声明式 `checks`，本地代码负责路径授权、语法检查、规定测试覆盖、SHA-256、原子写入与失败回滚。任何失败都返回空 artifacts，禁止回退 mock。
- 同一 `required_test_id` 可拆成多条正向/负向声明，本地逐条执行并按 AND 聚合；任一失败即失败。计划外 `test_id`、缺失规定编号、空检查仍明确拒绝，不得以去重或忽略额外检查的方式放行。
- 启动参数 `--execution-mode runner` 必须注入可用模型；若 B04 或 runner 模块缺失，服务明确报错，不得使用编排器的 simulated 占位实现。
- 真实产物落在 `work/deliverables/<run_id>/`，通过同一 7100 服务的 `/preview/<run_id>/` 安全预览；运行快照与 `TASK_OUTPUT_SUBMITTED` 分别记录 `deliverable_url`、`execution_mode` 和 `simulated`。
- 声明 `application.exe` 的交付任务由 Windows 构建机将生成的离线单页应用封装为 Windows x64 EXE，并核对内嵌内容。目标系统需要 .NET Framework 和 Microsoft Edge WebView2 Runtime。
- 真实运行通过 B06 质量门并生成 EXE 后，快照提供 `delivery_package`。其 `verification` 区分本地声明式检查与已通过的独立签名测试。下载服务在发送附件前核对已验收产物的 SHA-256。
- `TC-WEB-PREVIEW-01` 的本地静态检查通过不等于核心交互通过；只有浏览器实际操作验证后，案例才能登记为 C3。

## 6. B06 质量门（D27/D28/D29/D30）

输入：

```json
{
  "plan": { ...plan 文档... },
  "task": { ...plan.tasks 中的一项... },
  "run": {"run_id": "...", "plan_version": "...", "input_snapshot": "..."},
  "result": { ...B04 TaskExecutionResult... },
  "history": [{"task_id": "...", "attempt_id": 1, "status": "FAILED"}]
}
```

输出：

```json
{
  "decision": "ACCEPT|REJECT|REVALIDATION_REQUIRED",
  "findings": [{"code": "MISSING_FIELD", "severity": "blocking|major|minor",
                "message": "...", "ref": "..."}],
  "defects": [{"defect_id": "D-0001", "task_id": "T01", "severity": "blocking",
               "status": "open|closed", "message": "..."}],
  "events": [
    {"type": "TASK_ACCEPTED", "task_id": "T01", "attempt_id": 1,
     "candidate_commit": "abc1234", "payload": {"evidence_refs": ["..."]}}
  ]
}
```

`events[].type` 只能取：

```text
TASK_ACCEPTED TASK_REJECTED TASK_REVALIDATION_REQUIRED DEFECT_CREATED DEFECT_CLOSED
```

判定规则（`decision`）：

- 任一 `blocking` finding → `REJECT`。
- 有未关闭的阻断缺陷 → `REJECT`。
- 证据过期/版本不一致（`input_snapshot`、`plan_version`、`spec_version`、
  `contract_version` 与计划不符）→ `REVALIDATION_REQUIRED`。
- 仅 `major`/`minor` finding → `ACCEPT`，但必须在 `findings` 中保留。

必查项（D27/D28/D29/D30）：

1. 任务字段完整性（§2 全字段）。
2. 需求覆盖：`required_requirements` 全部被覆盖。
3. 依赖环：计划无环。
4. 重复产物：`outputs` 无两个所有者。
5. 版本一致性：`spec_version`/`contract_version`/`plan_version` 全链一致。
6. 日志哈希：`logs[].sha256` 与给定文件内容一致（或与声明的哈希一致）。
7. 产物哈希：`artifacts[].sha256` 校验。
8. 测试编号：`required_test_ids` 全部在 `test_results` 中出现且 `PASS`。
9. 提交引用：`candidate_commit` 非空且为合法十六进制短/长哈希。

**B06 不得直接写 B02 状态**，只返回事件，由 B02 消费后推进状态。

## 7. B05 可视化（D24/D25/D26）

- 展示任务 DAG：节点（任务号、目标、负责 Block、状态、重试、耗时）、边（依赖、重验证边）。
- 阻塞任务必须显式标注 `blocked_reason`。
- 点击任务展示：输入、输出、依赖、验收条件、测试编号、日志、提交、缺陷。
- 数据源切换保持不变：`模拟推演` 与 `真实接口` 必须明确区分；
  真实接口指向 B02 `GET /api/task-runs/{run_id}/dag` 与 `GET /api/task-runs/{run_id}`。
- 无后端时回退到本地快照样例，界面不得崩溃、不得把模拟数据显示为真实。

## 8. 演示脚本（最终验收）

`workflow_runtime/pipeline.py` 提供一键演示：

```text
规格输入 → B01 生成计划 → B02 载入并建运行 → 逐步派发 → B04 模拟执行
→ B06 验收 → B03 持久化 → DAG 快照 → 事件回放一致性检查
```

并覆盖：失败→有限重试→阻断缺陷→后续任务 BLOCKED 的场景。

## 9. 观测接口（E-1 冻结）

全过程观测的统一定义见 [`OBSERVATION.md`](OBSERVATION.md) 与机器可读
[`contracts/observation.schema.json`](contracts/observation.schema.json)。
讨论侧与任务侧事件进同一 schema，靠 `subject_type` 区分；模型调用是一等主体。
三条只读接口由 B02 单端口提供（E-2 实装）：

```text
GET /api/task-runs/{id}/observations?subject=<subject_type>&after=<seq>&limit=200
GET /api/task-runs/{id}/model-calls?after=<seq>&limit=200&output_hash=<sha256>
GET /api/runs/{id}/observations?subject=<subject_type>&after=<seq>&limit=200
```

- `after` 是 observation 的 `seq` 增量游标；`subject` 按 `subject_type` 过滤。
- `output_hash` 过滤用于因果级回溯（产物 → 调用 → 输入版本）。
- mock 运行不产生 `model_calls` 记录，接口返回空数组，不伪造数据。
- 字段名 `plan_version / input_snapshot / attempt_id` 与 §2/§3 完全一致；
  `baseline_sha256` 与 B-2 基线对象同源。

E-1 已完成冻结：改动本节任一字段名须拉 B/C/D 开小会，并同步 Schema、文档与
`workflow_runtime/check_schemas.py`。
