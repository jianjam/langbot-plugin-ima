"""Tool: get detailed information about one ima knowledge base."""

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
    parse_str,
    success_result,
)


class ImaGetKnowledgeBase(Tool):
    async def call(
        self, params: dict[str, Any], session: provider_session.Session, query_id: int
    ) -> str:
        try:
            kb_ref = parse_str(params, "knowledge_base", required=True, max_len=200)
            client = client_from_config(self.get_plugin_config())
            kb = await client.resolve_kb(kb_ref)
            infos = await client.get_knowledge_bases([kb.kb_id])
        except Exception as exc:  # noqa: BLE001 - must always return a tool result
            return error_result(exc)

        info = infos.get(kb.kb_id) or {}
        payload: dict[str, Any] = {
            "knowledge_base": kb.name,
            "documents": kb.documents,
        }
        description = str(info.get("description") or kb.description or "").strip()
        if description:
            payload["description"] = description
        questions = info.get("recommended_questions")
        if isinstance(questions, list):
            cleaned = [str(item).strip() for item in questions if str(item).strip()]
            if cleaned:
                payload["recommended_questions"] = cleaned[:10]
        return success_result(payload)
