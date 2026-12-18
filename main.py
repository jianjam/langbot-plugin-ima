"""IMA Knowledge — LangBot plugin entry point.

Registers the plugin with LangBot's plugin runtime. All tools live in
``components/tools/`` and are discovered automatically from ``manifest.yaml``.
"""

from __future__ import annotations

import logging
import os
import sys

from langbot_plugin.api.definition.plugin import BasePlugin

_PLUGIN_ROOT = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

logger = logging.getLogger("langbot_plugin.ima_knowledge")


class ImaKnowledge(BasePlugin):
    """LangBot plugin that connects Tencent ima knowledge bases as agent tools."""

    async def initialize(self) -> None:
        logger.info("IMA Knowledge plugin initialized")

    async def on_installation_revoked(self, binding) -> None:
        # Release pooled HTTP clients and caches held in this process.
        from ima_client import close_clients

        await close_clients()
