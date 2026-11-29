# 观测数据契约（阶段三 · E-1 冻结版 v1）

本文定义"执行过程中发生过什么"的统一记录方式。讨论阶段与任务阶段的数据进入**同一套 schema**，
靠 `subject_type` 区分来源；**模型调用是一等主体**，不藏在日志字符串里。
机器可读定义见 [`contracts/observation.schema.json`](contracts/observation.schema.json)。

> 冻结约定：字段名一旦冻结，改名即破坏性变更，必须走小会（拉 B/C/D）并同步 Schema、本文与
> `workflow_runtime/check_schemas.py`。E-2 落库、B-4 埋点、E-3 前端都按本文实现。

## 1. 五要素

每条观测由五个要素构成，缺一不可：

| 要素 | 字段 | 含义 |
|---|---|---|
| 主体 | `subject_type` + `subject_id` | 谁发这件事：run / stage / task / agent / model_call |
| 类型 | `obs_type` | 这件事是哪类：`state_change` / `input` / `output` / `error` / `metric` |
| 时间 | `occurred_at` | 带时区的 ISO 8601；无时区必须拒绝 |
| 上下文 | `context` | 可追溯锚点：`plan_version` / `input_snapshot` / `attempt_id` / `baseline_sha256` |
| 载荷 | `payload` | 事件自身的内容；只放引用不放重复事实 |

**主体枚举**（`subject_type`）：`run | stage | task | agent | model_call`
**类型枚举**（`obs_type`）：`state_change | input | output | error | metric`
**模型调用状态**（`status`）：`success | budget_exhausted | needs_input | failed`

## 2. observation 记录

一条普通观测（完整字段见 Schema）：

```json
{
  "obs_id": "OBS-7f3c...",
  "run_id": "TASK-RUN-A1B2C3D4",
  "subject_type": "task",
  "subject_id": "T03",
  "obs_type": "state_change",
  "occurred_at": "2026-11-29T10:12:33.120Z",
  "stage": "execute",
  "seq": 12,
  "context": {
    "plan_version": "v2",
    "input_snapshot": "9f2a...",
    "attempt_id": 0,
    "baseline_sha256": "c3d1..."
  },
  "payload": { "event_seq": 12, "from": "RUNNING", "to": "SUCCEEDED" }
}
```

**红线：同一事实只记一次。** 任务事件本体仍在 `task_run_events`，观测表的
`payload.event_seq` 只引用其 `sequence`，不复制事件全文；否则回放会与快照漂移。

## 3. model_call 记录（一等主体）

每次 `llm.complete_json` 调用落一条（由 B-4 在 `llm.py` 埋点，E-2 提供 `record_model_call`）：

```json
{
  "call_id": "CALL-1b8e...",
  "run_id": "TASK-RUN-A1B2C3D4",
  "attempt_id": 0,
  "node_id": "T03",
  "role": "技术架构师",
  "provider": "deepseek",
  "model": "deepseek-chat",
  "input_hash": "a11c...(64 hex)",
  "output_hash": "b22d...(64 hex)",
  "usage": { "input_tokens": 1234, "output_tokens": 567 },
  "latency_ms": 812,
  "status": "success",
  "error_code": null,
  "occurred_at": "2026-11-29T10:12:32.900Z"
}
```

- `input_hash` / `output_hash` 必须用 [`workflow_runtime/canonical.py`](../workflow_runtime/canonical.py)
  的 `canonical_hash` 计算（键排序、无空白、UTF-8），pattern `^[0-9a-f]{64}$`；两侧共用同一函数。
- 异常也要落记录：`status = failed | budget_exhausted`，`error_code` 写明原因，**原样抛异常**，
  绝不吞异常、绝不改变返回值。
- mock 运行不产生模型调用记录；前端显示"尚无记录"，不伪造行。

## 4. 三级回溯

| 级别 | 问题 | 手段 |
|---|---|---|
| 技术级 | 这次运行和上次是否一致？ | `POST /api/task-runs/{id}/replay` 事件回放比对 |
| 因果级 | 这个产物由哪次调用产生？读了什么输入？ | `output_hash` → model_call → `input_hash` → `input_snapshot` |
| 业务级 | 时间花在哪？失败集中在哪？ | 观测时间轴 + 任务耗时/重试排名 |

## 5. 查询接口

在 `docs/TASK_ORCHESTRATION.md` §9 登记；三条 GET 全部由 B02 单端口（7100）提供：

```text
GET /api/task-runs/{id}/observations?subject=task&after=<seq>&limit=200
GET /api/task-runs/{id}/model-calls?after=<seq>&limit=200&output_hash=<hash>
GET /api/runs/{id}/observations            （讨论侧，按 subject 过滤）
```

`after` 为增量游标（对应 observation 的 `seq`）；`subject` 按 `subject_type` 过滤；
`output_hash` 为因果级回溯的可选过滤。

## 6. 落库位置

新文件 `b03/b03_implementation/observation.py`，建两表 `observations`、`model_calls`，
复用 `task_state.py` 的 `_connect / _tx` 事务风格，**不改 `task_state.py` 本体**。
讨论侧桥接复用 `DiscussionController.__init__` 已有的 `on_event` 钩子，在 `app.py` 装配时接到
`observation.record`，不改 `controller.py`。
