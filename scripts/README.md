# 维护工具

从项目根目录运行 python scripts/check_docs.py。工具只读取文件，检查维护入口中的本地 Markdown 链接以及目录和文件是否存在，不访问网络、不修改文件。

检查范围包括根 README、贡献和安全说明、新增的使用维护指南，以及 assets、scripts 的说明。历史报告和深层契约不在该检查范围内，避免把当时环境路径误当作当前入口。

运行时与模块测试入口见 [测试指南](../docs/TESTING.md)。

目录审计：从根目录运行 `python scripts/audit_repository.py`，只读扫描当前源码与文档，输出 JSON；重定向至 audit-artifacts 保存。模块 data 下重复验证记录只报告，不删除。扫描范围与限制见 [目录规范](../docs/FILE_ORGANIZATION.md)。
