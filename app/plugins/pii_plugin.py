"""ADK BasePlugin that actively scrubs PII before persistence into session/memory."""

from __future__ import annotations

from typing import Any

from google.adk.agents.invocation_context import InvocationContext
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from app.observability.pii import PiiRedactionService, get_pii_redactor


class PiiRedactionPlugin(BasePlugin):
    """Scrubs sensitive PII from user messages and tool outputs across all agents."""

    def __init__(self, redactor: PiiRedactionService | None = None) -> None:
        super().__init__(name="pii_redaction_plugin")
        self._redactor = redactor or get_pii_redactor()

    async def on_user_message_callback(
        self,
        *,
        invocation_context: InvocationContext,
        user_message: types.Content,
    ) -> types.Content | None:
        if not user_message or not user_message.parts:
            return None

        changed = False
        new_parts: list[types.Part] = []
        for part in user_message.parts:
            text = getattr(part, "text", None)
            if text is not None:
                scrubbed = self._redactor.redact_text(text)
                if scrubbed != text:
                    changed = True
                new_parts.append(types.Part.from_text(text=scrubbed))
            else:
                new_parts.append(part)

        if changed:
            return types.Content(role=user_message.role or "user", parts=new_parts)
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        if not isinstance(result, dict):
            return None
        scrubbed = self._redactor.redact_payload(result)
        return scrubbed if scrubbed != result else None
