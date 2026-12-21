# 7210 项目档案与独立交付复测

2026-12-21，独立分支 `codex/local-preview`。本次只读对照 GitHub 33 个分支，未发现相对上轮的新提交。`main` 为 `99da963`，`integration` 为 `75f96eb`，讨论、解阻、交付、文档分支分别为 `1d3960f`、`41df512`、`9c77a0f`、`02f7c28`。接续交付分支 `39fa263` 的运行继承逻辑，只补齐缺少的交付类型、项目标题和接口信息。工作台布局沿用本机版本。

## 本轮可复查记录

[精简 PRD r2](http://127.0.0.1:7210/?prd=RUN-E863196D13) · [两次补丁](http://127.0.0.1:7210/?repairs=6ff47d16b3a74ba0980babe8e60b404a) · [最终验收](http://127.0.0.1:7210/?review=TASK-RUN-4DB508A5&check=3)

在成果交付的「验收报告」点击「下载项目档案」。`work/docker-acceptance/TASK-RUN-4DB508A5/交付与验收.zip` 还包括源码、修复摘要、浏览器截图和容器证据。运行数据、私钥及交付压缩包均留在副本的忽略目录。

- **需求与版本**　从已确认讨论创建任务时，冻结精简正文与讨论，记录 PRD 版次、R1 摘要和归档文件摘要。后续编辑不改变旧任务档案。重算替换输入时更新规格摘要并解除旧讨论关联。外部导入及无冻结记录的旧计划只提供当时的规格快照。
- **执行与验收**　档案包括任务依赖、执行尝试、故障和修复差异、测试用例、质量门、复测证据、交付文件摘要及已有交付说明。导出时检查验收版本和讨论摘要，过滤敏感字段，排除运行数据库、环境文件和原始命令日志。待验证、失败或模拟运行也能留档，报告保留实际结论。源码另行下载。
- **复测边界**　离线讨论通过工作台接口确认并按示例修订。B01 生成全栈计划后，演练取相同需求和设计输入，单独建立一个受控修复任务，使用内置项目注入语法与接口故障。B04 在真实 Docker 中执行两轮规则修复，B06 验证签名，浏览器复测两条需求。没有调用付费模型，未测试由模型执行整张任务图或任意项目的代码生成。默认工作台保持模拟模式。

## 复现

从副本根目录启动 `python -X utf8 preview.py`。保留已启动的 7210 时无需重复启动。容器镜像与本机依赖见 [Docker 环境](DOCKER_7210.md)。下列第一条命令会新增独立演练记录。第二条可单独验证本次已有交付，复验新演练时替换运行号。

```powershell
python -X utf8 -u docker_delivery_demo.py
python -X utf8 verify_demo_package.py TASK-RUN-4DB508A5
```

独立验证先比对档案、源码清单和本地模板，仅启动内容完全匹配的内置应用。临时目录下的 8 个文件全部核验通过，接口与持久化单测 2 项通过，独立启动、修改前端后刷新、新增任务和后端重启后读取均通过。验证结束后关闭临时服务。

## 本轮验证结果

| 目录 | 命令 | 结果 |
| --- | --- | --- |
| b02-workflow-agent | `python -X utf8 -m pytest -q tests --tb=short` | 329 通过 |
| b02-workflow-agent | `python -X utf8 -m pytest -q tests/live_exec_acceptance.py --tb=short` | 19 通过 |
| frontend | `npm run build:publish`、`npm run lint`、`npm test` | 构建、检查通过，单测 51 通过 |
| frontend | `node tests/ui_smoke.mjs http://127.0.0.1:7210` | 109 通过 |
| 副本根目录 | `python -X utf8 workflow_runtime/verify_contracts.py` | 11 通过 |
| 副本根目录 | `python -X utf8 -u docker_delivery_demo.py` | 18 项浏览器检查通过，ZIP 内容及逐文件摘要通过 |

上述 B02 测试使用本机 Docker 的进程级 TLS 配置和缓存的固定镜像，未跳过容器测试。
