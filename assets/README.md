# 项目展示资源

## 版本与来源

截图来自用户确认的同级 `labflow-archive` 工作副本，分支 `archive/labflow-v1`，提交 `412a98d6ccb0318ab07cca326ae6f689e0a7519d`，服务为 7210，前端构建版本为 `430f0fc211e1`。它不是当前外层 7100 服务的截图。为统一仓库展示，本目录集中保存这些图片，但未合并两个版本的业务代码。

截图通过本机 Chrome 全屏实拍，仅进行了页面导航、展开或折叠和滚动；没有修改页面数据、拼接界面、重画 UI 或美化验收数字。部分页面含浏览器扩展浮钮，它属于拍摄环境。截图中的历史记录不代表本次重新执行了模型或业务测试。

当前任务为 `TASK-RUN-171C46B0D62A`，需求讨论为 `RUN-6C293CAD0E`。PRD 标题、默认交付类型与日志空态等原始界面均保留；不据此扩大已完成能力。

## 架构与流程

- [系统架构 SVG](diagrams/system-architecture.svg) / [PNG](diagrams/system-architecture.png)
- [核心流程 SVG](diagrams/core-workflow.svg) / [PNG](diagrams/core-workflow.png)

图按当前外层模块实现和归档版扩展分别核对。绿色为公共状态与证据，棕色底部单列归档版交付扩展；不是把另一版本的能力视为当前版本已有能力。SVG 可直接编辑，不包含外部图片或字体下载。

## 真实截图索引

| 页面 | 截图内容 |
| --- | --- |
| [项目总览](screenshots/01-platform-overview.png) | LabFlow 当前项目、完成进度与需求入口 |
| [需求讨论](screenshots/02-multi-role-collaboration.png) | 讨论状态、轮次及四位评审 |
| [多角色协作圆桌](screenshots/02b-roundtable-detail.png) | 产品经理、用户研究员、技术架构师、质疑者及已保存对话 |
| [需求与方案 / PRD](screenshots/03-requirements-prd.png) | 已确认的需求版本与进入开发条件 |
| [DAG 编排与执行](screenshots/04-dag-orchestration.png) | 23 个节点、依赖边及 T23 执行详情 |
| [智能体执行中心](screenshots/05-agent-execution.png) | 三类智能体的任务与测试要求 |
| [T23 执行证据](screenshots/05b-agent-t23-evidence.png) | 任务事件、三项规定测试与 ACCEPT 结论 |
| [测试与交付验收](screenshots/06-test-acceptance.png) | 7/7 需求、11/11 检查、独立签名节点 1/23，复用 22 节点 |
| [验收报告](screenshots/07-delivery-report.png) | 返工、复测、缺陷关闭与档案下载入口 |
| [源码与成果交付](screenshots/07b-source-package.png) | 真实源码包、打包清单、测试报告及验收记录 |
| [LabFlow 历史案例](screenshots/08-labflow-history.png) | 一条讨论与五条任务运行，分别保留原始与返工记录 |
| [观测与回溯](screenshots/09-observation-traceability.png) | 跨阶段时间轴及真实模型调用摘要 |

| [问题与返工](screenshots/10-fix-retest.png) | LF04-owner 原始失败、T23 返工及复验关闭 |

## 证据与复现

[来源清单](provenance.json) 记录截图摘要、尺寸、来源版本、运行编号及架构参考文件的 SHA-256。[核对说明](../docs/SHOWCASE_EVIDENCE.md) 记录口径和限制，[案例找回说明](../docs/LABFLOW_RECOVERY.md) 给出独立端口的启动命令。

LabFlow 最终返工复用 22 个节点，仅重做 T23；原始执行中的两次超时和人工集成另存于案例档案。页面中的“独立签名节点 1/23”不能改写为 23 个节点均重新独立签名。
