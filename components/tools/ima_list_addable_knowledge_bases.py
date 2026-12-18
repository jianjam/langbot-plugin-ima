"""Tool: list the ima knowledge bases the user may add content to (read-only)."""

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


class ImaListAddableKnowledgeBases(Tool):
    async def call(
        self, params: dict[str, Any], session: provider_session.Session, query_id: int
    ) -> str:
        try:
            cursor = parse_str(params, "cursor", default="", max_len=1024)
            limit = parse_int(params, "limit", default=20, minimum=1, maximum=50)
            client = client_from_config(self.get_plugin_config())
            data = await client.list_addable_knowledge_bases(cursor=cursor, limit=limit)
        except Exception as exc:  # noqa: BLE001 - must always return a tool result
            return error_result(exc)

        raw_items = data.get("addable_knowledge_base_list")
        if not isinstance(raw_items, list):
            raw_items = []
        knowledge_bases: list[dict[str, Any]] = []
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            if name:
                knowledge_bases.append({"name": name})

        next_cursor = str(data.get("next_cursor") or "").strip()
        has_more = bool(next_cursor) and not bool(data.get("is_end"))
        payload: dict[str, Any] = {
            "count": len(knowledge_bases),
            "knowledge_bases": knowledge_bases,
            "has_more": has_more,
        }
        if has_more:
            payload["next_cursor"] = next_cursor
        if not knowledge_bases:
            payload["hint"] = "没有可添加内容的知识库（或没有更多内容）。"
        return success_result(payload)
