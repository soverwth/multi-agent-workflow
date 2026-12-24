# REQ-V1-003 静态证据

范围：仅 V1。本轮未启动服务、数据库或浏览器，动态结果均为 **UNVERIFIED**，不据此关闭需求或缺陷。

## 静态依据
- 待审批、批准、取消与驳回：`src/api/project8069dc05.py` 创建 `pending`；`src/mvp-project-8069dc05/ds-req-v1-003.py` 仅将 `approved` 纳入占用并计算 busy/free；`src/mvp-project-e7744e1e/ds-req-v1-005.py` 取消已批准记录时删除对应 occupancy；`src/mvp-project-93c5a914/ds-req-v1-006.py` 含批准、驳回分支。创建后重查、批准后重查及取消后释放的完整链路均 UNVERIFIED。
- 区间与异常：日历以 `a < qe and b > qs` 判断重叠，审批查询使用严格不等号，符合左闭右开及首尾相邻不冲突的静态条件。日历具有非法日期、时间、开放时间外及异常输入的 422 分支；全部异常组合、真实 HTTP 状态和数据库记录数不变均 UNVERIFIED。
- 开放时间维护：`src/mvp-project-b3846266/ds-req-v1-002.py` 在持久化前检查已批准预约冲突，成功路径保存并更新配置；日历读取实验室开放时间。维护后重查、失败后的配置与日历不变均 UNVERIFIED。

## 集成风险
候选产物分别采用内存 store 和不同 SQLite 表、字段，未看到统一后端接线。跨模块状态迁移、配置一致性、真实持久化及端到端日历结果不能由本次静态核对确认。
