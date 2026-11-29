# 真实模型（REAL）验收报告

> **状态：待跑（REAL 与 TEST 分开报告，CI 一律 mock）。**
> 本文不填任何模拟运行的数据，也不编造数字。按 E-4 红线：没跑过就写"待跑"。

## 1. 为什么这份报告目前是"待跑"

P0 技术闭环报告（[`P0_CLOSURE_REPORT.md`](P0_CLOSURE_REPORT.md)）里的数字全部来自
**mock 模式**：CI 和一键脚本默认 `execution_mode="mock"`，不产生模型调用、不产生
真实产物。这证明的是"流程闭环正确"，不是"真实模型能产出可用网页"。

REAL 验收必须**手动触发**一次真实模型运行，且需已配置模型 Key（`/api/llm/config`）。
本次工作环境没有配置可用的模型 Key，因此不执行、不填写。

## 2. 手动复现步骤（拿到 Key 后照此执行）

```powershell
# 1) 配置 Key（在页面「模型 API 配置」填 base_url / model / api_key，或 POST /api/llm/config）
# 2) 以 runner 模式启动 B02 单端口
cd b02-workflow-agent
python -m backend.app --port 7100 --execution-mode runner

# 3) 在「规格与计划」页用 C2 规格启动运行（或 POST /api/task-runs/from-spec）
#    规格：b01-spec-planner/docs/fixtures/campus-activity-signup.spec.json

# 4) 运行至完成后采集下列字段填入第 3 节表格
```

## 3. 待采集字段（跑完后逐项填写）

| 字段 | 来源 | 值 |
|---|---|---|
| run_id | `GET /api/task-runs` | 待跑 |
| 模型 ID | `GET /api/llm/config` → model | 待跑 |
| 输入 `baseline.sha256` | `GET /api/runs/{id}/design-spec` → baseline.sha256 | 待跑 |
| 任务数 | `GET /api/task-runs/{id}` | 待跑 |
| usage 总和（in/out token） | `GET /api/task-runs/{id}/model-calls` 累加 | 待跑 |
| 总耗时 | `GET /api/task-runs/{id}` / 观测时间轴 | 待跑 |
| 产物 hash | `work/deliverables/{run_id}/` 下文件 sha256 | 待跑 |
| 预览 URL | `/preview/{run_id}/index.html` | 待跑 |

## 4. 判定标准

只有同时满足以下三条，案例才能从 C2 升到 C3（见 [`CASES.md`](../CASES.md)）：

1. 规格来自真实讨论产出（`baseline.generation_source == "llm"`）；
2. `execution_mode == "runner"` 且产物 `simulated == false`；
3. `work/deliverables/{run_id}/index.html` 可在浏览器打开、核心交互可用。

未跑之前，本报告的结论一律是"待跑"，不引用 mock 数字填充。
