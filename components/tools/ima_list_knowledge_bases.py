"""Tool: list the knowledge bases available to the configured ima credential."""

from __future__ import annotations

import os
import sys
from typing import Any

from langbot_plugin.api.definition.components.tool.tool import Tool
from langbot_plugin.api.entities.builtin.provider import session as provider_session

_PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

from ima_tool_support import client_from_config, error_result, success_result  # noqa: E402


class ImaListKnowledgeBases(Tool):
    async def call(
        self, params: dict[str, Any], session: provider_session.Session, query_id: int
    ) -> str:
        try:
            client = client_from_config(self.get_plugin_config())
            kbs = await client.list_knowledge_bases()
        except Exception as exc:  # noqa: BLE001 - must always return a tool result
            return error_result(exc)

        items: list[dict[str, Any]] = []
        for kb in kbs:
            item: dict[str, Any] = {"name": kb.name, "documents": kb.documents}
            if kb.description:
                item["description"] = kb.description
            items.append(item)
        return success_result({"count": len(items), "knowledge_bases": items})
