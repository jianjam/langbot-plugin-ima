"""Tool: list the notebooks (folders) in the user's ima notes."""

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
    format_ms_timestamp,
    note_privacy_extra,
    parse_int,
    parse_str,
    success_result,
    to_int,
)

_FOLDER_TYPE_LABELS = {0: "user", 1: "all", 2: "uncategorized"}


class ImaListNotebooks(Tool):
    async def call(
        self, params: dict[str, Any], session: provider_session.Session, query_id: int
    ) -> str:
        try:
            cursor = parse_str(params, "cursor", default="", max_len=1024)
            limit = parse_int(params, "limit", default=20, minimum=1, maximum=20)
            client = client_from_config(self.get_plugin_config())
            data = await client.list_notebooks(cursor=cursor, limit=limit)
        except Exception as exc:  # noqa: BLE001 - must always return a tool result
            return error_result(exc)

        raw_items = data.get("note_folder_infos")
        if not isinstance(raw_items, list):
            raw_items = []

        notebooks: list[dict[str, Any]] = []
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            folder_id = str(entry.get("folder_id") or "").strip()
            name = str(entry.get("name") or "").strip()
            if not folder_id or not name:
                continue
            item: dict[str, Any] = {"notebook_id": folder_id, "name": name}
            note_number = to_int(entry.get("note_number"), -1)
            if note_number >= 0:
                item["notes"] = note_number
            folder_type = to_int(entry.get("folder_type"), -1)
            label = _FOLDER_TYPE_LABELS.get(folder_type)
            if label:
                item["type"] = label
            updated = format_ms_timestamp(entry.get("modify_time"))
            if updated:
                item["updated"] = updated
            parent = str(entry.get("parent_folder_id") or "").strip()
            if parent:
                item["parent_notebook_id"] = parent
            notebooks.append(item)

        next_cursor = str(data.get("next_cursor") or "").strip()
        has_more = bool(next_cursor) and not bool(data.get("is_end"))
        payload: dict[str, Any] = {"notebooks": notebooks, "has_more": has_more}
        if has_more:
            payload["next_cursor"] = next_cursor
        if not notebooks:
            payload["hint"] = "没有笔记本（或没有更多内容）。"
        payload.update(note_privacy_extra(session))
        return success_result(payload)
