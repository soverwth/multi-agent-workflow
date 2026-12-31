# 本地检查与验收

## 文档与模拟闭环

从根目录执行。

```powershell
python scripts/check_docs.py
python workflow_runtime/verify_contracts.py
$checkRoot = Join-Path 'work' ('check-' + [guid]::NewGuid().ToString('N'))
python -m workflow_runtime pipeline --scenario success --state-dir "$checkRoot/success"
python -m workflow_runtime pipeline --scenario retry --state-dir "$checkRoot/retry"
python -m workflow_runtime pipeline --scenario blocked --state-dir "$checkRoot/blocked"
python -m workflow_runtime pipeline --scenario evidence --state-dir "$checkRoot/evidence"
```

以上使用 PowerShell 的随机目录名。其他 shell 请同样为每次检查指定新的 `--state-dir`。演示入口会删除并重建选中的状态目录；默认目录为 `work/demo-state`，请勿指向历史项目。

这些场景主要检查流程控制。失败或阻塞场景出现预设失败状态是场景设计的一部分，应核对输出与回放结果。

## 模块与前端

后端控制模块可从 b02-workflow-agent 运行 python -m unittest discover -s tests -v。规划、执行、持久化与质量模块的依赖和命令以各自 README、pyproject.toml 及既有集成工作流为准，避免从根目录混合发现同名测试包。

在 frontend 目录运行 npm run build、npm run lint 和 npm run test。浏览器检查需要先启动对应服务，入口见 frontend/README.md。

## 真实项目验收

保存运行标识、需求与计划版本、模型配置名称、产物摘要、规定用例及实际结果。不要记录模型密钥。隔离环境缺失、调用超时、证据缺失与真实业务断言失败应分别报告。

模拟输出、静态页面预览和模型自报成功不能代替真实业务检查。案例的原始执行、人工介入与返工子版本应分别留档。

## 本次整理的验证范围

文档检查只核对入口链接，不代替真实业务验收。模拟结果、真实执行和独立业务测试应分别记录。
