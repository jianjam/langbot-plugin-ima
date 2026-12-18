"""Tool: search the user's ima notes by title or full text."""

from __future__ import annotations

import os
import sys
from typing import Any

from langbot_plugin.api.definition.components.tool.tool import Tool
from langbot_plugin.api.entities.builtin.provider import session as provider_session

_PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

from ima_tool_support import (  # noqa: E402
    client_from_config,
    error_result,
    fail_result,
    note_privacy_extra,
    parse_int,
    parse_str,
    strip_tags,
    success_result,
    summarize_note_book_info,
    to_int,
)


class ImaSearchNotes(Tool):
    async def call(
        self, params: dict[str, Any], session: provider_session.Session, query_id: int
    ) -> str:
        search_in = parse_str(params, "search_in", default="title", max_len=32).lower()
        if search_in not in ("title", "content"):
            return fail_result("参数 search_in 只能是 title 或 content。")
        try:
            query = parse_str(params, "query", required=True, max_len=300)
            offset = parse_int(params, "offset", default=0, minimum=0)
            limit = parse_int(params, "limit", default=10, minimum=1, maximum=20)
            client = client_from_config(self.get_plugin_config())
            data = await client.search_notes(
                query, search_in=search_in, offset=offset, limit=limit
            )
        except Exception as exc:  # noqa: BLE001 - must always return a tool result
            return error_result(exc)

        raw_items = data.get("search_note_infos")
        if not isinstance(raw_items, list):
            raw_items = []
        notes: list[dict[str, Any]] = []
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            item = summarize_note_book_info(entry.get("note_book_info"))
            if item is None:
                continue
            highlight = entry.get("highlightInfo")
            if isinstance(highlight, dict):
                for value in highlight.values():
                    text = strip_tags(value)
                    if text and text != item.get("title"):
                        item["highlight"] = text[:160]
                        break
            notes.append(item)

        total = to_int(data.get("total_hit_num"), -1)
        is_end = bool(data.get("is_end"))
        payload: dict[str, Any] = {
            "query": query,
            "search_in": search_in,
            "notes": notes,
        }
        if total >= 0:
            payload["total"] = total
        if notes and not is_end:
            payload["has_more"] = True
            payload["next_offset"] = offset + len(notes)
        if not notes:
            payload["hint"] = (
                "没有找到匹配的笔记：可换更短的关键词，或改用 search_in=\"content\" 搜索笔记正文。"
            )
        payload.update(note_privacy_extra(session))
        return success_result(payload)
