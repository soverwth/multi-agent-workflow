# 通用多智能体协作开发平台

本仓库实现一个可适配不同业务系统的多智能体协作开发平台。平台将需求讨论、设计规格、任务编排、Agent 执行与证据验收串成可追溯的开发流程，并提供 Web 工作台查看任务依赖图（DAG）、运行状态和交付物。

## 送审

本章节汇总《软件工程与项目实践》课程团队项目的产品视频、工程笔记、过程复盘与案例项目材料；全部送审材料位于 [`./送审/`](./送审/)，建议先读[送审材料导读](./送审/README.md)。**结果重要，过程与成长同样是送审材料的主线**：工程笔记把真实失败、修正、复测与仍未越过的边界一并保留下来。

### 1. 预答辩材料、产品宣传视频与工程笔记

- **预答辩 PPT（待补入，必须项）**：当前尚未放入本仓库；请将最终 `.pptx`（**逐页讲稿写入演讲者备注**）放入 [`送审/预答辩/`](./送审/预答辩/)，具体检查项见[预答辩 PPT 放入说明](./送审/预答辩/README.md)。补入后须把本行“待补入”替换为实际 PPT 链接。
- **产品视频（6 分 03 秒，实机录屏 + 配音字幕）**：[`平台全流程与LabFlow实机演示.mp4`](./送审/产品视频/平台全流程与LabFlow实机演示.mp4)
- **工程笔记《通用多智能体协作开发平台工程笔记》（40 页 PDF，以本版为准）**：[查看 PDF](./送审/工程笔记/工程笔记.pdf)。正文八章＋附录 A–G；建议先读第 6 章（成果交付、独立验收与返工）和第 7 章（对照实验与故障复盘）。

### 2. 案例项目短介及库链接

1. **LabFlow V1 · 高校实验室综合管理平台（平台端到端交付案例）**
   - **项目短介**：面向学生、教师、实验室管理员和系统管理员的高校实验室预约与审批系统，覆盖开放时段、预约与取消、教师审批、实验室维护、账户角色与审批历史。最终归档包含可独立运行的 Python 标准库 + SQLite Web 应用、26 个交付文件与完整验收记录：返工复测后 **7/7 需求、11/11 独立检查、23/23 任务通过**；定向返工复用 22 个已核验节点，只重跑并重新签名 T23。
   - **案例项目仓库链接**：[`https://github.com/soverwth/multi-agent-workflow/tree/archive/labflow-v1`](https://github.com/soverwth/multi-agent-workflow/tree/archive/labflow-v1)（平台仓库的 `archive/labflow-v1` 归档分支，保留完整源码、运行 JSON、返工前后的对比证据与交付物。）

### 3. 各辅助材料链接

- **送审目录导读（评审路线、亮点与口径）**：[`./送审/README.md`](./送审/README.md)
- **评审用证据索引**：[`./送审/证据索引.md`](./送审/证据索引.md)。把关键数字逐项对应到原始归档 JSON、源码、校验脚本和主分支文档。
- **贡献分配讨论模板（待全组讨论，不是提交版）**：[`./送审/贡献分配讨论模板.xlsx`](./送审/贡献分配讨论模板.xlsx)。旧分配表、说明及按 GitHub 提交数测算的结果已删除；当前没有可提交的贡献分配结果。
- **文件完整性清单**：[`./送审/MANIFEST.sha256`](./送审/MANIFEST.sha256)

### 4. 过程记录表填写值（TW团队项目）

- **TWGIT URL1（WF4SE）平台 GitHub URL 全地址**：`https://github.com/soverwth/multi-agent-workflow`
- **TW GIT URL2（SE PRJ）案例项目 Git URL 全地址**：`https://github.com/soverwth/multi-agent-workflow/tree/archive/labflow-v1`

## 核心流程

1. 提交项目想法，由多智能体讨论需求与建设方案。确认 R1 需求基线后，可生成供任务规划使用的设计规格。
2. 从设计规格生成带依赖和验收条件的任务。也可以直接导入符合契约的 JSON 或 Markdown 设计规格。
3. 编排器按依赖调度 Agent，独立质量门核验产物与测试证据。工作台展示执行过程、交付物和事件回放。

## 快速开始

安装 Python 3.12 或更高版本、Node.js 22.12 或更高版本，以及 npm。

```sh
git clone https://github.com/soverwth/multi-agent-workflow.git
cd multi-agent-workflow/frontend
npm ci
npm run build

cd ../b02-workflow-agent
python -m backend.app --host 127.0.0.1 --port 7100
```

打开工作台，从「项目主理人」发起需求讨论，或从「规格与计划」用示例规格启动任务运行，再到「编排与执行」查看任务图。[本地工作台](http://127.0.0.1:7100/)

首次在全新目录启动 main 时，模型配置和历史项目均为空。每次启动后端都需要重新配置模型，本机创建的历史项目会保留。查看 LabFlow 运行记录及交付成果请使用 [归档分支](https://github.com/soverwth/multi-agent-workflow/tree/archive/labflow-v1)。同一目录曾自动导入归档时，切回 main 后默认使用独立的 `b02-workflow-agent/data/main/` 和 `work/main/deliverables/`，原库仍可在归档分支查看。切换分支后请重新构建前端并重启后端。

后端启动可附加 `--pid-file <路径> --log-file <路径> --version <版本>` 记录进程归属与交付版本；
这些信息由 `GET /api/health` 暴露（新增 `pid` / `cwd` / `started_at` / `version` / `log_path` / `processes` 字段，旧字段不变）。

### 模型设置

每次启动工作台，模型配置均为空，默认使用本地规则。要使用模型，请在「项目总览」打开「自定义模型设置」，填写服务地址、模型名称和密钥，或先点击「DeepSeek 预设」再补充密钥。保存后仅对当前服务进程生效，重启后需重新填写。[模型接入说明](docs/LLM_INTEGRATION.md)

本地运行记录和交付包保存在运行环境中，仓库只保留项目代码、文档和测试所需样例。请勿提交 `work/`、数据库或导出的项目成果。[启动独立的 7210 预览](docs/LOCAL_PREVIEW.md)

### 成果交付

打开成果交付时，平台按需求核对文件、页面规则和独立测试。内置任务管理示例使用临时数据库进行浏览器测试，LabFlow V1 等已绑定用例的项目通过 B06 在独立 Docker 容器中复测。对于可定位的失败，可启用一次自动返工，保留原版并在新版本回归测试。详见[配置独立测试与自动返工](docs/AUTOMATIC_ACCEPTANCE.md)。

规格启动页可选择交付类型：默认 `single-page` 生成单页网页；选择 `full-web-project` 时，
交付任务会要求真实前后端源码与联调验收。在「成果交付」页可以：

1. 静态预览前端页面。登录和数据读写需要在实际运行的应用中验证。
2. 打包源码 ZIP、`MANIFEST.json` 和 `DELIVERY.md`。清单记录路径、字节数和 SHA-256，发现疑似凭据会阻断打包。
3. 仅在完整前后端项目的模拟运行（`mock`）中生成任务管理示例并启动示例后端。停止和重启时服务端校验 `owner_token`。独立启动的应用由各自的启动工具管理。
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
