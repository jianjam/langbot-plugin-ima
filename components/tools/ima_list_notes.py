"""Tool: list the user's ima notes (all notes or one notebook)."""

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
    success_result,
    summarize_note_book_info,
)

_SORT_TYPES = {
    "updated": 0,
    "modified": 0,
    "modify_time": 0,
    "created": 1,
    "create_time": 1,
    "title": 2,
    "size": 3,
}


class ImaListNotes(Tool):
    async def call(
        self, params: dict[str, Any], session: provider_session.Session, query_id: int
    ) -> str:
        sort_by = parse_str(params, "sort_by", default="updated", max_len=32).lower()
        if sort_by not in _SORT_TYPES:
            return fail_result("参数 sort_by 只能是 updated / created / title / size 之一。")
        try:
            notebook_id = parse_str(params, "notebook_id", default="", max_len=512)
            cursor = parse_str(params, "cursor", default="", max_len=1024)
            limit = parse_int(params, "limit", default=10, minimum=1, maximum=20)
            client = client_from_config(self.get_plugin_config())
            data = await client.list_notes(
                folder_id=notebook_id,
                sort_type=_SORT_TYPES[sort_by],
                cursor=cursor,
                limit=limit,
            )
        except Exception as exc:  # noqa: BLE001 - must always return a tool result
            return error_result(exc)

        raw_items = data.get("note_book_list")
        if not isinstance(raw_items, list):
            raw_items = []
        notes: list[dict[str, Any]] = []
        for entry in raw_items:
            item = summarize_note_book_info(entry)
            if item is not None:
                notes.append(item)

        cursor_out = str(data.get("next_cursor") or data.get("cursor") or "").strip()
        is_end = data.get("is_end")
        has_more = (not bool(is_end)) and bool(cursor_out) and cursor_out != cursor
        payload: dict[str, Any] = {"notes": notes, "has_more": has_more}
        if has_more:
            payload["next_cursor"] = cursor_out
        if not notes:
            payload["hint"] = "没有笔记（或没有更多内容）。"
        payload.update(note_privacy_extra(session))
        return success_result(payload)
