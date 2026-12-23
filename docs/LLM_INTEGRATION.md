# 大模型 API 接入说明

第一阶段支持 OpenAI-compatible Chat Completions 接口。新启动的工作台使用空白模型配置，默认运行本地规则。
可手动选择 DeepSeek 预设，也可以填写其他兼容服务或局域网模型。模型参与需求生成、四角色讨论、契约细化与语义评审。
B02 负责讨论状态、四角色共识和阶段迁移，B01 把带哈希的设计规格基线转成任务计划，
B02 编排器负责执行。结构审查、语义签核与内容哈希校验不会被模型的一段自然语言声明替代。

## 统一工作台配置

启动 B02 后，在「项目总览」的「自定义模型设置」中填写地址、模型名称和密钥。以下为示例。

- 模型 API 地址：`https://api.deepseek.com`
- 模型名称：`deepseek-chat`
- API Key：个人密钥

点击“保存并启用”。密钥只保存在当前 B02 进程的内存中，服务重启后需要重新填写。
设置卡片显示「已启用」和模型名称后，新建的第一阶段运行会调用模型生成 R1 草案。

超时和输出长度留空时，保存后使用 45 秒和 8192 token。扩展参数留空时不附加厂商字段。同一服务进程内刷新可查看已保存的非密钥参数。

## 独立命令行测试

工作台服务不会读取这些变量。仅在单独运行需要真实模型的命令行测试时，按需为当前终端设置环境变量。以下为 PowerShell 示例。

```powershell
$env:SE_WORKFLOW_LLM_ENABLED = "true"
$env:SE_WORKFLOW_LLM_API_KEY = "你的 API Key"
$env:SE_WORKFLOW_LLM_BASE_URL = "https://api.deepseek.com"
$env:SE_WORKFLOW_LLM_MODEL = "deepseek-chat"
```

也可以使用 `DEEPSEEK_API_KEY` 作为 API Key 环境变量名。密钥不会写入仓库，
不要把它放入 README、截图或提交记录。

## 运行逻辑

```text
用户想法 + 多轮插话 + Proposal + 观点 + 异议
    ↓
OpenAI-compatible API 输出结构化需求、讨论与评审结果
    ↓
B02 四角色共识 → 发布带哈希的 R1
    ↓
真实契约细化 → 结构审查 + 四角色语义评审 → design spec 基线
    ↓
B01 动态任务计划 → B02 编排器 → B04 执行 → B05 可视化
```

模型返回必须包含 `requirements` 数组。每项需要 `req_id`、`description`、`priority`、
`acceptance` 和可选 `constraints`。服务端会拒绝缺少验收条件、重复编号或超过 8 项的结果。

契约修订与复审会接收黑板中的上一轮 `semantic_review`，逐项核对旧风险；桥接层重建结构审查时不会丢失这段历史输入。带旧风险的修订按单条需求分批，并将操作契约与数据模型分两次真实调用生成，两段均使用 8192 tokens 上限。数据模型段只返回新增或确有修订的实体，未变化旧实体由系统确定性保留；旧数据模型超过 4000 字符时按单实体拆分真实调用，并只在首个实体调用生成非功能项，避免批量复述或单批过大造成长 JSON 截断。修订端会从风险中提取本需求必须补登记的操作 ID，保留无关旧定义；复审端另以顶层 `previous_semantic_risks` / `previous_semantic_signoffs` 接收历史，避免模型遗漏嵌套输入。设计阈值与实测值必须分开，`planned_not_run` 不填实测数值。修订成功后旧评审失效；只有新一轮四角色签核、模型来源、结构状态和内容哈希均有效，语义状态才会通过。

没有 API Key 时，系统使用本地领域规则兜底。聊天社交、失物招领、设备预约和通用系统会生成
不同的需求集合，方便离线演示。页面会显示“本地规则兜底”，不会把本地结果伪装成模型输出。

## API 状态接口

```text
GET  /api/llm/config
POST /api/llm/config
```

状态接口用 `key_configured` 表示是否保存了密钥。`POST` 支持接口地址、模型名称、密钥、启用状态、
超时、输出 token 预算与 JSON 扩展参数。配置保存在当前后端进程。
