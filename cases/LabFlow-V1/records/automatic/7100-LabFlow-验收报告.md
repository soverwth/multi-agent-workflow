# 测试与验收报告

TASK-RUN-171C46B0D62A · runner · 复测通过

交付版本 940a011086dfd8366991f9cdf20153ca55fcb791af43875e8a9cd9323638c6e1

签名核验通过的节点数 1

## 需求复测

### REQ-V1-001 · 本地账户与四角色权限 · pass
自动核验　独立测试覆盖全部验收条件，已通过 LF01

- REQ-V1-001 · LF01 · pass · backend/app.py · 验收条件 [1, 2, 3, 4, 5]
  预期 GET /api/bookings 未登录 401，越权取消 403，重复账户 409、非法参数 422 后账户不变，旧会话撤销。 POST /api/users 200 后重启回读角色、会话和历史。
  实际 独立容器中的断言全部通过。 HTTP 实测 GET /api/bookings 200，GET /api/bookings 401，GET /api/health 200，GET /api/labs 200，GET /api/me 200，GET /api/me 401，GET /api/users 200，POST /api/bookings/1/approve 200，POST /api/bookings/1/approve 403，POST /api/bookings/1/cancel 403，POST /api/bookings 200，POST /api/bookings 403，POST /api/labs 200，POST /api/labs 403，POST /api/login 200，POST /api/login 401，POST /api/users 200，POST /api/users 403，POST /api/users 409，POST /api/users 422

### REQ-V1-002 · 实验室与开放信息维护 · pass
自动核验　独立测试覆盖全部验收条件，已通过 LF02

- REQ-V1-002 · LF02 · pass · backend/app.py · 验收条件 [1, 2, 3, 4, 5]
  预期 POST /api/labs 缩容冲突 409 后数据不变，缩至已批准人数成功，超容量待审批保留且批准 409。 DELETE /api/labs 返回 404、405 或 501，界面没有删除入口。停用后新申请与审批均返回 409 ，重启后回读配置和存量记录不变。
  实际 独立容器中的断言全部通过。 HTTP 实测 DELETE /api/labs/1 501，DELETE /api/labs 501，GET /api/bookings 200，GET /api/calendar 200，GET /api/health 200，GET /api/labs 200，POST /api/bookings/1/approve 200，POST /api/bookings/2/approve 200，POST /api/bookings/2/cancel 200，POST /api/bookings/3/approve 409，POST /api/bookings 200，POST /api/bookings 409，POST /api/bookings 422，POST /api/labs 200，POST /api/labs 409，POST /api/login 200

### REQ-V1-003 · 服务端空闲时段日历 · pass
自动核验　独立测试覆盖全部验收条件，已通过 LF03

- REQ-V1-003 · LF03 · pass · backend/app.py · 验收条件 [1, 2, 3, 4]
  预期 GET /api/calendar 验证待审批、批准占用、取消释放、驳回、相邻边界、开放时间更新和异常 422 后预约不变。 GET /api/calendar 200 ，回读空闲与占用，非法请求不改变预约。
  实际 独立容器中的断言全部通过。 HTTP 实测 GET /api/bookings 200，GET /api/calendar 200，GET /api/calendar 422，GET /api/health 200，GET /api/labs 200，POST /api/bookings/1/approve 200，POST /api/bookings/1/cancel 200，POST /api/bookings/2/reject 200，POST /api/bookings 200，POST /api/labs 200，POST /api/labs 409，POST /api/login 200

### REQ-V1-004 · 学生本人预约申请 · pass
自动核验　独立测试覆盖全部验收条件，已通过 LF04、LF04-owner

- REQ-V1-004 · LF04 · pass · backend/app.py · 验收条件 [1, 2, 3, 4, 5]
  预期 POST /api/bookings 非法参数 422，同人并发仅一笔成功，重叠 409，取消和驳回后可重提。 创建 200 后回读人数与历史。
  实际 独立容器中的断言全部通过。 HTTP 实测 GET /api/bookings 200，GET /api/health 200，GET /api/labs 200，POST /api/bookings/1/approve 200，POST /api/bookings/1/cancel 200，POST /api/bookings/3/cancel 200，POST /api/bookings/4/cancel 200，POST /api/bookings/5/reject 200，POST /api/bookings 200，POST /api/bookings 409，POST /api/bookings 422，POST /api/login 200
- REQ-V1-004 · LF04-owner · pass · backend/app.py · 验收条件 [6]
  预期 POST /api/bookings 未登录返回 401，教师及学生指定其他 student_id 代预约返回 403，重启后记录和历史保持不变。
  实际 独立容器中的断言全部通过。 HTTP 实测 GET /api/bookings 200，GET /api/health 200，GET /api/labs 200，GET /api/users 200，POST /api/bookings 200，POST /api/bookings 401，POST /api/bookings 403，POST /api/login 200

### REQ-V1-005 · 学生本人取消预约 · pass
自动核验　独立测试覆盖全部验收条件，已通过 LF05

