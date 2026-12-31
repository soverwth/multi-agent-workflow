# 本地运行指南

## 环境与目录

使用 Python 3.12+、Node.js 22.12+ 和 npm。从包含 frontend、workflow_runtime 和各模块目录的外层项目根目录开始。不要误入同名嵌套副本。

推荐使用独立 Python 虚拟环境。Windows 可执行 python -m venv .venv，并使用 .venv/Scripts/python.exe 运行后端与检查脚本。前端依赖由 frontend/package-lock.json 固定，使用 npm ci 安装。

## 启动工作台

从根目录逐行执行。

```sh
cd frontend
npm ci
npm run build
cd ../b02-workflow-agent
python -m backend.app --host 127.0.0.1 --port 7100
```

访问 http://127.0.0.1:7100/。后端提供构建后的页面与接口。仅启动后端但没有构建前端，不能保证得到集成工作台。日志留在终端，Ctrl+C 停止服务。

## 模拟与真实运行

| 目的 | 前提 | 结果口径 |
| --- | --- | --- |
| 模拟闭环 | 本地 Python 与项目模块 | 核验调度、状态与质量门控制 |
| 真实需求讨论 | 配置兼容模型服务 | 保存生成来源与讨论记录 |
| 真实工程执行 | Runner、工具与相应授权配置 | 核对实际文件与执行证据 |
| 独立业务验收 | 对应可信用例、环境与需求映射 | 按当前版本判定覆盖与结果 |

启动参数 --execution-mode runner 只选择模式，不会自动配置所有执行环境。配置详见 [模型接入](LLM_INTEGRATION.md) 与 [集成说明](INTEGRATION.md)。

## 常见问题

- 页面不是预期版本时，先确认启动目录，并重新构建 frontend。
- 端口冲突时通过 --port 选择空闲端口，浏览器使用同一端口。
- Python 模块导入失败时，确认当前目录及解释器；模块级依赖以各自 pyproject.toml 为准。
- 模型异常时查看终端与观测记录，不将超时或空输出当成成功。
- 历史项目未出现时，先确认记录属于哪份副本。不要用另一份数据库覆盖当前数据。
- 依赖安装失败时保留错误日志，核对本机环境和网络，不删除锁文件来规避问题。

## 停止与保留

停止服务后保留数据库、日志和交付物。需要干净实验时使用新的任务数据库或独立工作副本，具体参数可通过 python -m backend.app --help 查看。

模拟演示入口会清空其状态目录，默认是 work/demo-state。运行前按 [测试指南](TESTING.md) 生成独立目录，不要把已有项目目录作为 --state-dir。自定义 --run-id 时，当前实现要求以 TASK-RUN- 开头。
