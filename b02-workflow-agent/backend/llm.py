"""OpenAI-compatible large-language-model adapter used by the first stage.

The adapter deliberately speaks the small, widely supported Chat Completions
HTTP contract.  DeepSeek, OpenAI-compatible gateways and local model servers
can therefore be selected with environment variables or the runtime config
endpoint without coupling the workflow controller to one vendor.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from workflow_runtime.canonical import canonical_hash
from workflow_runtime.agent_output import OutputCompatibilityError, parse_output, schema_for

from .errors import AgentExecutionError, ModelOutputError, ModelOutputTruncated, ModelRequestTimeout
from .errors import ModelAPIError
from .llm_journal import journaled_request
from .llm_transport import classify
from .model_output import generation_payload, open_json_prefix, output_parameters, output_profile, recover_json_output

DEFAULT_TIMEOUT_SECONDS = 75.0
QWEN_FLASH_MODEL = "qwen3.8-flash"
QWEN_NON_THINKING_MODELS = ("qwen3.8-flash", "qwen3.7-flash")
logger = logging.getLogger(__name__)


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
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    enabled: bool = False
    max_output_tokens: int | None = None
    output_token_limit: int | None = None
    output_token_parameter: str | None = None
    max_continuations: int = 4

    def __post_init__(self):
        for name in ("max_output_tokens", "output_token_limit"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or not 1 <= value <= 1048576):
                raise AgentExecutionError(f"{name} 必须为 1–1048576 的整数或 null。")
        if self.output_token_parameter not in (None, "max_tokens", "max_completion_tokens"):
            raise AgentExecutionError("output_token_parameter 必须为 max_tokens、max_completion_tokens 或 null。")
        if type(self.max_continuations) is not int or not 0 <= self.max_continuations <= 16:
            raise AgentExecutionError("max_continuations 必须为 0–16 的整数。")
        if self.max_output_tokens and self.max_output_tokens > (self.output_token_limit or output_profile(self).limit):
            raise AgentExecutionError("默认输出额度不能超过当前模型输出上限。")

    @classmethod
    def from_env(cls) -> "LLMConfig":
        key = os.getenv("SE_WORKFLOW_LLM_API_KEY") or os.getenv("DEEPSEEK_API_KEY") or ""
        raw_timeout = os.getenv("SE_WORKFLOW_LLM_TIMEOUT", str(DEFAULT_TIMEOUT_SECONDS))
        try:
            timeout = max(5.0, min(float(raw_timeout), 180.0))
        except ValueError:
            timeout = DEFAULT_TIMEOUT_SECONDS
        return cls(
            base_url=os.getenv("SE_WORKFLOW_LLM_BASE_URL", "https://api.deepseek.com").strip().rstrip("/"),
            model=os.getenv("SE_WORKFLOW_LLM_MODEL", "deepseek-chat").strip() or "deepseek-chat",
            api_key=key.strip(),
            timeout_seconds=timeout,
            enabled=_env_bool("SE_WORKFLOW_LLM_ENABLED", bool(key.strip())),
            max_output_tokens=int(os.environ["SE_WORKFLOW_LLM_MAX_OUTPUT_TOKENS"]) if os.getenv("SE_WORKFLOW_LLM_MAX_OUTPUT_TOKENS") else None,
        )

    def public(self) -> dict[str, Any]:
        profile = output_profile(self)
        parameters = output_parameters(self, {})
        return {
            "enabled": bool(self.enabled and self.api_key),
            "provider": "OpenAI-compatible",
            "base_url": self.base_url,
            "model": self.model,
            "key_configured": bool(self.api_key),
            "timeout_seconds": self.timeout_seconds,
            "max_output_tokens": self.max_output_tokens,
            "effective_max_output_tokens": parameters.get("max_tokens", parameters.get("max_completion_tokens")),
            "output_token_limit": self.output_token_limit,
            "effective_output_token_limit": self.output_token_limit or profile.limit,
            "output_token_parameter": self.output_token_parameter,
            "effective_output_token_parameter": self.output_token_parameter or profile.parameter,
            "output_profile": profile.name,
            "max_continuations": self.max_continuations,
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
        self.request_journal = None

    def set_model_call_recorder(self, recorder: Callable[[dict[str, Any]], Any] | None) -> None:
        """由 E-2 装配持久化钩子，不改变模型客户端的调用签名与返回契约。"""
        self.model_call_recorder = recorder

    def configure(self, **changes: Any) -> LLMConfig:
        allowed = {"base_url", "model", "api_key", "timeout_seconds", "enabled",
                   "max_output_tokens", "output_token_limit", "output_token_parameter", "max_continuations"}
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
            values["timeout_seconds"] = max(5.0, min(float(values["timeout_seconds"]), 180.0))
        switched = any(key in values and values[key] != getattr(self.config, key) for key in ("model", "base_url"))
        if switched:
            for key in ("max_output_tokens", "output_token_limit", "output_token_parameter"):
                values.setdefault(key, None)
        self.config = replace(self.config, **values)
        return self.config

    def enabled(self) -> bool:
        return bool(self.config.enabled and self.config.api_key and self.config.base_url and self.config.model)

    def snapshot(self):
        client = type(self)(config=self.config, model_call_recorder=self.model_call_recorder)
        client.request_journal = self.request_journal
        return client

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
        return {
            "input_tokens": int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0),
            "output_tokens": int(usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0),
        }

    @staticmethod
    def _read_response(request: Request, timeout: float, context: dict[str, Any]) -> bytes:
        max_attempts = 2
        api_key = request.get_header("Authorization", "").removeprefix("Bearer ")
        for attempt in range(1, max_attempts + 1):
            phase = "connection_or_headers"
            attempt_start = time.perf_counter()
            try:
                with urlopen(request, timeout=timeout) as response:
                    phase = "response_body"
                    return response.read()
            except (TimeoutError, URLError, OSError) as error:
                reason = error.reason if isinstance(error, URLError) else error
                logger.warning("model_transport_error run_id=%s node_id=%s phase=%s attempt=%s kind=%s elapsed_ms=%s",
                               context.get("run_id"), context.get("node_id"), phase, attempt, type(reason).__name__,
                               round((time.perf_counter() - attempt_start) * 1000))
                if not isinstance(reason, TimeoutError):
                    failure = classify(error, phase=phase, api_key=api_key)
                    if failure.safe_retry and attempt < max_attempts:
                        time.sleep(1)
                        continue
                    raise failure from error
                raise ModelRequestTimeout(attempts=attempt, timeout_seconds=timeout, phase=phase) from error

    @recover_json_output
    @journaled_request
    def complete_json(
        self,
        *,
        system: str,
        user: str,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        call_context = context or {}
        config = self.config
        input_hash = canonical_hash({"system": system, "user": user})
        try:
            if not self.enabled():
                raise AgentExecutionError("大模型 API 未启用或缺少 API Key。")
            payload = generation_payload(config, system, user, call_context)
            request = Request(
                f"{config.base_url}/chat/completions",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {config.api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                method="POST",
            )
            try:
                body = json.loads(self._read_response(request, config.timeout_seconds, call_context).decode("utf-8"))
            except HTTPError as error:
                raise classify(error, api_key=config.api_key) from error
            except (URLError, TimeoutError, OSError) as error:
                raise classify(error, api_key=config.api_key) from error
            except json.JSONDecodeError as error:
                raise AgentExecutionError("大模型 API 返回的不是合法 JSON。") from error

            try:
                choice = body["choices"][0]
                content = choice["message"]["content"]
            except (KeyError, IndexError, TypeError) as error:
                raise AgentExecutionError("大模型 API 响应缺少 choices[0].message.content。") from error
            if not isinstance(content, str):
                raise ModelOutputError("模型 message.content 必须是字符串。")
            finish = choice.get("finish_reason")
            if finish not in (None, "stop", "length"):
                raise ModelOutputError(f"模型结束原因 {finish!r}，输出未完整完成。")
            if call_context.get("_raw_json_chunk"):
                self._record_model_call(context=call_context, input_hash=input_hash, output_hash=None,
                                        usage=self._usage(body), started=started, status="output_fragment")
                return {"content": content, "finish_reason": finish}
            if finish == "length" or open_json_prefix(content):
                raise ModelOutputTruncated(content, finish or "incomplete_json")
            try:
                request_data = json.loads(user)
            except (json.JSONDecodeError, TypeError):
                request_data = {}
            name = schema_for(call_context, request_data)
            try:
                result = parse_output(content, text_field="reply" if name == "roundtable" else "proposal" if name == "proposal" else None,
                                      code_field="content" if name == "code_file" else "code" if name == "code" else None,
                                      file_path=request_data.get("file"))
            except OutputCompatibilityError as error:
                raise ModelOutputError(f"大模型输出不是合法 JSON 或兼容结构：{error}") from error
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

    @recover_json_output
    @journaled_request
    def complete_json_stream(
        self, *, system: str, user: str, context: dict[str, Any] | None = None,
        on_event: Callable[[dict], None] | None = None,
    ) -> dict:
        """One bounded SSE request. The caller owns retries for its current code batch."""
        context = context or {}
        started = time.perf_counter()
        config = self.config
        input_hash = canonical_hash({"system": system, "user": user})
        phase = "connection_or_headers"
        fragments, data = [], []
        usage, finish = None, None
        chunks, size = 0, 0
        first_content_ms = None
        idle_timeout, total_timeout = 25.0, 120.0

        def emit(event: dict) -> None:
            if on_event:
                on_event({**event, "elapsed_ms": round((time.perf_counter() - started) * 1000)})

        def accept_event(value: str) -> bool:
            nonlocal chunks, usage, finish, first_content_ms, size
            if value == "[DONE]":
                emit({"event": "done", "finish_reason": finish, "chunks": chunks})
                return True
            try:
                event = json.loads(value)
            except json.JSONDecodeError as error:
                raise ModelOutputError("SSE data 块不是合法 JSON。") from error
            if event.get("error"):
                raise AgentExecutionError(f"SSE 服务端错误：{str(event['error']).replace(config.api_key, '[已隐藏]')}")
            usage = self._usage(event) or usage
            for choice in event.get("choices", []):
                if choice.get("index", 0) != 0:
                    continue
                delta = choice.get("delta") or {}
                content = delta.get("content")
                if content:
                    if not isinstance(content, str):
                        raise ModelOutputError("SSE delta.content 必须是字符串。")
                    if first_content_ms is None:
                        first_content_ms = round((time.perf_counter() - started) * 1000)
                    fragments.append(content)
                    chunks += 1
                    size += len(content.encode("utf-8"))
                    if size > 524288:
                        raise ModelOutputError("SSE 生成内容超过单批字节上限。")
                    emit({"event": "delta", "content": content})
                finish = choice.get("finish_reason") or finish
            return False

        try:
            if not self.enabled():
                raise AgentExecutionError("流式生成需要已启用的真实模型与 API Key。")
            payload = {**generation_payload(config, system, user, context),
                       "stream": True, "stream_options": {"include_usage": True}}
            request = Request(
                f"{config.base_url}/chat/completions", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Authorization": f"Bearer {config.api_key}", "Content-Type": "application/json",
                         "Accept": "text/event-stream"}, method="POST",
            )
            emit({"event": "request", "model": config.model,
                  "max_tokens": payload.get("max_tokens", payload.get("max_completion_tokens")),
                  "output_token_parameter": config.output_token_parameter or output_profile(config).parameter,
                  "enable_thinking": payload.get("enable_thinking"), "idle_timeout_seconds": idle_timeout,
                  "total_timeout_seconds": total_timeout})
            try:
                response = urlopen(request, timeout=idle_timeout)
            except URLError as error:
                response = open_direct_after_proxy_refusal(request, idle_timeout, error)
            with response:
                phase = "stream_body"
                if "text/event-stream" not in response.headers.get("Content-Type", ""):
                    raise ModelOutputError("流式 API 响应 Content-Type 不是 text/event-stream。")
                emit({"event": "headers", "request_id": response.headers.get("x-request-id")})
                done = False
                while not done:
                    if time.perf_counter() - started > total_timeout:
                        raise TimeoutError("SSE 单批请求超过总时限")
                    raw = response.readline(65537)
                    if len(raw) > 65536:
                        raise ModelOutputError("SSE 数据行超过字节上限。")
                    if not raw:
                        if data:
                            done = accept_event("\n".join(data))
                        break
                    line = raw.decode("utf-8").rstrip("\r\n")
                    if not line:
                        if data:
                            done = accept_event("\n".join(data))
                            data = []
                    elif line.startswith("data:"):
                        data.append(line[5:].removeprefix(" "))
                if not done:
                    raise ModelAPIError("STREAM_INTERRUPTED", "SSE 连接提前结束，缺少 [DONE]，当前批次结果未确认。", phase="stream_body", delivery="unknown")
            content = "".join(fragments)
            if context.get("_raw_json_chunk") and finish in ("stop", "length"):
                self._record_model_call(context=context, input_hash=input_hash, output_hash=None,
                                        usage=usage, started=started, status="output_fragment")
                return {"content": content, "finish_reason": finish}
            if finish == "length" or finish == "stop" and open_json_prefix(content):
                raise ModelOutputTruncated(content, finish)
            if finish != "stop":
                raise ModelOutputError(f"SSE 结束原因 {finish!r}，当前批次输出未完整完成。")
            try:
                request_data = json.loads(user)
            except (json.JSONDecodeError, TypeError):
                request_data = {}
            try:
                name = schema_for(context, request_data)
                result = parse_output("".join(fragments), code_field="content" if name == "code_file" else None,
                                      file_path=request_data.get("file"))
            except OutputCompatibilityError as error:
                raise ModelOutputError(f"SSE 拼接内容不是完整 JSON 或兼容结构：{error}") from error
            emit({"event": "success", "chunks": chunks, "first_content_ms": first_content_ms, "usage": usage})
            logger.info("model_stream_success run_id=%s node_id=%s batch=%s chunks=%s first_content_ms=%s elapsed_ms=%s",
                        context.get("run_id"), context.get("node_id"), context.get("batch"), chunks, first_content_ms,
                        round((time.perf_counter() - started) * 1000))
            self._record_model_call(context=context, input_hash=input_hash, output_hash=canonical_hash(result),
                                    usage=usage, started=started, status="success")
            return result
        except Exception as error:
            if isinstance(error, HTTPError):
                error = classify(error, phase=phase, api_key=config.api_key)
            elif isinstance(error, (TimeoutError, URLError, OSError)):
                error = classify(error, phase=phase)
            if getattr(error, "delivery", None) == "unknown" and fragments:
                error.partial_content = "".join(fragments)
            emit({"event": "failed", "phase": phase, "chunks": chunks, "message": str(error)})
            logger.warning("model_stream_failed run_id=%s node_id=%s batch=%s phase=%s chunks=%s error=%s",
                           context.get("run_id"), context.get("node_id"), context.get("batch"), phase, chunks, error)
            self._record_model_call(context=context, input_hash=input_hash, output_hash=None, usage=usage,
                                    started=started, status="failed", error=error)
            raise error