- REQ-V1-005 · LF05 · pass · backend/app.py · 验收条件 [1, 2, 3, 4]
  预期 POST /api/bookings/{id}/cancel 校验本人取消、单次历史、日历释放、越权 403 和重复取消 409。 取消 200 后重启回读状态和历史。
  实际 独立容器中的断言全部通过。 HTTP 实测 GET /api/bookings 200，GET /api/calendar 200，GET /api/health 200，GET /api/labs 200，POST /api/bookings/1/approve 409，POST /api/bookings/1/cancel 200，POST /api/bookings/1/cancel 403，POST /api/bookings/1/cancel 409，POST /api/bookings/2/approve 200，POST /api/bookings/2/approve 409，POST /api/bookings/2/cancel 200，POST /api/bookings/2/cancel 403，POST /api/bookings/2/cancel 409，POST /api/bookings/3/approve 409，POST /api/bookings/3/cancel 403，POST /api/bookings/3/cancel 409，POST /api/bookings/3/reject 200，POST /api/bookings/4/cancel 409，POST /api/bookings/5/cancel 200，POST /api/bookings/5/cancel 409，POST /api/bookings/6/approve 200，POST /api/bookings/6/cancel 200，POST /api/bookings 200，POST /api/login 200

### REQ-V1-006 · 教师统一审批与历史追溯 · pass
自动核验　独立测试覆盖全部验收条件，已通过 LF06

- REQ-V1-006 · LF06 · pass · backend/app.py · 验收条件 [1, 2, 3, 4, 5, 6]
  预期 POST /api/bookings/{id}/approve 验证容量冲突和并发互斥 409、驳回原因、审批历史、重启后占用一致。 同意 200 后重启回读审批、原因和占用。
  实际 独立容器中的断言全部通过。 HTTP 实测 GET /api/bookings 200，GET /api/calendar 200，GET /api/health 200，GET /api/labs 200，POST /api/bookings/1/approve 409，POST /api/bookings/1/cancel 200，POST /api/bookings/2/approve 409，POST /api/bookings/2/reject 200，POST /api/bookings/2/reject 422，POST /api/bookings/3/approve 200，POST /api/bookings/3/approve 409，POST /api/bookings/4/approve 409，POST /api/bookings 200，POST /api/labs 200，POST /api/login 200

### REQ-V1-007 · 异常处理、并发与重启一致性 · pass
自动核验　独立测试覆盖全部验收条件，已通过 LF07、LF07-race、LF07-ui、LF07-trace

- REQ-V1-007 · LF07 · pass · backend/app.py · 验收条件 [1, 3]
  预期 POST /api/bookings 验证 401、403、422、409 后数据不变，重启后冲突和已注销会话仍被拒绝。
  实际 独立容器中的断言全部通过。 HTTP 实测 GET /api/bookings 200，GET /api/calendar 200，GET /api/health 200，GET /api/labs 200，GET /api/me 401，GET /api/users 200，POST /api/bookings/1/approve 200，POST /api/bookings 200，POST /api/bookings 401，POST /api/bookings 403，POST /api/bookings 409，POST /api/bookings 422，POST /api/login 200，POST /api/logout 200
- REQ-V1-007 · LF07-race · pass · backend/app.py · 验收条件 [2]
  预期 POST /api/bookings 及审批、取消双请求仅一次 200 ，其余 409 。POST /api/labs 与批准并发时只有一个事务生效，重启后回读记录、历史和占用。
  实际 独立容器中的断言全部通过。 HTTP 实测 GET /api/bookings 200，GET /api/calendar 200，GET /api/health 200，GET /api/labs 200，POST /api/bookings/1/approve 200，POST /api/bookings/1/approve 409，POST /api/bookings/1/cancel 200，POST /api/bookings/1/cancel 409，POST /api/bookings/2/approve 409，POST /api/bookings 200，POST /api/bookings 409，POST /api/labs 200，POST /api/login 200
- REQ-V1-007 · LF07-ui · pass · frontend/index.html · 验收条件 [4]
  预期 浏览器提交账户、实验室、预约、审批、驳回、取消请求，只有收到真实 200 后才显示成功并可回读，重复 POST /api/bookings 409 不显示成功。
  实际 浏览器实测登录、账户、实验室、申请、审批、驳回与取消，成功提示与 API 回读一致，冲突未误报成功。
- REQ-V1-007 · LF07-trace · pass · 验收/测试报告.md · 验收条件 [5]
  预期 验收报告逐项映射需求、用例、HTTP 请求、状态码和持久化复查。无执行证据的检查保留待验证。
  实际 已核对 7 项需求和 10 个用例的请求、状态码与数据复查记录。
- FIX-A6E9059CEC · REQ-V1-004 · ['T23'] · LF04-owner 复测通过，目标文件已更新，关联需求已自动核验。

## 页面检查

