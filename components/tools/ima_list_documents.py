"""Tool: browse files/folders inside one ima knowledge base."""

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
    parse_int,
    parse_str,
    success_result,
)
from text_extract import media_type_label  # noqa: E402

_FOLDER_MEDIA_TYPE = 99


def _as_int(value: Any, default: int = -1) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


class ImaListDocuments(Tool):
    async def call(
        self, params: dict[str, Any], session: provider_session.Session, query_id: int
    ) -> str:
        try:
            kb_ref = parse_str(params, "knowledge_base", required=True, max_len=200)
            folder_id = parse_str(params, "folder_id", default="", max_len=512)
            cursor = parse_str(params, "cursor", default="", max_len=1024)
            limit = parse_int(params, "limit", default=20, minimum=1, maximum=50)

            client = client_from_config(self.get_plugin_config())
            kb = await client.resolve_kb(kb_ref)
            data = await client.list_documents(
                kb.kb_id, folder_id=folder_id or None, cursor=cursor, limit=limit
            )
        except Exception as exc:  # noqa: BLE001 - must always return a tool result
            return error_result(exc)

        raw_items = data.get("knowledge_list")
        if not isinstance(raw_items, list):
            raw_items = []

        items: list[dict[str, Any]] = []
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            media_id = str(entry.get("media_id") or "").strip()
            title = str(entry.get("title") or entry.get("name") or "").strip()
            media_type = _as_int(entry.get("media_type"), -1)

            is_folder = (
                media_type == _FOLDER_MEDIA_TYPE
                or bool(entry.get("folder_id"))
                or media_id.startswith("folder_")
            )
            if is_folder:
                folder_id_value = str(entry.get("folder_id") or media_id).strip()
                item: dict[str, Any] = {
                    "kind": "folder",
                    "name": title,
                    "folder_id": folder_id_value,
                }
                file_number = _as_int(entry.get("file_number"), -1)
                folder_number = _as_int(entry.get("folder_number"), -1)
                if file_number >= 0:
                    item["files"] = file_number
                if folder_number >= 0:
                    item["folders"] = folder_number
                items.append(item)
                continue

            if not media_id:
                continue
            item = {
                "kind": "file",
                "title": title,
                "media_id": media_id,
                "media_type": media_type,
            }
            label = media_type_label(media_type)
            if label:
                item["type"] = label
            items.append(item)

        path: list[str] = []
        for crumb in data.get("current_path") or []:
            if isinstance(crumb, dict):
                name = str(crumb.get("name") or crumb.get("title") or "").strip()
                if name:
                    path.append(name)

        next_cursor = str(data.get("next_cursor") or "")
        has_more = bool(next_cursor) and not bool(data.get("is_end"))

        payload: dict[str, Any] = {
            "knowledge_base": kb.name,
            "path": path or [kb.name],
            "items": items,
            "has_more": has_more,
            "is_end": not has_more,
        }
        if has_more:
            payload["next_cursor"] = next_cursor
        if not items:
            payload["hint"] = "该目录为空或没有更多内容。"
        return success_result(payload)
