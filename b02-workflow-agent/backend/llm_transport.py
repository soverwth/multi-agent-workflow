"""Classify transport failures before deciding whether a send can be retried."""
import errno
import ssl
import socket
from urllib.error import HTTPError, URLError
from .errors import ModelAPIError


def classify(error, *, phase="connection_or_headers", api_key=""):
    if isinstance(error, ModelAPIError):
        return error
    reason = error.reason if isinstance(error, URLError) else error
    number = getattr(reason, "winerror", None) or getattr(reason, "errno", None)
    if isinstance(error, HTTPError):
        detail = error.read(800).decode("utf-8", errors="replace").replace(api_key, "[已隐藏]") if api_key else error.read(800).decode("utf-8", errors="replace")
        status = error.code
        error.close()
        quota = any(word in detail.lower() for word in ("quota", "insufficient", "arrear", "余额", "额度"))
        code = "AUTHENTICATION" if status in (401, 403) else "QUOTA" if quota else "RATE_LIMIT" if status == 429 else "PROVIDER_UNAVAILABLE" if status >= 500 else "REQUEST_INVALID"
        return ModelAPIError(code, f"模型 API HTTP {status}（{code}）：{detail}",
                             phase=phase, delivery="rejected", safe_retry=code in ("RATE_LIMIT", "PROVIDER_UNAVAILABLE"))
    if isinstance(reason, ConnectionRefusedError) or number in (10061, errno.ECONNREFUSED):
        return ModelAPIError("CONNECTION_REFUSED", "模型连接被拒绝（WinError 10061/ECONNREFUSED），请检查服务或本机代理监听。",
                             phase=phase, delivery="not_sent", safe_retry=True)
    if isinstance(reason, TimeoutError):
        return ModelAPIError("READ_TIMEOUT", f"模型请求在 {phase} 阶段超时，服务端执行结果未确认。",
                             phase=phase, delivery="unknown")
    if isinstance(reason, socket.gaierror):
        return ModelAPIError("DNS_RESOLUTION", "模型域名解析失败，请检查 API 地址及 DNS。", delivery="not_sent")
    code = "TLS_ERROR" if isinstance(reason, ssl.SSLError) else "CONNECTION_INTERRUPTED"
    return ModelAPIError(code, f"模型连接异常（{code}，{phase}）：{str(reason).replace(api_key, chr(91)+chr(24050)+chr(38544)+chr(34255)+chr(93)) if api_key else reason}", phase=phase, delivery="unknown")
