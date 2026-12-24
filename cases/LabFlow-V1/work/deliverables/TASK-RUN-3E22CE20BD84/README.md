# LabFlow 高校实验室综合管理平台（V1 本地演示版）

LabFlow V1 是本地独立运行的前后端 Web 系统，为学生、教师、实验室管理员、系统管理员提供分角色工作台，覆盖实验室维护、空闲时段日历、预约申请、本人取消与教师统一审批。后端为 backend/app.py（Python 标准库 + SQLite 单文件），前端为 frontend/index.html（原生 HTML/CSS/JS，无 CDN），由后端一进程同源托管，前端仅通过同源 /api 真实 HTTP 与后端交互。

## 运行环境

- Python 3.8 及以上，仅使用标准库，无需 pip install，无第三方依赖。
- 任意现代浏览器。

## 启动

在项目根目录执行：

    python backend/app.py --host 127.0.0.1 --port 8090 --db labflow.db

参数说明：

- --host：监听地址，默认 127.0.0.1
- --port：监听端口，默认 8090
- --db：SQLite 数据库文件路径，默认 labflow.db（相对当前工作目录解析）

启动后访问 http://127.0.0.1:8090/ ，后端同源托管 frontend/index.html（GET / 返回带 no-cache 的页面），前端刷新即可获取最新文件。

## 演示口令与账户

- 演示口令由环境变量 LABFLOW_DEMO_CODE 注入；未配置时后端随机生成并打印到启动控制台。
- Linux/macOS：export LABFLOW_DEMO_CODE=你的口令
- Windows PowerShell：$env:LABFLOW_DEMO_CODE="你的口令"
- 本说明不内置任何固定口令值，口令只存在于环境变量或启动控制台输出中，不落盘到文档。
- 内置账户（共用同一演示口令，角色见括号）：admin（admin 系统管理员）、teacher（teacher 教师）、lab（lab 实验室管理员）、student1（student 学生）、student2（student 学生）。
- 首次启动自动播种：上述五个账户，以及实验室 id=1「综合实验室」（开放 08:00-20:00，容量 10，启用）。数据库已存在时不重复播种，账户不物理删除、不复用用户名。

## 数据与持久化

- 全部数据存于 --db 指定的 SQLite 文件：users/labs/bookings/history/sessions 五表。
- 会话存 sessions 表；停用账户或修改角色立即删除该用户全部会话，旧会话重放返回 401；历史预约与审批记录不因停用或改角色而改写，归属可追溯。
- 密码以 PBKDF2-HMAC-SHA256 加盐哈希存储，不明文落库。
- 停止：在启动终端按 Ctrl+C。重启：再次执行同一启动命令即可；账户状态、角色、实验室配置、预约数量与状态、审批/取消历史、日历占用与冲突判断均与停止前一致。

## 日志

- 运行日志与（未配置环境变量时的）随机演示口令打印到启动终端标准输出；需要留存时自行重定向，例如 python backend/app.py --host 127.0.0.1 --port 8090 --db labflow.db >> labflow.log 2>&1 。

## HTTP 接口概览

约定：成功均 200，JSON 对象或数组直返、不包裹 data；错误统一 {"error": "..."}，401 未认证、403 越权、404 不存在、409 业务冲突、422 非法输入。登录后请求带 X-Lab-Session 头（兼容 Authorization: Bearer）。

- GET /api/health -> {"status":"ok"}
- POST /api/login {username,password} -> {session,user:{id,username,name,role,enabled}}
- GET /api/me -> user；POST /api/logout -> {"status":"ok"}
- GET /api/users（admin）-> [user]；POST /api/users（admin）：新建 {username,name,role,enabled?} 或修改 {id,role?,enabled?} -> user；重复用户名 409，非法角色/参数 422
- GET /api/labs -> [lab:{id,name,opens,closes,capacity,enabled}]；POST /api/labs（lab）：新建 {name,opens,closes,capacity,enabled?} 或修改附 id -> lab；影响未来已批准预约的停用/缩时/缩容整体 409，无部分写入
- GET /api/calendar?lab_id=&date=YYYY-MM-DD[&start=&end=] -> {open_time,close_time,busy,free}；仅已批准预约占用，左闭右开、首尾相邻不冲突；非法日期、参数成对缺失、非开放时间 422
- GET /api/bookings -> [booking]（student 仅本人，teacher/lab/admin 全部）
- POST /api/bookings（student）{lab_id,date,start,end,people?=1,reason?} -> booking
- POST /api/bookings/{id}/approve（teacher，reason 可选）、/reject（teacher，reason 必填，空 422）、/cancel（student 本人，开始时刻或之后 409）
- booking 含 id、student_id、student_name、lab_id、lab_name、date、start、end、people、reason、status（pending/approved/rejected/cancelled）、created_at、history（created/approved/rejected/cancelled，追加记录，每次状态转换只写一条）。

## 业务规则要点

- 整间实验室独占预约，不拼室；容量只限制单笔预约人数。
- 时间采用本地同日、分钟精度、左闭右开区间；重叠按既有开始小于新结束且既有结束大于新开始判断，首尾相邻不冲突。
- 仅已批准预约形成占用；待审批不占位。同一学生同室 pending/approved 重叠申请返回 409；不同学生的重叠待审批申请可并存。
- 创建预约与批准均在 BEGIN IMMEDIATE 写事务内完成查重/复核（状态、实验室启用、当前开放时间、人数容量、已批准时段独占冲突）与写入，失败整体回滚，不留部分写入；取消与审批在事务内串行复查最新状态，最终状态唯一。
- 实验室维护只校验未来已批准预约冲突，待审批预约不阻塞维护、留待审批时重新校验；任何失败维护不留下配置、预约或历史的部分更新；实验室只停用、不物理删除。
- 取消仅学生本人且在开始前；重复取消、开始后取消返回 409；已批准预约取消后占用同步释放。
- 日历由服务端实时计算，前端展示不替代申请、维护或审批时的服务端校验。

## 目录结构

- backend/app.py：后端单文件（HTTP 服务、静态托管、API、SQLite 持久化）
- frontend/index.html：前端单页（登录、侧边导航、数据概览、日历查询、预约申请、我的/全部预约、审批中心、实验室维护、账户管理）
- docs/delivery-labflow-web-v1-v2-v3-71d56eaa.md：交付说明与需求追溯表

## 验证说明

- 自动化检查以交付包声明的 checks 为准。本 README 只提供复现步骤，不声称任何实测结果。
- 执行方需按 docs/delivery-labflow-web-v1-v2-v3-71d56eaa.md 中追溯表逐项以真实 HTTP 请求复测 401/403/422/409、重复提交、并发竞争与重启一致性；未完成实测前验收结论保持待验证。
