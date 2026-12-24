# REQ-V1-001 验收证据

结论：OPEN。仅做静态产物核对；未运行 HTTP 服务、SQLite、浏览器或重启流程，行为结果均为 UNVERIFIED。

## 静态发现
- `src/api/project755990bb.py`：创建账户前校验认证、必填字段、角色、参数及大小写不敏感重复名；失败在 `users.append` 前返回，密码经 PBKDF2 散列，成功响应不含盐和散列。
- `src/mvp-project-a87a2bee/ds-req-v1-004.py` 与 `src/mvp-project-e7744e1e/ds-req-v1-005.py`：存在学生本人归属及非所有者 403 分支，但不构成跨角色全矩阵或服务端复测证据。
- `src/mvp-project-755990bb/ds-req-v1-001.html`：列出四类演示账户并声明撤销会话；实际使用 localStorage/sessionStorage，且所给脚本截断，不能替代 Python HTTP/SQLite 验收。

## 验收状态
- TC-REQ-V1-001-POS：UNVERIFIED。四角色各完成授权操作并重查；停用/改角色后旧会话 401、停用账户登录失败、改角色重登仅具新权限；历史归属与重启一致性。
- TC-REQ-V1-001-NEG：UNVERIFIED。无会话 401；跨角色及他人预约 403 且目标不变；重复或非法账户失败且无部分写入。

阻断：未见集成的 `frontend/index.html`、`backend/app.py`、四角色端到端测试及验收报告，本需求不可关闭。
