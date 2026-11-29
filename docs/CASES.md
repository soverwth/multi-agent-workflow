# 案例成熟度台账（E-7 维护）

>  maturity 口径见主文档 1.5：C0 = 手写规格；C1 = 手写但闭环跑通；
> C2 = 有讨论来源的规格但未真实执行；C3 = 讨论产出 + 真实执行产物 + 可运行网页三者都有。
> 本文件由 D-5 创建案例条目，E-7 每两周重跑后更新成熟度列与哈希。
> 未跑过的案例一律标注"待跑"，不填编造数字。

## 成熟度定义

| 级别 | 判定标准 |
|---|---|
| C0 | 手写规格 fixture，仅用于回归/演示输入 |
| C1 | 手写规格，但能在 pipeline 闭环里跑通（B01→B06） |
| C2 | 规格由真实讨论产出（`baseline.generation_source == "llm"`），尚未真实执行 |
| C3 | C2 基础上，`execution_mode == "runner"` 产出真实网页且可打开 |

## 案例台账

| 案例 | 规格文件 | 成熟度 | 输入 hash (`baseline.sha256` / `input_hash`) | 最近重跑 | 备注 |
|---|---|---|---|---|---|
| 校园失物招领 | `b01-spec-planner/docs/fixtures/campus-lost-found.spec.json` | **C1** | `spec_version=S1-v1.0`（无 baseline 字段，C0 手写升级） | 2026-11-29 | 闭环回归基线：`pipeline --spec` 通过；B01 动态计划默认输入 |
| 实验室设备借用 | `b01-spec-planner/docs/fixtures/lab-equipment-loan.spec.md` | **C1** | 待记录 | 待重跑 | md 格式规格，`pipeline --spec` 通过 |
| 四则计算器（L1） | `calculator.spec.json` | **待建** | — | — | D-5 规划：最小链路验证，非产品目标 |
| 待办事项（L2） | `todo.spec.json` | **待建** | — | — | D-5 规划：8—12 条需求 |
| 校园活动报名与签到（C2→C3） | `campus-activity-signup.spec.json` | **待建（目标 C3）** | — | — | B-5 生成 C2 规格；D-5 用 runner 跑到 C3 |

## E-7 维护约定

1. 每两周重跑一次上表案例，把 `baseline.sha256` 与计划 `input_hash` 记入"输入 hash"列。
2. C3 案例必须额外记录：run_id、模型 ID、usage 总和、产物 hash、预览 URL（见
   [`REAL_ACCEPTANCE_REPORT.md`](testing/REAL_ACCEPTANCE_REPORT.md)）。
3. 主文档 1.5 的"至少一个 C3"口径以本表为准；目前**尚无 C3 案例**，因为
   B-5（C2 规格生成）与 D-5（真实执行重建）尚未合入，REAL 运行需要模型 Key。
4. 本表只记可复现事实；未执行的案例保留"待建/待跑"，不提前标成熟度。

## 复现命令

```powershell
python -m workflow_runtime pipeline --spec b01-spec-planner/docs/fixtures/campus-lost-found.spec.json
python -m workflow_runtime pipeline --spec b01-spec-planner/docs/fixtures/lab-equipment-loan.spec.md
```
