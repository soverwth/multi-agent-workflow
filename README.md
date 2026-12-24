# 通用多智能体协作开发平台

本仓库实现一个可适配不同业务系统的多智能体协作开发平台。平台将需求讨论、设计规格、任务编排、Agent 执行与证据验收串成可追溯的开发流程，并提供 Web 工作台查看任务依赖图（DAG）、运行状态和交付物。

## 核心流程

1. 提交项目想法，由多智能体讨论需求与建设方案。确认 R1 需求基线后，可生成供任务规划使用的设计规格。
2. 从设计规格生成带依赖和验收条件的任务。也可以直接导入符合契约的 JSON 或 Markdown 设计规格。
3. 编排器按依赖调度 Agent，独立质量门核验产物与测试证据。工作台展示执行过程、交付物和事件回放。

## 快速开始

安装 Python 3.12 或更高版本、Node.js 22.12 或更高版本，以及 npm。

```sh
git clone --branch archive/labflow-v1 https://github.com/soverwth/multi-agent-workflow.git
cd multi-agent-workflow/frontend
npm ci
npm run build

cd ../b02-workflow-agent
python -m backend.app --host 127.0.0.1 --port 7100
```

打开工作台，从「项目主理人」发起需求讨论，或从「规格与计划」用示例规格启动任务运行，再到「编排与执行」查看任务图。[本地工作台](http://127.0.0.1:7100/)

### 在历史项目中查看 LabFlow V1

本分支首次按上方命令启动时，工作台会从[案例档案](cases/LabFlow-V1/)自动导入 LabFlow V1。已有仓库切换分支后，请在 `frontend` 下重新执行 `npm ci` 和 `npm run build`，再启动后端。查看案例无需模型密钥或 Docker，也无需重新执行任务。

打开 [7100 工作台](http://127.0.0.1:7100/) 的「历史项目」，按以下入口查看。

| 入口 | 内容 |
| --- | --- |
| 需求讨论 `RUN-6C293CAD0E` | 查看过程与对话、需求与方案 |
| LabFlow V1 · 最终返工版 | 点击「查看交付成果」，查看 7 项人工复核、验收报告，下载源码包或项目档案 |
| LabFlow V1 · 原始执行与 T23 修复 | 点击「查看执行结果」，进入「观测与回溯」核对两次超时和原始调用记录 |
| LabFlow V1 · 模拟初始记录 | 保留编排初始状态，最终验收以返工版为准 |

也可[直接打开最终交付](http://127.0.0.1:7100/?review=TASK-RUN-0AAFEA66FB0D)。返工版继承 22 个已完成节点，重做 T23。独立运行 LabFlow 请参考[项目启动说明](cases/LabFlow-V1/work/labflow-7100/final/V1/README.md)。

原始执行保留 T23 两次 300 秒超时和后续人工接手记录。回放时，工作台从返工创建事件读取继承的节点，保留原有事件时间线。新建的完整 Web 交付任务会分步生成后端、前端及交付说明与检查。超时后可核对调用记录并确认恢复，详见[交付节点超时处理](docs/EXEC_RECOVERY.md#完整-web-交付节点超时)。

导入只在默认任务库和交付目录下生效。工作台会核对文件摘要，按行追加数据库记录，只创建缺失文件，保留已有项目。它不会启用归档中的修复命令、导入登录会话或调用模型。首次成功后，重启会保留后续编辑及删除。原始档案仍可离线查阅。

如果没有看到案例，请查看启动日志中的 `LabFlow V1` 或 [健康检查](http://127.0.0.1:7100/api/health) 的 `restart_state.labflow`。首次成功显示 `imported`，后续显示 `already_imported`。同编号内容冲突或校验失败会显示 `skipped` 和原因，取消本次导入。保留原有工作区即可在新目录克隆本分支查看案例。

后端启动可附加 `--pid-file <路径> --log-file <路径> --version <版本>` 记录进程归属与交付版本；
这些信息由 `GET /api/health` 暴露（新增 `pid` / `cwd` / `started_at` / `version` / `log_path` / `processes` 字段，旧字段不变）。

### 模型设置

每次启动工作台，模型配置均为空，默认使用本地规则。要使用模型，请在「项目总览」打开「自定义模型设置」，填写服务地址、模型名称和密钥，或先点击「DeepSeek 预设」再补充密钥。保存后仅对当前服务进程生效，重启后需重新填写。[模型接入说明](docs/LLM_INTEGRATION.md)

本分支中的 LabFlow 案例经过脱敏，组员自己的运行数据仍保存在本地。请勿提交本机 `work/`、数据库或模型密钥。[启动独立的 7210 预览](docs/LOCAL_PREVIEW.md)

### 成果交付

规格启动页可选择交付类型：默认 `single-page` 生成单页网页；选择 `full-web-project` 时，
交付任务会要求真实前后端源码与联调验收。在「成果交付」页可以：

1. 生成确定性前后端脚手架（后端 REST API + SQLite 持久化，前端通过真实 `fetch` 调用接口）；
2. 打包源码 ZIP + `MANIFEST.json` + `DELIVERY.md`，清单只记录路径/字节数/SHA-256，疑似凭据会阻断打包；
3. 通过 `启动后端 / 停止后端 / 受控重启` 管理生成项目进程。操作需 `owner_token`，服务端校验归属后杀整棵进程树并等待健康检查；
4. 查看前端构建版本（`GET /api/frontend/version`）与历史交付说明。

相关接口：`GET /api/delivery/types`、`POST /api/delivery/{run_id}/scaffold`、`POST /api/delivery/{run_id}/package`、
`GET /api/delivery/{run_id}/package`、`GET /api/delivery/{run_id}/manifest`、`GET /api/delivery/{run_id}/notes`、
`POST /api/runtime/start|stop|restart`。脚手架自检命令：`py -3 -m unittest discover -s backend/tests -v`。

## 验证

在仓库根目录运行以下两条命令。

```sh
python workflow_runtime/verify_contracts.py
python -m workflow_runtime pipeline --scenario success
```

成功场景使用校园失物招领示例和确定性的模拟执行，预期 24 项任务全部通过。更多场景见 [闭环运行说明](workflow_runtime/README.md)。

## 项目结构

| 模块 | 职责 |
| --- | --- |
| [B01 规格规划](b01-spec-planner/) | 规格归一化、任务分解、计划校验 |
| [B02 流程编排](b02-workflow-agent/) | 需求讨论、任务调度、HTTP API |
| [B03 共享黑板](b03/) | 状态、事件与检查点持久化 |
| [B04 Agent 执行](b04-agent-integration/) | 模型适配、执行网关与受控工具 |
| [B05 Web 工作台](frontend/) | DAG、运行记录与交付物展示 |
| [B06 质量验收](b06-quality-consensus/) | 证据校验、缺陷记录与回归验收 |

## 文档

- [项目需求规格](docs/PROJECT_REQUIREMENTS.md)
- [项目流程设计](docs/PROJECT_WORKFLOW.md)
- [任务目标与任务过程](docs/PROJECT_GOALS_AND_PROCESS.md)
- [项目总览](docs/PROJECT_OVERVIEW.md)
- [任务编排与规格契约](docs/TASK_ORCHESTRATION.md)
- [集成运行与回归测试](docs/INTEGRATION.md)
- [大模型 API 接入](docs/LLM_INTEGRATION.md)
- [GitHub 协作与分支流程](docs/BRANCHING.md)
- [团队分工（历史快照）](docs/TEAM_DIVISION.md)
- [课程作业与现状对照（2026-12-01 快照）](docs/HOMEWORK_SCOPE.md)
- [案例成熟度与验收记录](docs/CASES.md)
- [观测数据与回溯契约](docs/OBSERVATION.md)
- [成果交付阶段改动说明](docs/成果交付阶段改动说明.md)
