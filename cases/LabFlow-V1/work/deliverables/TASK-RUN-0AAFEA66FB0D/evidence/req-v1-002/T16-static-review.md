# REQ-V1-002 静态验收证据

- 结论：静态部分支持，验收未关闭。未运行 HTTP、浏览器、重启或真实业务交互，相关行为均为 UNVERIFIED。
- 核对产物：`src/mvp-project-b3846266/ds-req-v1-002.py`；本次未修改业务代码。

## TC-REQ-V1-002-POS

- 静态支持：`configure` 限 `lab_admin`，校验名称、启用状态、正整数容量和开放时间；仅收集未来 `approved` 预约，停用、缩时及 `capacity_ok` 冲突均在 `persist` 和内存赋值前抛 409，该路径未见部分写入。
- 静态支持：成功配置同时作为返回值和 `self.labs[lab]`；`calendar`、`request`、`approve` 均读取该配置。按算法推演，8 人获批预约使容量缩至 7 冲突、缩至 8 可维护；9 人 `pending` 不阻塞缩至 8 且仍保留，后续批准会被配置校验拒绝且状态不改。
- 静态边界：该类没有删除方法；停用后新申请由 `validate` 抛 409。

## TC-REQ-V1-002-NEG

- 集成缺口：`approve` 以 `except E:return False` 吞掉容量或停用冲突；本产物不能证明批准操作返回 HTTP 409，需适配层明确映射并回归。
- UNVERIFIED：变更后的真实查询响应、日历/申请/审批端到端联动、409 响应、失败后数据库与历史完全不变、停用后审批的 HTTP 拒绝、重启恢复。`persist` 默认空回调，且未见加载逻辑，不能认定重启持久化通过。
- 处置：上述项目均非 closed，需真实 API/SQLite 测试补足。
