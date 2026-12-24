# REQ-V1-006 静态证据

范围：仅核对候选源码，未启动服务；真实 HTTP、线程并发及重启行为均为 UNVERIFIED，不据此判定验收通过。

## TC-REQ-V1-006-POS
- `src/api/project93c5a914.py` 校验教师会话、预约编号、布尔决定及驳回原因，再调用 `service.decide`，成功响应含预约与历史。
- `src/mvp-project-93c5a914/ds-req-v1-006.py` 在 `BEGIN IMMEDIATE` 后复查 pending，并校验实验室启用、容量、开放时间和已批准时段重叠；批准写 approved，驳回写 rejected，原因及 actor_id 追加至 approval_history。日历仅取 approved，端点相接不满足重叠条件。重新查询后的状态、历史、审批人与日历联动为 UNVERIFIED。

## TC-REQ-V1-006-NEG
- 静态分支覆盖空原因 422、非 pending（含重复审批、已取消或已驳回）409；约束变化及重叠均抛 409，异常执行 rollback。容量缩至 8 后，9 人预约会在写入前被容量校验拒绝。
- 写事务与 pending 条件更新为冲突审批串行化提供基础，但真实 HTTP 并发最多一笔成功、失败后历史不增且无占用、10→8 场景无部分写入、重启后状态与冲突结果一致，均 UNVERIFIED。
- 集成缺口：API 适配器未显式把领域异常映射为 403/404/409；未提供本操作的完整路由、建表与演示数据，无法静态确认端到端状态码和重启持久化。

结论：STATIC_REVIEW_ONLY；RELEASE_NOT_APPROVED。