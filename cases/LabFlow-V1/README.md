# LabFlow V1 · 高校实验室预约与审批

**最新交付为自动返工验收版。** 7100 工作台的「历史项目」可查看五条任务运行。打开[最终验收](http://127.0.0.1:7100/?review=TASK-RUN-171C46B0D62A)查看 7 项需求、11 项检查及 1 项已关闭缺陷。独立签名只计本次重跑的 T23，另外 22 个节点沿用已核验产物。

[新版源码包](work/deliverables/TASK-RUN-171C46B0D62A/_package/source.zip) · [启动说明](work/deliverables/TASK-RUN-171C46B0D62A/README.md) · [自动验收报告](records/automatic/7100-LabFlow-验收报告.md) · [项目档案](records/automatic/7100-LabFlow-项目档案.zip) · [7100 独立复查](records/automatic/7100-independent-verification.json)

解压新版源码后，在解压目录执行 `python -X utf8 backend/app.py --host 127.0.0.1 --port 8091 --db labflow.db`。从终端读取本次演示口令，在 http://127.0.0.1:8091/ 登录。请使用空闲端口与独立数据库。

## 早期人工复核版

这是 2026 年 12 月 24 日在 7100 工作台运行的案例档案。**最终返工版完成 23 个任务，7 项需求均经人工复核通过。** 原始执行在 T23 遇到两次模型超时，之后由 Codex 接手集成，使用受控执行器完成测试。返工版复用了 22 个节点，只重做了 T23。

[流程验证报告](work/labflow-7100/final/00-流程验证报告.md) · [最终源码](work/labflow-7100/final/V1/) · [可运行压缩包](work/labflow-7100/final/LabFlow-V1.zip) · [交付与验收材料](work/labflow-7100/LabFlow-V1-交付与验收.zip) · [验收矩阵](work/labflow-7100/final/验收矩阵.md)

![LabFlow 预约日历](work/labflow-7100/final/01-预约日历.png)

### 运行早期人工复核版

解压最终版 `work/labflow-7100/final/LabFlow-V1.zip` 到单独的空目录。在解压目录中使用 Python 3.12 运行以下命令。

```sh
python -X utf8 backend/app.py --host 127.0.0.1 --port 8090 --db data/labflow.db
```

打开 http://127.0.0.1:8090/ ，用终端生成的本次口令登录。例如学生使用 `student1`，教师使用 `teacher`。若端口已占用，可修改命令中的端口。要复现历史演示数据，可在首次启动前将 [演示库](work/labflow-7100/demo/data/labflow.db) 复制到空项目的 `data/labflow.db`。预约日期保留原样，旧日期的预约需在历史记录中查看。详见[运行说明](work/labflow-7100/final/V1/README.md)。

## 运行时间线

| 记录 | 用途 | 查阅位置 |
| --- | --- | --- |
| `RUN-6C293CAD0E` | 需求讨论、澄清、评审与定稿 | [讨论记录](b02-workflow-agent/data/RUN-6C293CAD0E.json) · [需求规格](work/labflow-7100/R1.json) · [设计](work/labflow-7100/design.json) · [计划](work/labflow-7100/plan.json) |
| `TASK-RUN-A85BCB2F` | 模拟运行，保留初始状态 | [运行列表](records/task-state/task_runs.jsonl) |
| `TASK-RUN-1B702DDF` | 原始执行，T23 两次在约 300 秒时超时，第 3 次完成本地集成 | [执行日志](work/labflow-7100/real.log) · [T23 日志](work/labflow-7100/t23.log) · [T23 尝试记录](records/T23.jsonl) · [原版产物](work/deliverables/TASK-RUN-1B702DDF/) |
| `TASK-RUN-0AAFEA66FB0D` | 针对 FIX-B721A5CA 返工并复验 | [最终产物](work/deliverables/TASK-RUN-0AAFEA66FB0D/) · [验收记录](work/labflow-7100/final/验收记录.json) · [交付截图](work/labflow-7100/final/04-交付验收.png) |
| `TASK-RUN-3E22CE20BD84` | 自动返工前，指定其他学生编号预约返回 200，预期为 403 | [失败记录](records/automatic/TASK-RUN-3E22CE20BD84.json) |
| `TASK-RUN-171C46B0D62A` | kimi-k3-1 局部修复 T23，复测通过后关闭 FIX-A6E9059CEC | [验收记录](records/automatic/TASK-RUN-171C46B0D62A.json) |

## 日志与数据

- [工作目录](work/labflow-7100/)保留各阶段日志、错误输出、脚本、原始交付包及截图。早期人工复核的同名文件以 [final](work/labflow-7100/final/) 中的返工版为最终依据。
- [任务事件](records/task-state/task_run_events.jsonl)共 280 条，[观测记录](records/task-state/observations.jsonl)共 165 条，[模型调用](records/task-state/model_calls.jsonl)共 60 条，其中讨论 28 次、执行 32 次。调用记录保留平台实际保存的摘要、状态、耗时及用量字段，超时请求的供应商计费状态未知。
- [修复记录](work/repairs/)保留两次绑定执行的基线、候选快照和事件。[绑定配置](work/repair-bindings/)和历史日志中的本机路径仅用于溯源。原运行与返工运行各保留三份独立测试日志，位于对应交付目录的 `.b06-evidence/`。
- [接口复测](work/labflow-7100/final/requests.jsonl)与[补充测试](work/labflow-7100/final/extra-requests.jsonl)合计 265 次请求。[浏览器复测记录](work/labflow-7100/final/browser.json)保存当时的 16 项检查结果。
- [平台数据库](b02-workflow-agent/data/)与[逐表 JSONL](records/)按本案例筛选，详见[各表行数](records/counts.json)。JSONL 每行对应一条数据库记录，同一记录在数据库与导出文件中仅计一次。平台启动日志仅截取案例相关时段。
- 档案不含共享演示口令、会话凭据、模型密钥、签名私钥、其他案例数据、进程文件和临时缓存。历史运行脚本可能写入本机服务，查阅记录无需执行这些脚本。数据库只供离线查看，请勿覆盖正在运行的工作台。

## 核验

在本目录执行 `python -X utf8 verify.py`，核对 [SHA-256 清单](SHA256SUMS)、SQLite 与 JSONL 内容、四次成功运行的产物摘要、超时记录、人工复核与自动返工结果。清单覆盖除清单自身外的全部归档文件。校验程序不连接模型服务，也不重放历史写入。
