# 联调回归与缺陷登记

版本：PLAN-labflow-web-v1-v2-v3-71d56eaa-v1.0；输入快照：48e3efa08c9ed1938d6bc3d0205b3ca81a1b13df99c7be4f8910599b21375a73。仅核对该快照声明的同一组产物；candidate_base_commit 为 null。

结论：OPEN。未启动 HTTP、SQLite 或浏览器，未执行并发、重启及真实业务交互；TC-REG-LABFLOW-WEB-V1-V2-V3-71D56EAA、TC-FLOW-01 均为 UNVERIFIED，验收不关闭。

## 静态发现
- `src/api/projecta87a2bee.py` 从会话 actor 写入学生身份；`src/mvp-project-a87a2bee/ds-req-v1-004.py` 含未认证、越权、参数及冲突分支，并使用事务与回滚。
- `src/mvp-project-93c5a914/ds-req-v1-006.py` 提供审批；`src/mvp-project-8069dc05/ds-req-v1-003.py` 仅把 approved 计入占用；`src/mvp-project-e7744e1e/ds-req-v1-005.py` 在取消已批准预约时删除 occupancy。分片静态存在不等于链路贯通。
- 各分片混用 users 列表、浏览器存储及 bookings/reservations/operations 等不同结构；未见共享持久化和统一服务装配。HTML 所给脚本还截断，不能作为可运行前端证据。
- `src/mvp-project-7d66fdc5/ds-req-v1-007.py` 的报告依赖实际 rows，且 release_approved 固定为 False；当前没有运行记录。

## 阻断缺陷
- DEF-INT-01：OPEN/BLOCKING。未见统一 frontend/backend 入口及共享数据模型，登录、申请、审批、日历、取消无法据此组成可复测系统。
- DEF-INT-02：OPEN/BLOCKING。缺少规定正反用例、失败后无部分写入、持久化重查及重启恢复的运行证据。

## 用例登记
- TC-REG-LABFLOW-WEB-V1-V2-V3-71D56EAA：UNVERIFIED；版本引用已静态固定，全部规定行为与阻断关闭条件均未实测。
- TC-FLOW-01：UNVERIFIED；仅见学生本人申请、审批、占用及取消的分片实现，未执行端到端流程，也未验证越权后目标不变。