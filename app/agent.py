"""Root ADK Agent and App definition for the Travel Itinerary Planner.

Wires together:
- Multi-agent orchestration (Coordinator -> SequentialAgent -> ParallelAgent + LoopAgent -> HITL -> Formatter)
- Strategic model routing (Gemini 3.8 Flash + Gemini 4 Hydrogen Pro)
- Cross-session memory recall (`PreloadMemoryTool`) + async background consolidation
- Token-based history compaction (`EventsCompactionConfig`) + context caching (`ContextCacheConfig`)
- Human-in-the-Loop resumability (`ResumabilityConfig(is_resumable=True)`)
- Runner-wide plugins: GlobalInstructionPlugin, PiiRedactionPlugin,
  SafetyAndPolicyGuardrailPlugin, MapsCostGuardrailPlugin, ObservabilityPlugin
"""

from __future__ import annotations

from google.adk.agents import Agent
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps import App, ResumabilityConfig
from google.adk.apps.app import EventsCompactionConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.plugins.global_instruction_plugin import GlobalInstructionPlugin
from google.adk.tools.preload_memory_tool import PreloadMemoryTool

from app.config.models import AgentRole, get_model_for_role
from app.memory.async_consolidation import schedule_async_memory_consolidation
from app.observability.logging import configure_structured_logging
from app.observability.plugin import ObservabilityPlugin
from app.observability.tracing import configure_tracing
from app.plugins.maps_cost_guardrail import MapsCostGuardrailPlugin
from app.plugins.pii_plugin import PiiRedactionPlugin
from app.plugins.safety_guardrail import SafetyAndPolicyGuardrailPlugin
from app.prompts.agents import COORDINATOR_INSTRUCTION
from app.prompts.constitution import TRAVEL_PLANNER_CONSTITUTION
from app.sub_agents.planning import create_itinerary_planning_pipeline
from app.tools.trip_profile import capture_traveler_trip_profile

# Initialize structured JSON logging and OpenTelemetry tracing at module load.
configure_structured_logging()
configure_tracing()

root_agent = Agent(
    # Keep in sync with create_params.root_agent_name in agents-cli-manifest.yaml.
    name="travel_planner",
    model=get_model_for_role(AgentRole.COORDINATOR),
    description=(
        "Interactive Travel Concierge Coordinator that gathers trip requirements, "
        "recalls traveler preferences, and orchestrates multi-agent itinerary planning."
    ),
    instruction=COORDINATOR_INSTRUCTION,
    tools=[
        PreloadMemoryTool(),
        capture_traveler_trip_profile,
    ],
    sub_agents=[
        create_itinerary_planning_pipeline(),
    ],
    after_agent_callback=schedule_async_memory_consolidation,
)

app = App(
    name="app",
    root_agent=root_agent,
    resumability_config=ResumabilityConfig(is_resumable=True),
    events_compaction_config=EventsCompactionConfig(
        token_threshold=24000,
        event_retention_size=6,
        summarizer=LlmEventSummarizer(
            llm=get_model_for_role(AgentRole.HISTORY_SUMMARIZER)
        ),
    ),
    context_cache_config=ContextCacheConfig(
        min_tokens=2048,
        ttl_seconds=1800,
        cache_intervals=10,
    ),
    plugins=[
        GlobalInstructionPlugin(global_instruction=TRAVEL_PLANNER_CONSTITUTION),
        PiiRedactionPlugin(),
        SafetyAndPolicyGuardrailPlugin(),
        # Register ObservabilityPlugin before MapsCostGuardrailPlugin so tool_intent
        # and call_id are always captured even when a Maps call is short-circuited
        # by cache hits or quota caps.
        ObservabilityPlugin(),
        MapsCostGuardrailPlugin(),
    ],
)
