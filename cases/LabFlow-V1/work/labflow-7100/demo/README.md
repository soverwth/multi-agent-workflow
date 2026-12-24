# LabFlow V1 · 高校实验室预约

本地课程演示。Python 3.12 标准库即可，无需 npm、模型密钥或外网。在解压根目录执行以下命令。

```sh
python -X utf8 backend/app.py --host 127.0.0.1 --port 8090 --db data/labflow.db
```

在浏览器打开 http://127.0.0.1:8090/ 。终端显示本次演示口令，也可在启动前用 LABFLOW_DEMO_CODE 环境变量指定。每次启动默认生成新口令。全部本地演示账号共用口令，适合单机演示，不支持生产身份认证。会话有效期八小时，退出、停用或角色变化可撤销。仅监听本机。

| 账号 | 角色和操作 |
|---|---|
| student1、student2 | 学生，查询日历，填写人数、时段及用途，申请或取消本人的预约 |
| teacher | 教师，在审批中心批准、驳回、查看历史 |
| lab | 实验室管理员，维护开放时段、容量与启用状态 |
| admin | 系统管理员，添加、停用、启用账号，变更角色 |

先用两名学生申请同一实验室明天 10 至 11 点的时段，再用教师批准其中一笔。另一笔审批应提示时段冲突。回到获批学生的日历，查看占用并尝试取消。修改 frontend/index.html 后保存并普通刷新即可看到更新。后端修改后按 Ctrl+C 停止服务并复用原命令和数据库路径重启，预约及历史保留。HTTP 日志输出到终端标准错误。数据库首次创建时自动写入五名使用者和三间实验室。

## 接口与验收

POST 使用 application/json。POST /api/login 提交 username 和 password，后续把响应中的 session 放到 X-Lab-Session 标头。GET /api/me 查询当前身份，POST /api/logout 注销。GET /api/health 用于健康检查。

| 路径 | 方法与用途 |
|---|---|
| /api/users | GET 账户列表。POST 新建时提供 username、name、role，修改时提供 id、role、enabled |
| /api/labs | GET 实验室列表。POST 提交 name、opens、closes、capacity、enabled，修改时附 id |
| /api/calendar | GET 查询 lab_id 和 date，可同时提供 start、end。返回 busy 和 free |
| /api/bookings | GET 预约及操作历史。POST 提交 lab_id、date、start、end、people、reason |
| /api/bookings/{id}/approve、reject、cancel | POST 状态变更，驳回须提供非空 reason |

日期为 YYYY-MM-DD，时刻为 HH:MM，以服务本地时间为准。未登录返回 401，越权返回 403，资源或状态冲突返回 409，参数无效返回 422。请求成功返回 200。禁止删除账户或实验室，保留历史。

```sh
python -X utf8 backend/test_api.py
```

该命令使用独立临时 SQLite 和真实 HTTP 请求，覆盖角色、维护、日历、申请、取消、审批、并发与重启。测试不修改演示数据。运行程序只使用 backend 与 frontend；如果平台源码包另含 src 与 evidence，那些是中间节点产物和历史证据，不是额外启动入口。

## 交付来源

讨论 RUN-6C293CAD0E，执行 TASK-RUN-1B702DDF。V2 设备与维修、V3 分析与配置不在本期。T23 两次远端模型超时后由 Codex 接手集成。复用 T03 的日历查询，统一 T04、T05、T06 的预约状态、记录与事务语义，按 V1 规格补齐可独立运行的前后端。自动生成与接手集成分开记录。


本次复验版 TASK-RUN-0AAFEA66FB0D 关联 FIX-B721A5CA。复用原版 22 个通过节点，由本地受控执行器重做 T23。平台静态预览显示启动提示，实际操作请打开独立服务。若请求超时，先刷新核对记录再操作。
