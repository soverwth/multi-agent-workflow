# 7210 本地联调记录

本文是上轮联调记录，文末的容器环境问题已在[后续 Docker 联调](DOCKER_7210.md)解决。

本次从 `342a378` 继续，在 `codex/local-preview` 分支保存。原工作区和 7100 不参与试验。副本没有配置远程推送地址。数据、演示产物和截图保存在副本内，Git 提交不含运行数据库或真实密钥。

## 如何复查

- [精简需求](http://127.0.0.1:7210/?prd=RUN-9FF7CDBAD1) 默认显示产品目标与范围、约束与待确认事项、功能需求、技术方案、验收标准。可以切换详版、编辑、按需下载。页面和精简 Markdown 共用同一读模型，保留原有完整文档和编辑数据。
- 本地教材交换演练用离线讨论和测试输入构造。r5 精简版共 1174 个字符，详版 3332 个字符，均含五项需求和十条验收条件。浏览器测试会在指定的演练项目中保存新版本，使用专门的测试记录运行。
- 「下载本版讨论记录」读取当前快照。保存修订前，系统把原版正文、消息、异议与处置、评审、事件、预算和失败原因保存到独立文件。版本记录只保存摘要。读取旧版会校验文件内容、运行号与版本。旧数据缺失时不拿新数据补写。例子中 r1 到 r4 均已核对。导出遮盖常见密钥字段和文本，但自由文本可能含个人信息，外发前应复核。
- [修复记录](http://127.0.0.1:7210/?repairs) 展示本地绑定任务。演练默认关闭外部模型，未绑定真实任务时列表为空。尝试历史保留故障码、阶段、证据引用和预算。已确认未发送的请求可限次重试。结果未知时先暂停核单。授权只对具体补丁有效，拒绝和过期不会放行。绑定的修复通过且已发布后，在原节点重新排队，重新检查配置、文件摘要、测试和质量门。不能用创建返工版本跳过待确认和未知结果。
- [原交付版本](http://127.0.0.1:7210/?review=TASK-RUN-F0FA8E45) 与 [修复后的对比](http://127.0.0.1:7210/?review=TASK-RUN-F2A3AC9DE456&check=2) 仍可复查。模拟示例使用真实 HTTP、浏览器和 SQLite，保留模拟标识。生成源码包后可以查看路径与清单。

## 组员分支与后续整合

| 读取的分支 | 参考版本 | 已接入和保留的边界 |
| --- | --- | --- |
| feat/automatic-blockage-recovery | `41df512` | 在 `618c8d4` 合入。保留本地并行调度、运行级执行模式、进度记录、受控恢复和验收。绑定文件与真实运行号、任务号匹配才进入独立修复路径。B06 独立测试需要固定的 Docker 镜像。 |
| integration 与 docs/requirements-cleanup | `75f96eb`、`02f7c28` | 在 `107a08a` 合入项目文档。工作台精简正文和历史归档由本地另外实现，后续如有 PRD 代码提交需对照字段和导出格式。 |
| feat/delivery-stage-integrated | `9c77a0f` | 选取 `377e399`、`ea4a7fc`、`8901e1d`、`1edd19c`、`9c77a0f`。接入逐项语义风险确认、干预记录、方案排版、源码包路径和清单、独立交付测试。保留本地页面结构、验收和返工，未整体合并该分支的工作台改版。 |

本次远端头保留在副本的 `refs/local-input/{exec,del,prd,integration}` 下。后续先对照本表和 `git log --cherry-mark --left-right HEAD...refs/local-input/del`，避免重复应用已手动合并的交付变更。真正合并前重点复核自动解阻、版本变化后旧授权失效、PRD 归档与任务输入快照对应关系。后续已补充[跨阶段项目档案](PROJECT_RECORDS_7210.md)。

## 本机验证

| 目录 | 命令或脚本 | 通过 |
| --- | --- | ---: |
| b02-workflow-agent | `python -X utf8 -m pytest -q tests -k "not test_runner_signs_independent_test_results_and_gate_checks_context_and_artifacts"` | 322 |
| b02-workflow-agent | `python -X utf8 -m pytest -q tests/live_exec_acceptance.py -k "not generated_script and not http_sqlite and not ambiguous_connection"` | 16 |
| b03 | `python -X utf8 -m pytest -q b03_implementation/tests` | 57 |
| b04-agent-integration | `python -X utf8 -m pytest -q tests/gateway` | 105 |
| b06-quality-consensus | `python -X utf8 -m pytest -q tests -k "not test_runner_timeout_and_output_limit and not test_runner_does_not_expose_process_environment"` | 78 |
| frontend | `npm test`，另有 `npm run lint` 及 `npm run build:publish` | 51 |
| frontend | `node tests/ui_smoke.mjs http://127.0.0.1:7210` | 109 |
| frontend | `node tests/prd_smoke.mjs http://127.0.0.1:7210 RUN-9FF7CDBAD1` | 39 |
| frontend | `node tests/ui_smoke.mjs http://127.0.0.1:7210 --review-demo TASK-RUN-F2A3AC9DE456` | 12 |
| 副本根目录 | `python -X utf8 workflow_runtime/verify_contracts.py` | 11 |

首次完整运行中，1 项 B02 签名测试和 2 项 B06 隔离测试因未配置固定镜像而失败。最终筛选回归排除了这 3 项，另有 3 项依赖 Docker 的 EXEC 实测未运行。本机没有 Docker，未回退宿主机执行生成脚本。未调用付费模型，未复验真实 EXE 或真实容器中的自动补丁发布。组员在 [EXEC_RECOVERY.md](EXEC_RECOVERY.md) 的历史测试数据只供参考。
