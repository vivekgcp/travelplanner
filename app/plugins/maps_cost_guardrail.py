"""Maps MCP cost-protection guardrail plugin (rate limiter + session response cache).

Prevents runaway agent tool loops from exhausting Google Maps Platform free-tier
allowances (Essentials: 10k/mo, Pro: 5k/mo) by enforcing:
1. Per-session and per-turn call caps on all Google Maps MCP tools.
2. In-session deterministic caching keyed by `(tool_name, canonical_args)` so
   duplicate geospatial lookups cost zero API calls.
3. Guided error returns (`MAPS_QUOTA_CAP_REACHED`) when a ceiling is hit so the
   LLM gracefully synthesizes from already-gathered data instead of looping.
"""

from __future__ import annotations

import json
from typing import Any

from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

from app.config.settings import AppSettings, get_settings
from app.observability.logging import get_logger
from app.tools.errors import make_tool_error

# Tool name prefixes/identifiers associated with Google Maps MCP / mock Maps tools.
_MAPS_TOOL_KEYWORDS = (
    "maps",
    "search_places",
    "search_along_route",
    "compute_routes",
    "lookup_weather",
    "resolve_maps_urls",
    "resolve_names",
    "geocode",
    "place_details",
    "distance_matrix",
)


def _is_maps_tool(tool_name: str) -> bool:
    lowered = tool_name.lower()
    return any(keyword in lowered for keyword in _MAPS_TOOL_KEYWORDS)


def _make_cache_key(tool_name: str, tool_args: dict[str, Any]) -> str:
    canonical = json.dumps(tool_args, sort_keys=True, default=str)
    return f"{tool_name}:{canonical}"


class MapsCostGuardrailPlugin(BasePlugin):
    """ADK BasePlugin enforcing strict cost ceilings and caching on Maps MCP calls."""

    def __init__(self, settings: AppSettings | None = None) -> None:
        super().__init__(name="maps_cost_guardrail")
        self._settings = settings or get_settings()
        self._logger = get_logger("maps_cost_guardrail")

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        tool_name = getattr(tool, "name", str(tool))
        if not _is_maps_tool(tool_name):
            return None

        state = tool_context.state
        cache: dict[str, Any] = state.get("temp:maps_cache", {})
        cache_key = _make_cache_key(tool_name, tool_args)

        # 1. Serve identical queries from in-session cache at zero API cost.
        if cache_key in cache:
            self._logger.info(
                "maps_mcp_cache_hit",
                event_type="maps_cache_hit",
                tool_name=tool_name,
            )
            cached = dict(cache[cache_key]) if isinstance(cache[cache_key], dict) else {"result": cache[cache_key]}
            cached["cache_hit"] = True
            return cached

        # 2. Enforce hard per-session and per-turn ceilings.
        session_calls = int(state.get("maps_mcp_session_calls", 0))
        inv_id = str(getattr(tool_context, "invocation_id", "turn"))
        turn_key = f"temp:maps_turn_calls_{inv_id}"
        turn_calls = int(state.get(turn_key, 0))

        if session_calls >= self._settings.maps_max_calls_per_session:
            self._logger.warning(
                "maps_mcp_session_cap_reached",
                event_type="maps_quota_guardrail",
                tool_name=tool_name,
                session_calls=session_calls,
                limit=self._settings.maps_max_calls_per_session,
            )
            return make_tool_error(
                error_code="MAPS_SESSION_QUOTA_CAP_REACHED",
                message=(
                    f"Reached the per-session Google Maps MCP safety cap "
                    f"({self._settings.maps_max_calls_per_session} calls)."
                ),
                recovery_instructions=(
                    "Do NOT retry Maps MCP calls in this session. Synthesize the "
                    "itinerary using the places, opening hours, and distances already "
                    "gathered in session state, or use WebGroundingSearchAgent for "
                    "non-Maps factual verification."
                ),
                suggested_next_step="Proceed to itinerary synthesis with collected candidates.",
                details={
                    "session_calls": session_calls,
                    "max_calls_per_session": self._settings.maps_max_calls_per_session,
                },
            )

        if turn_calls >= self._settings.maps_max_calls_per_turn:
            self._logger.warning(
                "maps_mcp_turn_cap_reached",
                event_type="maps_quota_guardrail",
                tool_name=tool_name,
                turn_calls=turn_calls,
                limit=self._settings.maps_max_calls_per_turn,
            )
            return make_tool_error(
                error_code="MAPS_TURN_QUOTA_CAP_REACHED",
                message=(
                    f"Reached the per-turn Google Maps MCP safety cap "
                    f"({self._settings.maps_max_calls_per_turn} calls)."
                ),
                recovery_instructions=(
                    "Stop issuing additional Maps MCP calls on this turn and summarize "
                    "the venues and distances already retrieved."
                ),
                suggested_next_step="Return gathered candidates to the pipeline.",
                details={
                    "turn_calls": turn_calls,
                    "max_calls_per_turn": self._settings.maps_max_calls_per_turn,
                },
            )

        # Increment counters before allowing the call through.
        state["maps_mcp_session_calls"] = session_calls + 1
        state[turn_key] = turn_calls + 1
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
        if not _is_maps_tool(tool_name):
            return None
        if isinstance(result, dict) and result.get("status") == "error":
            return None

        cache: dict[str, Any] = dict(tool_context.state.get("temp:maps_cache", {}))
        cache[_make_cache_key(tool_name, tool_args)] = result
        tool_context.state["temp:maps_cache"] = cache
        return None
