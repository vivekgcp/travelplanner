"""ADK ObservabilityPlugin capturing Intent vs. Outcome and OpenTelemetry spans.

Attaches once at the ADK App/Runner level to observe every agent and tool call:
- `before_tool_callback` logs structured INTENT (tool, sanitized args, agent, call_id)
  and starts an OpenTelemetry span.
- `after_tool_callback` logs structured OUTCOME (status, latency_ms, result summary)
  and closes the span.
- `on_tool_error_callback` logs structured ERROR OUTCOME and marks the span as errored.
- `before_agent_callback` / `after_agent_callback` trace multi-agent delegation flow.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from app.observability.logging import get_logger
from app.observability.pii import get_pii_redactor
from app.observability.tracing import get_tracer


class ObservabilityPlugin(BasePlugin):
    """Runner-wide ADK plugin for structured Intent vs. Outcome logging & OTel tracing."""

    def __init__(self) -> None:
        super().__init__(name="observability_plugin")
        self._logger = get_logger("observability_plugin")
        self._tracer = get_tracer("travel_planner.plugin")
        self._redactor = get_pii_redactor()
        # Track active tool call metadata keyed by (invocation_id, tool_name) stack
        self._active_tool_calls: dict[str, list[dict[str, Any]]] = {}
        self._active_agent_spans: dict[str, list[tuple[Any, Any, float]]] = {}

    def _call_stack_key(self, tool_context: ToolContext, tool_name: str) -> str:
        inv_id = getattr(tool_context, "invocation_id", "unknown")
        return f"{inv_id}:{tool_name}"

    async def before_agent_callback(
        self, *, agent: Any, callback_context: CallbackContext
    ) -> Any:
        agent_name = getattr(agent, "name", "unknown_agent")
        inv_id = getattr(callback_context, "invocation_id", "unknown")
        span = self._tracer.start_span(
            f"agent.{agent_name}",
            attributes={
                "adk.agent.name": agent_name,
                "adk.invocation_id": str(inv_id),
            },
        )
        token = otel_context.attach(trace.set_span_in_context(span))
        self._active_agent_spans.setdefault(f"{inv_id}:{agent_name}", []).append(
            (span, token, time.perf_counter())
        )
        self._logger.info(
            "agent_intent",
            event_type="agent_intent",
            agent_name=agent_name,
            invocation_id=str(inv_id),
        )
        return None

    async def after_agent_callback(
        self, *, agent: Any, callback_context: CallbackContext
    ) -> Any:
        agent_name = getattr(agent, "name", "unknown_agent")
        inv_id = getattr(callback_context, "invocation_id", "unknown")
        key = f"{inv_id}:{agent_name}"
        stack = self._active_agent_spans.get(key, [])
        latency_ms = 0.0
        span = None
        token = None
        if stack:
            span, token, started = stack.pop()
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            span.set_attribute("adk.latency_ms", latency_ms)
        self._logger.info(
            "agent_outcome",
            event_type="agent_outcome",
            agent_name=agent_name,
            invocation_id=str(inv_id),
            latency_ms=latency_ms,
        )
        if span is not None:
            span.end()
        if token is not None:
            try:
                otel_context.detach(token)
            except Exception:
                pass
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        call_id = uuid.uuid4().hex[:12]
        sanitized_args = self._redactor.redact_payload(tool_args)

        span = self._tracer.start_span(
            f"tool.{tool_name}",
            attributes={
                "adk.tool.name": tool_name,
                "adk.agent.name": str(agent_name),
                "adk.call_id": call_id,
            },
        )
        token = otel_context.attach(trace.set_span_in_context(span))
        stack_key = self._call_stack_key(tool_context, tool_name)
        self._active_tool_calls.setdefault(stack_key, []).append(
            {
                "call_id": call_id,
                "started": time.perf_counter(),
                "span": span,
                "token": token,
            }
        )

        self._logger.info(
            "tool_intent",
            event_type="tool_intent",
            call_id=call_id,
            agent_name=str(agent_name),
            tool_name=tool_name,
            intended_args=sanitized_args,
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        stack_key = self._call_stack_key(tool_context, tool_name)
        stack = self._active_tool_calls.get(stack_key, [])

        call_id = "unknown"
        latency_ms = 0.0
        span = None
        token = None
        if stack:
            entry = stack.pop()
            call_id = entry["call_id"]
            latency_ms = round((time.perf_counter() - entry["started"]) * 1000, 2)
            span = entry["span"]
            token = entry.get("token")

        outcome_status = (
            result.get("status", "success") if isinstance(result, dict) else "success"
        )
        error_code = result.get("error_code") if isinstance(result, dict) else None
        cache_hit = bool(result.get("cache_hit", False)) if isinstance(result, dict) else False

        if span is not None:
            span.set_attribute("adk.outcome.status", str(outcome_status))
            span.set_attribute("adk.latency_ms", latency_ms)
            span.set_attribute("adk.cache_hit", cache_hit)
            if outcome_status == "error":
                span.set_status(Status(StatusCode.ERROR, str(error_code or "tool_error")))

        self._logger.info(
            "tool_outcome",
            event_type="tool_outcome",
            call_id=call_id,
            agent_name=str(agent_name),
            tool_name=tool_name,
            outcome_status=outcome_status,
            error_code=error_code,
            cache_hit=cache_hit,
            latency_ms=latency_ms,
        )
        if span is not None:
            span.end()
        if token is not None:
            try:
                otel_context.detach(token)
            except Exception:
                pass
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        agent_name = getattr(tool_context, "agent_name", "unknown_agent")
        stack_key = self._call_stack_key(tool_context, tool_name)
        stack = self._active_tool_calls.get(stack_key, [])

        call_id = "unknown"
        latency_ms = 0.0
        span = None
        token = None
        if stack:
            entry = stack.pop()
            call_id = entry["call_id"]
            latency_ms = round((time.perf_counter() - entry["started"]) * 1000, 2)
            span = entry["span"]
            token = entry.get("token")
            span.record_exception(error)
            span.set_status(Status(StatusCode.ERROR, str(error)))

        self._logger.error(
            "tool_error_outcome",
            event_type="tool_error_outcome",
            call_id=call_id,
            agent_name=str(agent_name),
            tool_name=tool_name,
            error_type=type(error).__name__,
            error_message=self._redactor.redact_text(str(error)),
            latency_ms=latency_ms,
        )
        if span is not None:
            span.end()
        if token is not None:
            try:
                otel_context.detach(token)
            except Exception:
                pass
        return None
