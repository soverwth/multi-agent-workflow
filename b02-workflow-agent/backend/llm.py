"""OpenAI-compatible large-language-model adapter used by the first stage.

The adapter deliberately speaks the small, widely supported Chat Completions
HTTP contract.  DeepSeek, OpenAI-compatible gateways and local model servers
can therefore be selected with environment variables or the runtime config
endpoint without coupling the workflow controller to one vendor.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from workflow_runtime.canonical import canonical_hash

from .errors import AgentExecutionError


class DeadlineExceeded(Exception):
    """单次模型调用超过了端到端总时长上限。"""


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class LLMConfig:
    """Runtime settings.  The API key is never included in public status."""

    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-chat"
    api_key: str = ""
    timeout_seconds: float = 45.0
    enabled: bool = False
    # 每次调用 max_tokens 的下限。调用方的节点预算通常只够正文；强制思考的模型
    # （如 GLM-5.3-Flash）会把大部分输出 token 花在 reasoning_content 上，
    # 下限太低会截断正文导致 JSON 不完整。
    max_output_tokens: int = 8192
    # 厂商特有的请求体参数（如智谱的 thinking），原样合并进请求。
    extra_body: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "LLMConfig":
        key = os.getenv("SE_WORKFLOW_LLM_API_KEY") or os.getenv("DEEPSEEK_API_KEY") or ""
        raw_timeout = os.getenv("SE_WORKFLOW_LLM_TIMEOUT", "45")
        try:
            timeout = max(5.0, min(float(raw_timeout), 1200.0))
        except ValueError:
            timeout = 45.0
        try:
            max_output = max(256, int(os.getenv("SE_WORKFLOW_LLM_MAX_OUTPUT_TOKENS", "8192")))
        except ValueError:
            max_output = 8192
        extra_body: dict[str, Any] = {}
        raw_extra = os.getenv("SE_WORKFLOW_LLM_EXTRA_BODY", "").strip()
        if raw_extra:
            try:
                parsed = json.loads(raw_extra)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                extra_body = parsed
        return cls(
            base_url=os.getenv("SE_WORKFLOW_LLM_BASE_URL", "https://api.deepseek.com").strip().rstrip("/"),
            model=os.getenv("SE_WORKFLOW_LLM_MODEL", "deepseek-chat").strip() or "deepseek-chat",
            api_key=key.strip(),
            timeout_seconds=timeout,
            enabled=_env_bool("SE_WORKFLOW_LLM_ENABLED", bool(key.strip())),
            max_output_tokens=max_output,
            extra_body=extra_body,
        )

    def public(self) -> dict[str, Any]:
        configured = bool(self.base_url or self.model or self.api_key)
        return {
            "enabled": bool(self.enabled and self.api_key and self.base_url and self.model),
            "provider": "OpenAI-compatible" if configured else "",
            "base_url": self.base_url,
            "model": self.model,
            "key_configured": bool(self.api_key),
            "timeout_seconds": self.timeout_seconds if configured else None,
            "max_output_tokens": self.max_output_tokens if configured else None,
            "extra_body": dict(self.extra_body),
        }


class OpenAICompatibleClient:
    """Small synchronous client for structured JSON generation."""

    def __init__(
        self,
        config: LLMConfig | None = None,
        model_call_recorder: Callable[[dict[str, Any]], Any] | None = None,
    ):
        self.config = config or LLMConfig.from_env()
        self.model_call_recorder = model_call_recorder
        self.on_response_headers: Callable[[dict[str, Any]], None] | None = None

    def set_model_call_recorder(self, recorder: Callable[[dict[str, Any]], Any] | None) -> None:
        """由 E-2 装配持久化钩子，不改变模型客户端的调用签名与返回契约。"""
        self.model_call_recorder = recorder

    @staticmethod
    def _request_with_deadline(
        request: Request, timeout_seconds: float, on_headers: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """在线程中执行请求，主线程最多等待 ``timeout_seconds`` 秒。

        超时后无法真正中止底层 socket，但调用方会被立即释放并得到明确错误；
        残留线程为 daemon，不会阻塞进程退出。
        """
        outcome: dict[str, Any] = {}
        done = threading.Event()

        def run() -> None:
            try:
                with urlopen(request, timeout=timeout_seconds) as response:
                    if on_headers is not None:
                        try:
                            on_headers()
                        except Exception:
                            pass  # 进度通知失败不影响模型响应。
                    outcome["body"] = json.loads(response.read().decode("utf-8"))
            except BaseException as error:  # 把异常原样交给调用线程
                outcome["error"] = error
            finally:
                done.set()

        worker = threading.Thread(target=run, name="llm-request", daemon=True)
        worker.start()
        if not done.wait(timeout_seconds):
            raise DeadlineExceeded(f"request exceeded {timeout_seconds:.0f}s")
        if "error" in outcome:
            raise outcome["error"]
        return outcome["body"]

    def configure(self, **changes: Any) -> LLMConfig:
        allowed = {"base_url", "model", "api_key", "timeout_seconds", "enabled", "max_output_tokens", "extra_body"}
        unknown = set(changes) - allowed
        if unknown:
            raise AgentExecutionError(f"未知模型配置字段: {', '.join(sorted(unknown))}")
        values = dict(changes)
        if "base_url" in values:
            values["base_url"] = str(values["base_url"]).strip().rstrip("/")
        if "model" in values:
            values["model"] = str(values["model"]).strip()
        if "api_key" in values:
            values["api_key"] = str(values["api_key"]).strip()
        if "timeout_seconds" in values:
            values["timeout_seconds"] = max(5.0, min(float(values["timeout_seconds"]), 1200.0))
        if "max_output_tokens" in values:
            values["max_output_tokens"] = max(256, int(values["max_output_tokens"]))
        if "extra_body" in values:
            extra = values["extra_body"]
            if extra is None or extra == "":
                extra = {}
            if isinstance(extra, str):
                try:
                    extra = json.loads(extra)
                except json.JSONDecodeError as error:
                    raise AgentExecutionError("extra_body 必须是 JSON 对象。") from error
            if not isinstance(extra, dict):
                raise AgentExecutionError("extra_body 必须是 JSON 对象。")
            values["extra_body"] = dict(extra)
        updated = replace(self.config, **values)
        if updated.enabled and not (updated.base_url and updated.model and updated.api_key):
            raise AgentExecutionError("启用模型需要填写服务地址、模型名称和访问密钥。")
        self.config = updated
        return self.config

    def enabled(self) -> bool:
        return bool(self.config.enabled and self.config.api_key and self.config.base_url and self.config.model)

    def _record_model_call(
        self,
        *,
        context: dict[str, Any],
        input_hash: str,
        output_hash: str | None,
        usage: dict[str, int] | None,
        started: float,
        status: str,
        error: Exception | None = None,
    ) -> None:
        call = {
            "call_id": f"CALL-{uuid4().hex}",
            "run_id": str(context.get("run_id") or "unknown"),
            "attempt_id": context.get("attempt_id"),
            "node_id": str(context.get("node_id") or context.get("node") or context.get("stage") or "unknown"),
            "role": str(context.get("role") or "unknown"),
            "provider": "OpenAI-compatible",
            "model": self.config.model,
            "input_hash": input_hash,
            "input_snapshot": context.get("input_snapshot") or input_hash,
            "output_hash": output_hash,
            "usage": usage,
            "latency_ms": max(0, round((time.perf_counter() - started) * 1000)),
            "status": status,
            "error_code": type(error).__name__ if error is not None else None,
        }
        recorder = self.model_call_recorder
        if recorder is None:
            try:
                from b03_implementation.observation import record_model_call as recorder  # type: ignore[import-not-found,no-redef]
            except (ImportError, AttributeError):
                # E-2 未合入时只保留埋点钩子；不伪造持久化成功。
                return
        try:
            recorder(call)
        except Exception:
            # 观测存储故障不得改变模型调用的业务返回值或原异常。
            return

    @staticmethod
    def _usage(body: dict[str, Any]) -> dict[str, int] | None:
        usage = body.get("usage")
        if not isinstance(usage, dict):
            return None
        # 统一 OpenAI / 厂商两种字段名；保留 reasoning_tokens 以便观测思考开销。
        details = usage.get("completion_tokens_details") or {}
        if not isinstance(details, dict):
            details = {}
        result = {
            "input_tokens": int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0),
            "output_tokens": int(usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0),
            "reasoning_tokens": int(details.get("reasoning_tokens", 0) or 0),
        }
        return result

    def complete_json(
        self,
        *,
        system: str,
        user: str,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        call_context = context or {}
        input_hash = canonical_hash({"system": system, "user": user})
        try:
            if not self.enabled():
                raise AgentExecutionError("大模型 API 未启用或缺少 API Key。")
            try:
                # 调用方给出的预算只描述"正文需要多少"；强制思考的模型会先消耗大量
                # reasoning token，预算太低会截断正文。因此实际 max_tokens 取
                # 「节点预算」与「配置下限」的较大者，由 max_output_tokens 统一抬高。
                requested = int(call_context.get("max_tokens", 1800))
                max_tokens = max(requested, int(self.config.max_output_tokens))
            except (TypeError, ValueError) as error:
                raise AgentExecutionError("模型调用的 max_tokens 上下文必须是整数。") from error
            payload = {
                "model": self.config.model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "temperature": 0.2,
                "max_tokens": max_tokens,
                "response_format": {"type": "json_object"},
                **self.config.extra_body,
            }
            limit = call_context.get("output_token_limit")
            if limit is not None:
                try:
                    field = "max_completion_tokens" if "max_completion_tokens" in payload else "max_tokens"
                    payload[field] = min(int(payload[field]), int(limit))
                    if payload[field] < 1:
                        raise ValueError("non-positive limit")
                    if field == "max_completion_tokens":
                        payload.pop("max_tokens", None)
                except (TypeError, ValueError) as error:
                    raise AgentExecutionError("模型输出额度必须是正整数。") from error
            request = Request(
                f"{self.config.base_url}/chat/completions",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {self.config.api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                method="POST",
            )
            try:
                # ``urlopen(timeout=)`` 只是 socket 级超时：服务端若持续缓慢地发送数据
                # （思考模型的心跳、慢速流式响应），它永远不会触发。实测整合调用曾挂起
                # 两小时才失败。因此用线程 + join 施加端到端的硬性总时长上限。
                notify = self.on_response_headers
                on_headers = (lambda: notify(call_context)) if notify and call_context.get("runner_progress") else None
                body = self._request_with_deadline(request, self.config.timeout_seconds, on_headers)
            except HTTPError as error:
                detail = error.read().decode("utf-8", errors="replace")[:500]
                raise AgentExecutionError(f"大模型 API 返回 HTTP {error.code}: {detail}") from error
            except (DeadlineExceeded, TimeoutError) as error:
                fault = AgentExecutionError(
                    f"大模型 API 超过 {self.config.timeout_seconds:.0f} 秒未完成。"
                    "请先核对调用记录。单次超时可设置为 5—1200 秒，也可换用更快的模型。"
                )
                fault.send_state = "unknown"
                raise fault from error
            except (URLError, OSError) as error:
                if isinstance(getattr(error, "reason", None), TimeoutError):
                    fault = AgentExecutionError("大模型 API 连接超时，请先核对调用记录。")
                    fault.send_state = "unknown"
                    raise fault from error
                fault=AgentExecutionError(f"大模型 API 连接失败: {error}")
                fault.send_state="unsent" if isinstance(getattr(error,"reason",error),ConnectionRefusedError) else "unknown"
                raise fault from error
            except json.JSONDecodeError as error:
                raise AgentExecutionError("大模型 API 返回的不是合法 JSON。") from error

            try:
                choice = body["choices"][0]
                content = choice["message"]["content"]
                if choice.get("finish_reason") == "length":
                    raise AgentExecutionError(
                        "大模型输出达到 max_tokens 上限，JSON 不完整；请缩小批次或提高输出额度。"
                        f"输出前缀: {str(content)[:300]}"
                    )
            except (KeyError, IndexError, TypeError) as error:
                raise AgentExecutionError("大模型 API 响应缺少 choices[0].message.content。") from error
            if isinstance(content, list):
                content = "".join(str(part.get("text", "")) if isinstance(part, dict) else str(part) for part in content)
            text = str(content).strip()
            if text.startswith("```"):
                text = text.strip("`").removeprefix("json").strip()
            try:
                result = json.loads(text)
            except json.JSONDecodeError as error:
                raise AgentExecutionError(f"大模型输出不是合法 JSON: {text[:300]}") from error
            if not isinstance(result, dict):
                raise AgentExecutionError("大模型输出必须是 JSON 对象。")
            self._record_model_call(
                context=call_context,
                input_hash=input_hash,
                output_hash=canonical_hash(result),
                usage=self._usage(body),
                started=started,
                status="success",
            )
            return result
        except Exception as error:
            message = str(error).lower()
            status = "budget_exhausted" if any(token in message for token in ("budget", "预算", "max_tokens")) else "failed"
            self._record_model_call(
                context=call_context,
                input_hash=input_hash,
                output_hash=None,
                usage=None,
                started=started,
                status=status,
                error=error,
            )
            raise
