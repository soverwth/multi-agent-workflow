from __future__ import annotations


class WorkflowError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class InvalidTransition(WorkflowError):
    pass


class AgentExecutionError(WorkflowError):
    pass


class ModelAPIError(AgentExecutionError):
    def __init__(self, code, message, *, phase="connection_or_headers", delivery="unknown", safe_retry=False):
        self.code, self.phase, self.delivery, self.safe_retry = code, phase, delivery, safe_retry
        super().__init__(message)

    def public(self):
        return {key: getattr(self, key) for key in ("code", "phase", "delivery", "safe_retry")}


class ModelOutputError(AgentExecutionError):
    pass


class ModelOutputTruncated(ModelOutputError):
    def __init__(self, content: str, finish_reason: str = "length"):
        self.content = content
        self.finish_reason = finish_reason
        super().__init__(f"大模型输出达到 max_tokens 上限或中途截断，JSON 不完整；恢复状态 {finish_reason}，已保存 {len(content)} 字符。")


class ModelRequestTimeout(AgentExecutionError):
    def __init__(self, *, attempts: int, timeout_seconds: float, phase: str):
        self.attempts = attempts
        self.timeout_seconds = timeout_seconds
        self.phase = phase
        self.delivery, self.safe_retry = "unknown", False
        description = "读取响应正文" if phase == "response_body" else "连接或等待响应头"
        super().__init__(f"大模型 API {description}超时。单次超时设置 {timeout_seconds:g} 秒，已尝试 {attempts} 次。")


class RevisionConflict(WorkflowError):
    """计划级 CAS 冲突：响应体形状由 docs/contracts/api-error.schema.json 约定。"""

    def __init__(self, message: str, current_revision: int):
        super().__init__(message, 409)
        self.current_revision = current_revision
        self.error_body = {
            "code": "REVISION_CONFLICT",
            "message": message,
            "current_revision": current_revision,
        }


class PlanValidationError(WorkflowError):
    """PATCH 的计划内容未通过 B01/B06 校验。"""

    def __init__(self, message: str, findings: list[str] | None = None):
        super().__init__(message, 422)
        self.error_body = {
            "code": "VALIDATION_FAILED",
            "message": message,
            "details": {"findings": findings or []},
        }
