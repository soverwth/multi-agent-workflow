# LabFlow V1 交付说明与需求追溯表

- 计划版本：PLAN-labflow-web-v1-v2-v3-71d56eaa-v1.0
- 输入快照：48e3efa08c9ed1938d6bc3d0205b3ca81a1b13df99c7be4f8910599b21375a73
- 交付类型：full-web-project；candidate_base_commit：null
- 交付范围：V1 基础版定稿内容；V2（设备借还、维修工单、通知待办）与 V3（统计图表、操作日志、系统设置）列入后续路线图，不在本次交付内。

## 交付清单

| 文件 | 说明 |
| --- | --- |
| backend/app.py | 后端单文件：Python 标准库 HTTP 服务 + SQLite 持久化，同源托管前端与 /api |
| frontend/index.html | 前端单页：原生 HTML/CSS/JS，无 CDN，仅真实 HTTP 请求同源 /api |
| README.md | 依赖、启动（--host/--port/--db）、演示口令、数据与持久化、停止重启、日志、接口说明 |
| docs/delivery-labflow-web-v1-v2-v3-71d56eaa.md | 本交付说明与需求追溯表 |

## 运行方式（详见 README.md）

固定入口：python backend/app.py --host 127.0.0.1 --port 8090 --db labflow.db 。仅 Python 标准库，无需安装第三方依赖。演示口令由环境变量 LABFLOW_DEMO_CODE 注入，未配置则随机生成并打印到启动控制台。内置五账户 admin/teacher/lab/student1/student2（角色 admin/teacher/lab/student）与实验室 id=1（08:00-20:00，容量 10，启用）。数据存于 --db 指定的 SQLite 文件（users/labs/bookings/history/sessions 五表），Ctrl+C 停止、同命令重启后状态一致。

## 接口与状态码约定

成功均 200，JSON 对象/数组直返；错误统一 {"error":...}：401 未认证、403 越权、404 不存在、409 业务冲突、422 非法输入。会话经 X-Lab-Session 头传递（兼容 Authorization: Bearer）。接口清单：GET /api/health；POST /api/login；GET /api/me；POST /api/logout；GET/POST /api/users（admin）；GET/POST /api/labs（lab 写）；GET /api/calendar；GET/POST /api/bookings（student 写）；POST /api/bookings/{id}/approve、/reject（teacher）、/cancel（student 本人）。

## 需求追溯表

验证口径：本表不声称已完成实测；集成报告结论 OPEN、TC-REG-LABFLOW-WEB-V1-V2-V3-71D56EAA 与 TC-FLOW-01 为 UNVERIFIED 的状态不因本交付关闭。所有条目在真实 HTTP 复测完成前一律标记为待验证。

| 需求 | 实现位置 | 关键机制 | 验证状态 |
| --- | --- | --- | --- |
| REQ-V1-001 本地账户与四角色权限 | backend/app.py：users/sessions 表、api_login、api_users_write、require、current_user；frontend/index.html：登录页、账户管理页 | 服务端逐接口角色校验；停用/改角色即删全部会话、旧会话重放 401；重复用户名 409、非法角色/参数 422；历史预约与审批记录不改写；密码 PBKDF2 加盐哈希 | 待验证 |
| REQ-V1-002 实验室与开放信息维护 | api_labs_write；前端 page-labs | opens<closes、capacity 正整数 422；维护冲突只检查未来已批准预约，命中停用/缩时/缩容整体 409 且回滚；待审批不阻塞、审批时复核；只停用不物理删除 | 待验证 |
| REQ-V1-003 服务端空闲时段日历 | GET /api/calendar；前端 page-calendar | 服务端按当前配置与已批准预约实时计算 busy/free；待审批/已驳回/已取消不占位；左闭右开、首尾相邻不冲突；非法日期、参数成对缺失、非开放时间 422 | 待验证 |
| REQ-V1-004 学生本人预约申请 | api_booking_create；前端 page-apply | 学生身份取自会话；people 默认 1、正整数且不超容量；开放时间/同日/start<end 校验；BEGIN IMMEDIATE 写事务内查重（本人同室 pending/approved 重叠 409）并插入；不同学生重叠待审批可并存 | 待验证 |
| REQ-V1-005 学生本人取消预约 | api_booking_action 之 cancel 分支；前端 page-bookings | 仅学生本人、开始前；他人 403；重复取消、开始后取消 409；取消已批准后占用释放；同一预约只追加一条取消历史；与审批在事务内串行复查最新状态 | 待验证 |
| REQ-V1-006 教师统一审批与历史追溯 | api_booking_action 之 approve/reject 分支；前端 page-approve | 空原因驳回 422；重复审批、审批已取消/已驳回 409；批准在同一写事务内复查 pending、实验室启用、当前开放时间、人数容量与已批准时段独占冲突；并发批准重叠申请最多一笔成功；history 追加可追溯审批人与原因 | 待验证 |
| REQ-V1-007 异常处理、并发与重启一致性 | backend/app.py 全量 401/403/422/409 分支、ThreadingHTTPServer + BEGIN IMMEDIATE 串行写、SQLite 五表持久化 | 失败请求无部分写入；创建/审批/取消/维护均事务化；重启后账户、会话、实验室、预约、历史与冲突判断一致；前端提示来自真实 API 响应，无静态模拟成功 | 待验证 |

## 验收用例映射

- TC-DELIVERY-01：核对必需文件齐全（backend/app.py、frontend/index.html、README.md、本文件）与启动说明可复现（固定入口、--host/--port/--db、LABFLOW_DEMO_CODE、五账户、数据目录与持久化、停止重启与日志说明），且不含硬编码口令与未实测的通过结论。
- TC-FULL-STACK-01：核对后端含五表建表、BEGIN IMMEDIATE 事务、登录与会话（X-Lab-Session）、日历与预约接口实现；前端含对 /api/login、/api/labs、/api/bookings、/api/calendar 的真实 fetch 调用。
- TC-WEB-PREVIEW-01：核对前端入口含 LabFlow 标题与登录、导航、日历、申请、审批、实验室维护、账户管理等页面元素 id，且无外部 CDN 引用。

## 已知边界与假设

- 本地演示默认教师可审批全部实验室预约，不另设教师与实验室的管辖关系。
- 账户不物理删除、不复用用户名，本期不提供密码重置。
- 容量是单笔预约参与人数上限，预约为整间实验室独占，不开放拼室。
- 不设置客户端幂等键；防重依赖服务端事务查重。
- 时间采用本地同日、分钟精度、左闭右开区间。
- 不接校园统一认证、短信、支付或任何第三方付费接口。
- 本交付为本地隔离原型；未完成真实 HTTP 复测前不形成验收结论。

## V2 / V3 路线图（不在本次交付）

- V2 标准版：设备档案、分类、库存状态、借还审批、逾期管理、故障上报、维修分配及工单进度、消息通知与个人待办。
- V3 完整版：实验室使用率、预约趋势、设备借用排行与维修图表、操作日志、预约规则及借用期限等系统设置。
