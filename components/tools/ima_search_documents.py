"""Tool: search document titles across one or all ima knowledge bases."""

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


class ImaSearchDocuments(Tool):
    async def call(
        self, params: dict[str, Any], session: provider_session.Session, query_id: int
    ) -> str:
        try:
            query = parse_str(params, "query", required=True, max_len=500)
            kb_ref = parse_str(params, "knowledge_base", default="", max_len=200)
            limit = parse_int(params, "limit", default=10, minimum=1, maximum=20)

            client = client_from_config(self.get_plugin_config())

            if kb_ref:
                kbs = [await client.resolve_kb(kb_ref)]
            else:
                kbs = await client.list_knowledge_bases()
            if not kbs:
                return success_result(
                    {"query": query, "results": [], "hint": "该 ima 账号下没有任何知识库。"}
                )

            results, failed = await client.search_documents(query, kbs, limit=limit)
        except Exception as exc:  # noqa: BLE001 - must always return a tool result
            return error_result(exc)

        payload: dict[str, Any] = {
            "query": query,
            "searched_knowledge_bases": len(kbs),
            "results": results,
        }
        if failed:
            payload["failed_knowledge_bases"] = failed
        if not results:
            payload["hint"] = (
                "没有按标题匹配到文档。ima 的搜索只匹配文档标题/名称，不匹配正文："
                "请尝试更短或更通用的关键词，或中英文互换（如 安装手册 ↔ installation guide），"
                "也可以用 ima_list_documents 浏览知识库目录。"
            )
        return success_result(payload)
