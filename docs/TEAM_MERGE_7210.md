# 7210 组员分支整合记录

2026-12-22 在独立仓库 `work/local-preview` 的 `codex/local-preview` 分支完成。本轮保留合并前指针 `codex/7210-before-team-merge`（`adc56db`）。未修改原项目的工作文件和 Git 引用，未推送。

## 核对范围

通过 Git 读取 origin 的 33 个分支头和 33 个 PR 头，保留在副本的 `refs/local-scan/*` 和 `refs/local-pr/*`。与上一轮核对的分工提交一致。主分支仍在 `99da963`。下表列出本次分工涉及的分支。早期同步、归档和其他历史实验分支未整体并入。

| GitHub 分支 | 提交 | 在副本中的处理 |
| --- | --- | --- |
| feat/discussion-cap-and-issues | 1d3960f | 已在历史中，保留讨论预算、逐条处置及定稿前确认 |
| feature/delivery-stage | 0859b1e | 已在历史中，保留完整项目、原子发布和受控重启 |
| feat/automatic-blockage-recovery | 41df512 | 已在历史中，保留故障分级、操作确认与受限修复 |
| docs/requirements-cleanup | 02f7c28 | 已在历史中，保留三种文档视图和历史快照 |
| integration | 75f96eb | 已在历史中，包含需求文档 PR |
| feat/delivery-stage-integrated | 9c77a0f | 此前分项接入，本次合并分支并解决 19 个冲突文件 |

## 冲突处理与验收

- 保留本地单页、完整前后端和 EXE 交付选择与对应写入范围校验。接入项目总览按项目展示代表运行、智能体中文名称、任务图缩放、交付卡片及复制路径。历史项目仍可查看其他版本。
- 按运行保护派发期间的记录，等待调度、并发执行或质量验收期间均防止误删。其他空闲运行可独立处理。列表查询在数据库中一起读取运行模式和活动节点数。
- 保留受控启停、并行派发、逐项验收、定向返工和项目档案。编辑节点先应用到草稿，保存新版本时检查冲突。两标签页联调确认重做后 v3 同时保留两次编辑，原运行仍绑定 v1。
- [标准版需求](http://127.0.0.1:7210/?prd=RUN-152D12E05F) · [自动修复记录](http://127.0.0.1:7210/?repairs=b2a7aedcce34461b8e00a6faa7ad31e1) · [成果交付与验收](http://127.0.0.1:7210/?review=TASK-RUN-2C4107F8&check=3)
- 本机交付包为 `work/docker-acceptance/TASK-RUN-2C4107F8/交付与验收.zip`。离线讨论生成需求后，演练选用内置全栈项目和一个绑定的修复任务。两轮规则补丁分别处理函数语法和健康接口字段错误。使用真实 Docker、B06 签名校验及实际浏览器操作。未调用付费模型，未实测任意需求的模型生成或 Windows EXE 编译。

## 本轮测试

| 位置 | 命令 | 通过 |
| --- | --- | ---: |
| b01-spec-planner | `python -X utf8 -m pytest -q tests` | 59 |
| b02-workflow-agent | `python -X utf8 -m pytest -q tests` | 332 |
| b02-workflow-agent | `python -X utf8 -m pytest -q tests/live_exec_acceptance.py` | 19 |
| b03 | `python -X utf8 -m pytest -q b03_implementation/tests` | 57 |
| b04-agent-integration | `python -X utf8 -m pytest -q tests/gateway` | 105 |
| b06-quality-consensus | `python -X utf8 -m pytest -q tests` | 80 |
| frontend | `npm test`，另通过 `npm run lint` 与 `npm run build:publish` | 51 |
| 副本根目录 | `python -X utf8 workflow_runtime/verify_contracts.py` | 11 |
| frontend | `node tests/ui_smoke.mjs http://127.0.0.1:7210` | 109 |
| frontend | 上述命令加 `--task-f-integration`，B05_PREVIEW_TEST_ROOT 设为副本 work/deliverables 的绝对路径 | 28 |
| frontend | `node tests/ui_layout.mjs http://127.0.0.1:7210` | 66 |
| frontend | `node tests/prd_smoke.mjs http://127.0.0.1:7210 RUN-8B49F50C0B`，仅使用专用测试副本，会新增修订 | 46 |
| 副本根目录 | `python -X utf8 docker_delivery_demo.py`，会新增独立演练运行 | 19 |
| 副本根目录 | `python -X utf8 verify_demo_package.py TASK-RUN-2C4107F8` | 2 |

Docker 测试使用本机 7210 环境和固定镜像。独立目录核验了 8 个文件、修改前端后刷新、重启后数据持久化。测试日志见副本 `work/team-*.log`。
