"""Strategic model routing across specialized travel-planning agents.

Routes fast, interactive, tool-calling, summarization, and critique workloads to
Gemini 3.8 Flash, while routing complex multi-constraint spatial-temporal
scheduling and budget optimization to Gemini 4 Hydrogen (Pro).
"""

from enum import StrEnum

from google.adk.models import Gemini
from google.genai import types

from .settings import AppSettings, get_settings


class ModelTier(StrEnum):
    """Logical model tier for cost/latency vs. reasoning trade-offs."""

    FLASH = "flash"
    PRO = "pro"


class AgentRole(StrEnum):
    """Distinct agent responsibilities in the travel planner hierarchy."""

    COORDINATOR = "coordinator"
    WEB_SEARCH = "web_search"
    ATTRACTIONS_RESEARCHER = "attractions_researcher"
    DINING_RESEARCHER = "dining_researcher"
    ITINERARY_ARCHITECT = "itinerary_architect"
    POLICY_CRITIC = "policy_critic"
    BLUEPRINT_APPROVER = "blueprint_approver"
    TABULAR_FORMATTER = "tabular_formatter"
    HISTORY_SUMMARIZER = "history_summarizer"


# Explicit routing table: Pro reserved for complex multi-constraint optimization.
ROLE_TO_TIER: dict[AgentRole, ModelTier] = {
    AgentRole.COORDINATOR: ModelTier.FLASH,
    AgentRole.WEB_SEARCH: ModelTier.FLASH,
    AgentRole.ATTRACTIONS_RESEARCHER: ModelTier.FLASH,
    AgentRole.DINING_RESEARCHER: ModelTier.FLASH,
    AgentRole.ITINERARY_ARCHITECT: ModelTier.PRO,
    AgentRole.POLICY_CRITIC: ModelTier.FLASH,
    AgentRole.BLUEPRINT_APPROVER: ModelTier.FLASH,
    AgentRole.TABULAR_FORMATTER: ModelTier.FLASH,
    AgentRole.HISTORY_SUMMARIZER: ModelTier.FLASH,
}


def get_model_name_for_role(
    role: AgentRole, settings: AppSettings | None = None
) -> str:
    """Resolve the concrete Gemini model ID for a given agent role."""
    cfg = settings or get_settings()
    tier = ROLE_TO_TIER[role]
    if tier == ModelTier.PRO:
        return cfg.pro_model_id
    return cfg.flash_model_id


def get_model_for_role(
    role: AgentRole,
    settings: AppSettings | None = None,
    retry_attempts: int = 3,
) -> Gemini:
    """Instantiate an ADK Gemini model wrapper with retry options for a role."""
    model_id = get_model_name_for_role(role=role, settings=settings)
    return Gemini(
        model=model_id,
        retry_options=types.HttpRetryOptions(attempts=retry_attempts),
    )
