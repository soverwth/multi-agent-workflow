# 交付说明 · LabFlow 高校实验室综合管理平台。学校实验室现在靠微信群和人工登记预约、借用、归还、报修和审批，常有预约冲突、设备去向不明和统计困难。建设本地可独立运行的 Web 系统，为学生、教师、实验室管理员和系统管理员提供分角色的工作台。完整需求分三期。
V1 基础版：本地账户登录退出、用户和角色权限、实验室信息和开放时间与容量管理、日历查询空闲时段、预约申请与取消、并发冲突检测、统一审批中心（同意、驳回、原因和历史）。学生提交自己的预约，教师审批，实验室管理员维护实验室，系统管理员管理账户。审批通过后同一实验室同一时段只能有一笔有效预约。支持异常输入、权限越界、重复提交和服务重启后的数据一致性。
V2 标准版：设备档案、分类、库存状态、借还审批、逾期管理、故障上报、维修分配及工单进度、消息通知与个人待办。
V3 完整版：实验室使用率、预约趋势、设备借用排行与维修图表、操作日志、预约规则及借用期限等系统设置。
界面采用现代化中文后台风格，侧边导航、数据概览、表格搜索筛选分页、表单弹窗，模块视觉统一。

## 版本与来源
- 运行编号：`TASK-RUN-0AAFEA66FB0D`
- 交付类型：`full-web-project`
- 交付版本：`未生成`
- 生成时间：2026-12-24T02:32:11+00:00

## 前置依赖
- Python 3.10+（本仓库当前验证环境为 3.13）；SQLite 3.38+。
- 生成项目的依赖清单见 `D:\School\multi-agent-workflow\work\deliverables\TASK-RUN-0AAFEA66FB0D/backend/requirements.txt`，按其中的约定安装。
- 所有密钥由运行环境在启动时提供，源码包与本文档不含任何真实凭据值。

## 接口与数据规格
- `POST /api/project-755990bb/op-req-v1-001`
- `POST /api/project-b3846266/op-req-v1-002`
- `POST /api/project-8069dc05/op-req-v1-003`
- `POST /api/project-a87a2bee/op-req-v1-004`
- `DELETE /api/project-e7744e1e/op-req-v1-005`
- `POST /api/project-93c5a914/op-req-v1-006`
- `POST /api/project-7d66fdc5/op-req-v1-007`

## 配置步骤
1. 解压源码包到可写目录。
2. 检查 `D:\School\multi-agent-workflow\work\deliverables\TASK-RUN-0AAFEA66FB0D/backend/requirements.txt`，在隔离环境中安装依赖。
3. 数据文件放在 `D:\School\multi-agent-workflow\work\deliverables\TASK-RUN-0AAFEA66FB0D\data\tasks.sqlite3`；父目录必须存在且可写。

## 启动命令
```sh
cd D:\School\multi-agent-workflow\work\deliverables\TASK-RUN-0AAFEA66FB0D
py -3 -m unittest discover -s backend/tests -v
py -3 -m backend.app --host 127.0.0.1 --port 5000 --db D:\School\multi-agent-workflow\work\deliverables\TASK-RUN-0AAFEA66FB0D\data\tasks.sqlite3
```

浏览器访问 http://127.0.0.1:5000/ 。

## 访问、刷新与受控重启
- 访问地址：http://127.0.0.1:5000/
- 刷新：前端文件修改后刷新浏览器即可（前端资源禁止强缓存）；后端修改后先停止再启动，权威入口见「受控重启」。工作台的 `/preview/` 只提供静态快照，真实 API 交互请启动后端后访问上表地址。
- 受控重启：`POST /api/runtime/restart` 会先核实进程归属、停止自有进程树，再复用原参数启动并等待健康检查。
- 停止：优先调用工作台 `POST /api/runtime/stop`（带 owner_token 校验）；手工启动时用 Ctrl+C，或按 PID 结束进程树，不要直接杀掉其它项目进程。

## 数据与持久化
- 数据文件：`D:\School\multi-agent-workflow\work\deliverables\TASK-RUN-0AAFEA66FB0D\data\tasks.sqlite3`；重启后复用同一文件即可保留业务数据。
- 平台运行日志：`D:\School\multi-agent-workflow\work\deliverables\TASK-RUN-0AAFEA66FB0D\data\runtime.log`；日志中不记录密钥，交付清单只记录路径、字节数与 SHA-256。

## 测试与证据
```sh
py -3 -m unittest discover -s backend/tests -v
```
测试结果、版本清单与产物摘要与本次运行编号绑定，可在运行详情中查看。

## 已知问题与边界
- 无已知阻断问题
