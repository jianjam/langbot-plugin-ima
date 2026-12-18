"""Tool: read a knowledge-base document or an ima note (query-focused)."""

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
    parse_int,
    parse_str,
    success_result,
)


class ImaReadDocument(Tool):
    async def call(
        self,
        params: dict[str, Any],
        session: provider_session.Session,
        query_id: int,
        query_uuid: str | None = None,
    ) -> str:
        try:
            media_id = parse_str(params, "media_id", default="", max_len=512)
            note_id = parse_str(params, "note_id", default="", max_len=512)
            if not media_id and not note_id:
                return fail_result(
                    "需要提供 media_id（知识库文档，来自 ima_search_documents / ima_list_documents）"
                    "或 note_id（ima 笔记，来自 ima_search_notes / ima_list_notes）之一。"
                )
            if media_id and note_id:
                return fail_result("media_id 和 note_id 只能传一个。")
            if media_id.startswith("folder_"):
                return fail_result(
                    "该 ID 是文件夹而不是文档；请用 ima_list_documents(folder_id=...) 浏览文件夹里的文件。"
                )
            query = parse_str(params, "query", default="", max_len=500)
            max_chars = parse_int(params, "max_chars", default=6000, minimum=500, maximum=20000)
            offset = parse_int(params, "offset", default=0, minimum=0)

            client = client_from_config(self.get_plugin_config())
            scope_key = query_uuid if isinstance(query_uuid, str) else None
            if note_id:
                result = await client.read_note(
                    note_id,
                    query=query,
                    max_chars=max_chars,
                    offset=offset,
                    scope_key=scope_key,
                )
            else:
                result = await client.read_document(
                    media_id,
                    query=query,
                    max_chars=max_chars,
                    offset=offset,
                    scope_key=scope_key,
                )
        except Exception as exc:  # noqa: BLE001 - must always return a tool result
            return error_result(exc)

        return success_result(result)
