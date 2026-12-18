"""Shared helpers for the IMA Knowledge plugin's tool components."""

from __future__ import annotations

import json
import logging
from typing import Any

try:  # package import (tests) or flat import (plugin runtime)
    from .ima_client import ImaClient, ImaError, get_client
except ImportError:  # pragma: no cover - exercised in the plugin runtime
    from ima_client import ImaClient, ImaError, get_client

logger = logging.getLogger("langbot_plugin.ima_knowledge")


class ParamError(Exception):
    """Raised when the tool parameters sent by the model are invalid."""


def client_from_config(config: dict[str, Any]) -> ImaClient:
    return get_client(config)


def parse_str(
    params: dict[str, Any],
    name: str,
    *,
    required: bool = False,
    default: str = "",
    max_len: int = 4000,
) -> str:
    value = params.get(name) if isinstance(params, dict) else None
    if value is None:
        if required:
            raise ParamError(f"缺少必填参数 {name}")
        return default
    if isinstance(value, bool):
        raise ParamError(f"参数 {name} 必须是字符串")
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        raise ParamError(f"参数 {name} 必须是字符串")
    value = value.strip()
    if not value:
        if required:
            raise ParamError(f"参数 {name} 不能为空")
        return default
    if len(value) > max_len:
        value = value[:max_len]
    return value


def parse_int(
    params: dict[str, Any],
    name: str,
    *,
    default: int,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    value = params.get(name) if isinstance(params, dict) else None
    if value is None:
        return default
    if isinstance(value, bool):
        raise ParamError(f"参数 {name} 必须是整数")
    try:
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return default
        number = int(value)
    except (TypeError, ValueError):
        raise ParamError(f"参数 {name} 必须是整数")
    if minimum is not None and number < minimum:
        number = minimum
    if maximum is not None and number > maximum:
        number = maximum
    return number


def success_result(payload: dict[str, Any]) -> str:
    return json.dumps({"ok": True, **payload}, ensure_ascii=False)


def fail_result(message: str, **extra: Any) -> str:
    return json.dumps({"ok": False, "error": message, **extra}, ensure_ascii=False)


def error_result(exc: Exception) -> str:
    if isinstance(exc, (ParamError, ImaError)):
        return fail_result(str(exc))
    logger.exception("unexpected error in IMA knowledge tool: %s", exc)
    return fail_result(f"内部错误（{type(exc).__name__}）：{exc}")
