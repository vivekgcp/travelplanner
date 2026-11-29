"""Parallel destination research sub-agents (Google Maps MCP + Google Search)."""

from __future__ import annotations

from google.adk.agents import Agent, ParallelAgent
from google.adk.tools import google_search
from google.adk.tools.agent_tool import AgentTool

from app.config.models import AgentRole, get_model_for_role
from app.prompts.agents import (
    ATTRACTIONS_RESEARCHER_INSTRUCTION,
    DINING_RESEARCHER_INSTRUCTION,
    WEB_SEARCH_INSTRUCTION,
)
from app.tools.maps_mcp import build_maps_tools


def create_web_search_agent() -> Agent:
    """Create isolated google_search grounding agent (wrapped via AgentTool).

    Isolating `google_search` in its own sub-agent preserves Automatic Function
    Calling (AFC) for Maps MCP and custom FunctionTools on parent agents.
    """
    return Agent(
        name="web_grounding_search_agent",
        model=get_model_for_role(AgentRole.WEB_SEARCH),
        description=(
            "Searches the live web via Google Search to verify attraction opening "
            "hours, holiday closures, ticket prices, accessibility, and dietary reviews."
        ),
        instruction=WEB_SEARCH_INSTRUCTION,
        tools=[google_search],
    )


def create_attractions_researcher() -> Agent:
    """Create the Attractions & Routes Specialist using Maps MCP + Web Search."""
    maps_tools = build_maps_tools()
    search_tool = AgentTool(agent=create_web_search_agent())
    return Agent(
        name="attractions_and_routes_agent",
        model=get_model_for_role(AgentRole.ATTRACTIONS_RESEARCHER),
        description=(
            "Finds attractions matching traveler interests, group demographics, "
            "verified opening hours/days, ticket costs, and distances from stay location."
        ),
        instruction=ATTRACTIONS_RESEARCHER_INSTRUCTION,
        tools=[*maps_tools, search_tool],
        output_key="attraction_candidates",
    )


def create_dining_researcher() -> Agent:
    """Create the Dining & Dietary Specialist using Maps MCP + Web Search."""
    maps_tools = build_maps_tools()
    search_tool = AgentTool(agent=create_web_search_agent())
    return Agent(
        name="dining_and_dietary_agent",
        model=get_model_for_role(AgentRole.DINING_RESEARCHER),
        description=(
            "Finds dietary-compliant, allergy-safe, budget-friendly restaurants "
            "and cafes along the traveler's route."
        ),
        instruction=DINING_RESEARCHER_INSTRUCTION,
        tools=[*maps_tools, search_tool],
        output_key="dining_candidates",
    )


def create_destination_research_parallel_agent() -> ParallelAgent:
    """Run Attractions and Dining research specialists concurrently."""
    return ParallelAgent(
        name="destination_research_parallel_agent",
        description=(
            "Concurrently researches grounded attractions/routes and dietary-matched "
            "dining options using Google Maps MCP and Google Search."
        ),
        sub_agents=[
            create_attractions_researcher(),
            create_dining_researcher(),
        ],
    )
