"""Itinerary planning, self-evaluation LoopAgent, HITL approval, and tabular formatting."""

from __future__ import annotations

from collections.abc import AsyncGenerator

from google.adk.agents import Agent, BaseAgent, LoopAgent, SequentialAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.adk.tools.agent_tool import AgentTool

from app.config.models import AgentRole, get_model_for_role
from app.prompts.agents import (
    BLUEPRINT_APPROVER_INSTRUCTION,
    ITINERARY_ARCHITECT_INSTRUCTION,
    POLICY_CRITIC_INSTRUCTION,
    TABULAR_FORMATTER_INSTRUCTION,
)
from app.schemas.travel import CritiqueVerdict
from app.sub_agents.research import create_destination_research_parallel_agent
from app.tools.hitl_approval import itinerary_blueprint_approval_tool
from app.tools.itinerary_export import export_tabular_itinerary_artifact
from app.tools.schedule_audit import (
    calculate_day_budget_and_schedule_audit,
    check_attraction_opening_hours_for_date,
)


class RefinementEscalationChecker(BaseAgent):
    """Custom BaseAgent that exits the refinement LoopAgent when policy_critique passes."""

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        critique = ctx.session.state.get("policy_critique")
        passed = False
        if isinstance(critique, dict):
            passed = critique.get("grade") == "pass"
        elif isinstance(critique, CritiqueVerdict):
            passed = critique.grade == "pass"

        if passed:
            yield Event(author=self.name, actions=EventActions(escalate=True))
        else:
            yield Event(author=self.name)


def create_itinerary_architect() -> Agent:
    """Create the Pro-tier (Gemini 4 Hydrogen) multi-constraint Itinerary Architect."""
    return Agent(
        name="itinerary_architect_agent",
        model=get_model_for_role(AgentRole.ITINERARY_ARCHITECT),
        description=(
            "Optimizes day-by-day attraction clustering, opening hours, kids/seniors "
            "pacing, dietary-matched meals, and group budget using Gemini 4 Hydrogen."
        ),
        instruction=ITINERARY_ARCHITECT_INSTRUCTION,
        tools=[
            check_attraction_opening_hours_for_date,
            calculate_day_budget_and_schedule_audit,
        ],
        output_key="draft_itinerary",
    )


def create_policy_critic() -> Agent:
    """Create the Flash-tier self-evaluation critic emitting a strict CritiqueVerdict."""
    return Agent(
        name="itinerary_policy_critic_agent",
        model=get_model_for_role(AgentRole.POLICY_CRITIC),
        description=(
            "Self-evaluates the drafted itinerary for opening-hour accuracy, budget "
            "compliance, kids/seniors pacing, dietary safety, and no-booking policy."
        ),
        instruction=POLICY_CRITIC_INSTRUCTION,
        output_schema=CritiqueVerdict,
        output_key="policy_critique",
    )


def create_itinerary_refinement_loop(max_iterations: int = 3) -> LoopAgent:
    """Iteratively architect and self-evaluate the itinerary until it passes policy checks."""
    return LoopAgent(
        name="itinerary_refinement_loop",
        description=(
            "Loops between the Pro Itinerary Architect and Flash Policy Critic until "
            "all constraints pass or max_iterations is reached."
        ),
        sub_agents=[
            create_itinerary_architect(),
            create_policy_critic(),
            RefinementEscalationChecker(name="refinement_escalation_checker"),
        ],
        max_iterations=max_iterations,
    )


def create_blueprint_approver() -> Agent:
    """Create the Human-in-the-Loop Blueprint Approval Agent.

    Pauses on `submit_itinerary_blueprint_for_approval` (require_confirmation=True)
    and, upon approval, invokes `tabular_itinerary_formatter_agent` via AgentTool
    so tabular export runs reliably inside the resumed invocation.
    """
    return Agent(
        name="blueprint_approval_agent",
        model=get_model_for_role(AgentRole.BLUEPRINT_APPROVER),
        description=(
            "Presents the high-level Itinerary Blueprint, pauses for explicit "
            "human confirmation, and triggers tabular formatting once approved."
        ),
        instruction=BLUEPRINT_APPROVER_INSTRUCTION,
        tools=[
            itinerary_blueprint_approval_tool,
            AgentTool(agent=create_tabular_formatter()),
        ],
        output_key="blueprint_approval_status",
    )


def create_tabular_formatter() -> Agent:
    """Create the Tabular Itinerary Formatter Agent."""
    return Agent(
        name="tabular_itinerary_formatter_agent",
        model=get_model_for_role(AgentRole.TABULAR_FORMATTER),
        description=(
            "Formats the approved itinerary into a verified day-by-day Markdown table "
            "and saves it as an ADK artifact."
        ),
        instruction=TABULAR_FORMATTER_INSTRUCTION,
        tools=[export_tabular_itinerary_artifact],
        output_key="final_itinerary_response",
    )


def create_itinerary_planning_pipeline() -> SequentialAgent:
    """Build the end-to-end SequentialAgent pipeline: Research -> Refine -> HITL + Format."""
    return SequentialAgent(
        name="itinerary_planning_pipeline",
        description=(
            "Full planning pipeline: parallel Attractions + Dining research, "
            "Pro/Flash self-evaluation refinement loop, and HITL blueprint approval "
            "with post-approval tabular itinerary formatting."
        ),
        sub_agents=[
            create_destination_research_parallel_agent(),
            create_itinerary_refinement_loop(),
            create_blueprint_approver(),
        ],
    )
