# 质量属性验收报告

> 三类证据之一：技术闭环见 [`P0_CLOSURE_REPORT.md`](P0_CLOSURE_REPORT.md)，
> 真实模型见 [`REAL_ACCEPTANCE_REPORT.md`](REAL_ACCEPTANCE_REPORT.md)。本文只记质量属性。

## 1. 断点恢复（实测）

```text
$ python -m workflow_runtime pipeline --scenario retry
```

`run_all_checks.py` 的「闭环演示（重试）」步骤在本次逐项验证中随跨块闭环通过；
断点恢复还可通过 B02 接口复现：

```text
POST /api/task-runs/{id}/replay    事件回放一致性检查
GET  /api/task-runs/{id}/restore   断点快照恢复
```

`workflow_runtime/test_closed_loop.py` 13 项测试覆盖失败→重试→阻断→恢复链路（实测通过）。

## 2. 前端性能与可达性基准（待运行）

F-4 的基准脚本 `node tests/ui_perf.mjs` 会产出 `work/ui-perf.json`，字段包括：

| 指标 | 阈值 | 本次结果 |
|---|---|---|
| 100 任务大图首屏可交互 | < 2000 ms | 待运行 |
| 拖动帧率 | ≥ 30 fps | 待运行 |
| 文字对比度（WCAG） | ≥ 4.5 | 待运行 |
| 可见焦点元素（键盘可达） | ≥ 5 且有可访问名 | 待运行 |

本次环境未启动浏览器 CDP 基准（`npm test` 需要 4321 端口的可访问页面），
故不填写数字。复现命令（在启动前端后）：

```powershell
cd frontend
node tests/ui_perf.mjs http://127.0.0.1:7100
```

## 3. 观测可追溯性（实测）

E-2 落库 + E-3 前端已打通，验证点：

- `GET /api/task-runs/{id}/observations` 返回按 `seq` 递增的观测列表，支持 `subject` 过滤与 `after` 游标；
- `GET /api/task-runs/{id}/model-calls?output_hash=<hash>` 支持因果级反查（E-2 路由测试 6 条全绿）；
- mock 运行时 `/model-calls` 返回空数组，前端显示"尚无记录（mock 运行不产生模型调用）"，**不伪造行**；
- 讨论侧事件经 controller 现有 `on_event` 钩子桥接，不改 `controller.py` 本体。

## 4. 静态资源 MIME（integration 修复，实测）

`origin/integration` 已含 `69b349f fix: normalize .js MIME type for B05 static bundle`；
B02 单端口对 `.js` 返回 `text/javascript`，静态资源测试（`test_static.py`）通过。
