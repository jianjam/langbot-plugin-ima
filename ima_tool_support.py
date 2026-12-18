"""Shared helpers for the IMA Knowledge plugin's tool components."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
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


# ---------------------------------------------------------------------------
# Helpers shared by the notes / knowledge-base info tools
# ---------------------------------------------------------------------------
_CST = timezone(timedelta(hours=8))
_HTML_TAG_RE = re.compile(r"</?[^>]+>")


def to_int(value: Any, default: int = -1) -> int:
    """Best-effort int conversion (rejects booleans)."""
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def strip_tags(value: Any) -> str:
    """Remove simple HTML tags (e.g. ``<em>`` highlights from ima search)."""
    return _HTML_TAG_RE.sub("", str(value or "")).strip()


def format_ms_timestamp(value: Any) -> str:
    """Format an ima Unix timestamp as ``YYYY-MM-DD HH:MM`` in UTC+8."""
    number = to_int(value, 0)
    if number <= 0:
        return ""
    if number < 100_000_000_000:  # tolerate second-precision timestamps
        number *= 1000
    try:
        return datetime.fromtimestamp(number / 1000.0, tz=_CST).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return ""


def summarize_note_book_info(info: Any, *, max_summary: int = 200) -> dict[str, Any] | None:
    """Normalize one ``NoteBookInfo`` object from ima's note APIs."""
    if not isinstance(info, dict):
        return None
    note_id = str(info.get("note_id") or info.get("doc_id") or "").strip()
    if not note_id:
        return None
    item: dict[str, Any] = {
        "note_id": note_id,
        "title": str(info.get("title") or "").strip(),
    }
    summary = strip_tags(info.get("summary"))
    if summary:
        item["summary"] = summary if len(summary) <= max_summary else summary[:max_summary] + "…"
    ext = info.get("note_ext_info") if isinstance(info.get("note_ext_info"), dict) else {}
    folder_name = str(ext.get("folder_name") or "").strip()
    if folder_name:
        item["notebook"] = folder_name
    folder_id = str(ext.get("folder_id") or "").strip()
    if folder_id:
        item["notebook_id"] = folder_id
    updated = format_ms_timestamp(info.get("modify_time"))
    if updated:
        item["updated"] = updated
    created = format_ms_timestamp(info.get("create_time"))
    if created:
        item["created"] = created
    return item


def is_group_chat(session: Any) -> bool:
    launcher = getattr(session, "launcher_type", None)
    value = getattr(launcher, "value", launcher)
    return str(value).strip().lower() == "group"


def note_privacy_extra(session: Any) -> dict[str, str]:
    """Extra result field telling the model to protect note privacy in group chats."""
    if is_group_chat(session):
        return {
            "privacy_hint": (
                "当前是群聊：笔记内容属于用户隐私，只可展示标题和摘要，禁止在回复中展示笔记正文。"
            )
        }
    return {}
