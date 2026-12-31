# 查看组员 LabFlow V1 归档案例

main 保留平台代码与测试，组员的 LabFlow 完整运行档案位于 archive/labflow-v1 分支。不要用个人历史运行代替该案例，也不要用归档数据库覆盖正在运行的 main 数据库。

建议在独立目录检出：

```sh
git clone --branch archive/labflow-v1 https://github.com/soverwth/multi-agent-workflow.git labflow-archive
cd labflow-archive/frontend
npm ci
npm run build
cd ../b02-workflow-agent
python -X utf8 -u -m backend.app --host 127.0.0.1 --port 7210
```

[查看最终自动返工验收版](http://127.0.0.1:7210/?review=TASK-RUN-171C46B0D62A)。进入历史项目也可查看 RUN-6C293CAD0E 的需求讨论以及原始、人工复核和自动返工任务。

查看历史无需模型密钥或重新运行任务。最终版本复用 22 个节点，仅重做 T23；原始执行的两次超时与人工接手记录仍保留。案例来源与源码包说明见归档分支 cases/LabFlow-V1/README.md。

本次展示整理使用该分支本地副本，并在 cases/LabFlow-V1 下执行 python -X utf8 verify.py，通过 450 个文件及 SQLite 导出核对；历史自动返工记录为 7/7 需求与 11/11 检查。这是档案完整性核对，不是本次重新调用模型或执行业务验收。
