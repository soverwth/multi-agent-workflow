# 本地联调副本

[组员分支整合及验证](docs/TEAM_MERGE_7210.md) · [最新验收运行](http://127.0.0.1:7210/?review=TASK-RUN-2C4107F8&check=3)

[标准版需求示例](http://127.0.0.1:7210/?prd=RUN-E853DE6D43) · [对应交付验收](http://127.0.0.1:7210/?review=TASK-RUN-F8CDB631&check=3)

需求文档默认显示标准版，可切换精简版和详版。下载采用当前所选正文。新项目档案同时保留标准版和精简版，旧档案按冻结时的内容读取。演示文档包含两项需求、七条验收条件，使用离线讨论和预设样例数据。

[最新项目档案与独立复测](docs/PROJECT_RECORDS_7210.md) · [打开验收页下载项目档案](http://127.0.0.1:7210/?review=TASK-RUN-4DB508A5&check=3)

[Docker 环境和已跑通的自动修复验收](docs/DOCKER_7210.md) · [查看真实验收](http://127.0.0.1:7210/?review=TASK-RUN-29A6348D&check=3)

[本轮预优化及验证记录](docs/PREVIEW_INTEGRATION.md) · [精简需求演示](http://127.0.0.1:7210/?prd=RUN-9FF7CDBAD1) · [修复记录](http://127.0.0.1:7210/?repairs)

2026-12-18 · [打开工作台](http://127.0.0.1:7210/) · 分支 `codex/local-preview`

本目录有独立 Git 仓库，不配置远程推送地址。原工作台仍用 7100。副本在原仓库忽略的 `work/` 下，清理该目录前请保存此副本。副本未复制原项目密钥、任务库、模型调用历史和真实 EXE 运行目录。

[交付验收、定向返工与组员联调说明](docs/DELIVERY_REVIEW.md) · [查看演练对比](http://127.0.0.1:7210/?review=TASK-RUN-F2A3AC9DE456&check=2)

## 复查讨论和交付

1. 打开 7210，选择「真实接口」连接副本的本地 API。启动脚本默认禁用外部模型，任务执行模式为 mock。接口连接状态和模型执行模式是两件事。
2. 在「历史项目」打开「本地联调示例」的讨论，编号 `RUN-E005F655D9`。首批上限 1 轮，已在第 1 轮停止，保留 2 条待处理问题。可查看停止原因、逐项处置或明确追加批次。该记录可修改，测试不会依赖此编号。
3. 在「需求与方案」或「规格与计划」选择交付类型后创建计划。可选网页、Windows EXE 与网页、完整前后端项目。也可直接在「规格与计划」展开「导入已有规格生成计划」走示例路径。
4. 选择完整前后端项目后，在「成果交付」点击「生成任务管理示例项目」，再启动示例后端，点击「打开运行中的应用」。静态预览只展示前端。试加一条任务，执行受控重启，刷新确认数据保留。结束后点击「停止后端」。
5. 示例项目位于 `work/deliverables/<运行编号>/`。编辑 `frontend/index.html` 后刷新应用。工作台源码变动则在本副本 frontend 目录运行 `npm run build:publish`，成功后刷新 7210。

重启此副本时在本目录执行 `python -X utf8 preview.py`。若尚无前端构建，在 frontend 下先执行 `npm ci` 和 `npm run build:publish`。副本的任务与需求记录存放在 `b02-workflow-agent/data/`。

## 接收后续增量

| 来源 | 已包含的提交 | 用途 |
|---|---|---|
| 本地原工作区 | `local-baseline`（`a7dc083`） | 在 e3d098d 上保存原有 54 个文件的改动 |
| feat/discussion-cap-and-issues | `1d3960f` | 预算、问题清单、开发检查，合并点 a4ee8c3 |
| feature/delivery-stage | `0859b1e` | 前后端项目、源码包、发布与进程管理，合并点 d3de2c2 |

后续在副本内用 `git fetch --no-tags https://github.com/soverwth/multi-agent-workflow.git refs/heads/<组员分支名>` 读取更新。一次处理一个分支，用 `git log --oneline HEAD..FETCH_HEAD` 和 `git diff --stat HEAD...FETCH_HEAD` 复核新增内容。两条分支历史均已保留，正常追加提交可以增量合并。如果组员重写历史，先比对实际内容。已接入的执行和交付提交见上方本轮记录。

## 首次联调验证（历史结果）

| 目录 | 命令 | 结果 |
|---|---|---|
| b01-spec-planner | `python -m pytest tests -q`（PYTHONPATH 含 src） | 59 通过 |
| b02-workflow-agent | `python -m pytest tests -q` | 308 通过，含 3 项跨分支测试 |
| b04-agent-integration | `python -m pytest tests/gateway -q`（PYTHONPATH 含 src） | 105 通过 |
| b06-quality-consensus | `python -m pytest tests -q` | 80 通过 |
| frontend | `npm test`、`npm run lint`、`npm run build:publish` | 50 通过，检查和构建通过 |
| frontend | `node tests/ui_smoke.mjs http://127.0.0.1:7210` | 109 项检查通过 |
| 副本根目录 | `python workflow_runtime/verify_contracts.py` | 11 项通过 |

跨分支测试见 [test_preview_integration.py](b02-workflow-agent/tests/test_preview_integration.py)。示例使用内置模板和真实 HTTP、SQLite，演练了增删改查、筛选、修改 HTML 后重新请求、受控重启和数据保留。只允许在本机启动内置模板后端。任意生成的后端仍需隔离执行环境。未使用付费模型重新生成项目、未测试新的真实 EXE 或自动修复闭环。此次未合入其他独立功能分支。