## 任务与质量门
- T01 · SUCCEEDED · 未评审 · 实现 DS-REQ-V1-001（mvp/project-755990bb）：系统管理员提交唯一用户名、账户角色和启用状态等账户信息，服务端校验后持久化账户并返回真实创建结果。 用户使用本地账户登录，服务端验证账户状态和凭据后建立会话；用户使用会话访问本人工作台及授权接口。 学生仅提交、查看和取消本人预约，教师执行审批
- T02 · SUCCEEDED · 未评审 · 实现 DS-REQ-V1-002（mvp/project-b3846266）：实验室管理员选择目标实验室，提交名称、启用状态、每日开放时间和容量等配置。 服务端校验输入，并检查变更是否导致任一未来已批准预约超出开放时间、超过新容量或受到停用影响。 无冲突时，服务端在一个持久化操作中保存完整配置并返回成功；重新查询实验室
- T03 · SUCCEEDED · 未评审 · 实现 DS-REQ-V1-003（mvp/project-8069dc05）：用户选择实验室和日期或时段并发起查询，服务端校验参数及实验室当前配置。 服务端读取当前开放时间及已批准预约，按左闭右开区间计算占用和空闲结果。 接口返回日历数据，前端据此展示；待审批不显示为已占用，已批准占用，已驳回和已取消不占用。 预约批准
- T04 · SUCCEEDED · 未评审 · 实现 DS-REQ-V1-004（mvp/project-a87a2bee）：学生从工作台选择实验室和起止时间，提交使用人数等申请信息；人数缺省为 1。 服务端校验操作者只能为本人申请，并验证实验室启用状态、时间合法性、完全落入开放时间以及人数为正整数且不超过当前容量。 服务端在 SQLite 写事务内查询该学生对该实
- T05 · SUCCEEDED · 未评审 · 实现 DS-REQ-V1-005（mvp/project-e7744e1e）：学生从本人预约记录中选择目标预约并提交取消。 服务端核验预约归属、当前状态和开始时间，在事务内执行带状态条件的更新。 更新成功时，预约统一转为已取消并只追加一条取消历史；原已批准预约在同一事务中失去占用，原待审批预约本无占用。 接口返回真实取
- T06 · SUCCEEDED · 未评审 · 实现 DS-REQ-V1-006（mvp/project-93c5a914）：教师查询待审批列表并打开预约详情，选择同意或驳回；同意时原因可为空，驳回时必须填写原因。 执行同意时，服务端在 SQLite 写事务内重查预约仍为待审批、实验室仍启用、时段仍完全落入当前开放时间、人数不超过当前容量，并检查是否与已批准预约重叠
- T07 · SUCCEEDED · 未评审 · 实现 DS-REQ-V1-007（mvp/project-7d66fdc5）：验收人员通过真实 HTTP 请求执行正常、异常、越权、重复和并发场景，记录接口响应及对应测试名称。 每个失败请求后，通过 API 或数据库重新查询相关配置、预约数量、状态和历史，确认没有部分写入。 并发场景使用线程同步制造真实竞争，不只调用后
- T08 · SUCCEEDED · 未评审 · 实现契约操作 project755990bb（POST /api/project-755990bb/op-req-v1-001，认证=True）
- T09 · SUCCEEDED · 未评审 · 实现契约操作 projectB3846266（POST /api/project-b3846266/op-req-v1-002，认证=True）
- T10 · SUCCEEDED · 未评审 · 实现契约操作 project8069dc05（POST /api/project-8069dc05/op-req-v1-003，认证=True）
- T11 · SUCCEEDED · 未评审 · 实现契约操作 projectA87a2bee（POST /api/project-a87a2bee/op-req-v1-004，认证=True）
- T12 · SUCCEEDED · 未评审 · 实现契约操作 projectE7744e1e（DELETE /api/project-e7744e1e/op-req-v1-005，认证=True）
- T13 · SUCCEEDED · 未评审 · 实现契约操作 project93c5a914（POST /api/project-93c5a914/op-req-v1-006，认证=True）
- T14 · SUCCEEDED · 未评审 · 实现契约操作 project7d66fdc5（POST /api/project-7d66fdc5/op-req-v1-007，认证=True）
- T15 · SUCCEEDED · 未评审 · 验收需求 REQ-V1-001：本地账户与四角色权限
- T16 · SUCCEEDED · 未评审 · 验收需求 REQ-V1-002：实验室与开放信息维护
- T17 · SUCCEEDED · 未评审 · 验收需求 REQ-V1-003：服务端空闲时段日历
- T18 · SUCCEEDED · 未评审 · 验收需求 REQ-V1-004：学生本人预约申请
- T19 · SUCCEEDED · 未评审 · 验收需求 REQ-V1-005：学生本人取消预约
- T20 · SUCCEEDED · 未评审 · 验收需求 REQ-V1-006：教师统一审批与历史追溯
- T21 · SUCCEEDED · 未评审 · 验收需求 REQ-V1-007：异常处理、并发与重启一致性
- T22 · SUCCEEDED · 未评审 · 执行联调回归并登记缺陷
- T23 · SUCCEEDED · ACCEPT · 交付完整前后端 Web 项目并验证真实接口与持久化，汇总运行说明与需求追溯表

## 测试用例
- T23 · TC-DELIVERY-01 · PASS
- T23 · TC-FULL-STACK-01 · PASS
- T23 · TC-WEB-PREVIEW-01 · PASS
