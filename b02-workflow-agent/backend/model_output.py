"""Per-model Chat Completions parameters and bounded JSON continuation."""
from dataclasses import dataclass
from functools import wraps
import json
import time
from urllib.parse import urlparse
from workflow_runtime.canonical import canonical_hash
from workflow_runtime.agent_output import adapt_output, DECODER, OutputCompatibilityError
from .errors import AgentExecutionError, ModelOutputError, ModelOutputTruncated


@dataclass(frozen=True)
class OutputProfile:
    name: str
    default_tokens: int
    limit: int
    parameter: str = "max_tokens"
    temperature: bool = True
    thinking_switch: bool = False


def output_profile(config):
    model = config.model.lower()
    host = urlparse(config.base_url).hostname or ""
    alibaba = host.endswith((".aliyuncs.com", ".aliyun.com"))
    if model.startswith(("gpt-5", "gpt-6")):
        return OutputProfile("openai-reasoning", 16384, 128000, "max_completion_tokens", False)
    if model.startswith(("o1", "o3", "o4")):
        return OutputProfile("openai-o-series", 16384, 100000, "max_completion_tokens", False)
    if model.startswith(("qwen3.7", "qwen3.8", "qwen4")):
        default = 16384 if model.startswith(("qwen3.8", "qwen4")) else 8192
        return OutputProfile("qwen-long", default, 131072, "max_completion_tokens", True, True)
    if model.startswith(("qwen3.5", "qwen3.6")):
        return OutputProfile("qwen", 8192, 65536, "max_completion_tokens", True, True)
    if model.startswith("qwen"):
        return OutputProfile("qwen-compatible", 8192, 8192, thinking_switch=model.startswith("qwen3"))
    if model.startswith(("deepseek-v4", "deepseek-flash")):
        if alibaba:
            return OutputProfile("dashscope-deepseek-v4", 16384, 393216, "max_completion_tokens", True, True)
        return OutputProfile("deepseek-v4", 16384, 393216)
    if model.startswith("deepseek"):
        return OutputProfile("deepseek-compatible", 8192, 8192)
    return OutputProfile("openai-compatible", 8192, 8192)


def output_parameters(config, context):
    profile = output_profile(config)
    limit = config.output_token_limit or profile.limit
    preferred = config.max_output_tokens or profile.default_tokens
    hint = context.get("max_tokens", preferred)
    if type(hint) is not int or hint < 1:
        raise AgentExecutionError("模型调用的 max_tokens 必须为正整数。")
    budget = min(max(hint, preferred), limit)
    parameter = config.output_token_parameter or profile.parameter
    result = {parameter: budget}
    if profile.temperature:
        result["temperature"] = 0.2
    if profile.thinking_switch:
        result["enable_thinking"] = False
    return result


def generation_payload(config, system, user, context):
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    prefix = context.get("_json_prefix")
    if prefix is not None:
        messages += [{"role": "assistant", "content": prefix}, {
            "role": "user",
            "content": "Continue the interrupted JSON exactly after the final character. Return only the remaining raw suffix. "
                       "Preserve all existing characters, fields and array items. Do not repeat the prefix or add fences.",
        }]
    payload = {"model": config.model, "messages": messages, **output_parameters(config, context)}
    if prefix is None:
        payload["response_format"] = {"type": "json_object"}
    return payload


def open_json_prefix(text):
    """Recognize an unfinished JSON container without inventing closing text."""
    if not text.lstrip().startswith(("{", "[")):
        return False
    stack, quoted, escaped = [], False, False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "{[":
            stack.append(char)
        elif char in "}]":
            if not stack or stack.pop() != ("{" if char == "}" else "["):
                return False
    return bool(stack or quoted)


def recover_json_output(method):
    @wraps(method)
    def call(self, *, system, user, context=None, **kwargs):
        started = time.perf_counter()
        # One logical generation uses one immutable model configuration, even
        # when another request switches the shared client's selected model.
        client = self.snapshot()
        context = dict(context or {})
        context["_output_policy"] = "model-output.v2"
        context["_output_settings"] = {
            "max_output_tokens": client.config.max_output_tokens, "output_token_limit": client.config.output_token_limit,
            "output_token_parameter": client.config.output_token_parameter,
        }
        try:
            return method(client, system=system, user=user, context=context, **kwargs)
        except ModelOutputTruncated as error:
            prefix = error.content
            failure = error
        for index in range(client.config.max_continuations):
            if not prefix or len(prefix.encode("utf-8")) > 524288:
                break
            continuation = {**context, "_json_prefix": prefix, "_raw_json_chunk": True, "continuation_index": index + 1}
            piece = method(client, system=system, user=user, context=continuation, **kwargs)
            text = piece["content"]
            if not text or text.startswith(prefix):
                raise ModelOutputTruncated(prefix, "continuation_no_progress")
            prefix += text
            if len(prefix.encode("utf-8")) > 524288:
                raise ModelOutputTruncated(prefix, "merged_byte_limit")
            if piece["finish_reason"] == "length" or open_json_prefix(prefix):
                failure = ModelOutputTruncated(prefix, piece["finish_reason"] or "incomplete_json")
                continue
            try:
                result = DECODER.decode(prefix)
                if not isinstance(result, dict):
                    raise OutputCompatibilityError("合并结果必须为 JSON 对象")
            except (json.JSONDecodeError, OutputCompatibilityError) as error:
                raise ModelOutputError(f"续写合并后 JSON 完整性校验失败：{error}") from error
            try:
                request = json.loads(user)
                request = request if isinstance(request, dict) else {}
            except (json.JSONDecodeError, TypeError):
                request = {}
            try:
                result = adapt_output(result, context=context, request=request)
            except OutputCompatibilityError as error:
                raise ModelOutputError(f"续写合并后 Schema 校验失败：{error}") from error
            if kwargs.get("on_event"):
                kwargs["on_event"]({"event": "success", "continuations": index + 1, "bytes": len(prefix.encode("utf-8"))})
            client._record_model_call(context=context, input_hash=canonical_hash({"system": system, "user": user}),
                                      output_hash=canonical_hash(result), usage=None, started=started, status="success")
            return result
        raise ModelOutputTruncated(prefix, f"continuation_limit:{failure.finish_reason}") from failure
    return call
