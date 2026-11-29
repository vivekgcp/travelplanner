"""Human-in-the-Loop (HITL) Itinerary Blueprint approval tool.

Pauses the ADK execution flow before finalizing the detailed tabular itinerary so
the traveler can review the proposed daily clusters, meal spots, kids/seniors
pacing, and estimated total spend vs. budget, and explicitly approve or request
changes. Uses ADK's native `ToolContext.request_confirmation` + `FunctionTool(require_confirmation=True)`.
"""

from __future__ import annotations

import json
from typing import Any

from google.adk.tools import FunctionTool, ToolContext
from pydantic import ValidationError

from app.schemas.travel import ItineraryBlueprint
from app.tools.errors import make_tool_error


def submit_itinerary_blueprint_for_approval(
    blueprint_json: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Present the high-level Itinerary Blueprint for explicit human approval.

    Validates the proposed ItineraryBlueprint against the strict schema, stores
    it in session state, and pauses execution via ADK's Human-in-the-Loop
    confirmation hook until the traveler approves or requests revisions. No
    bookings or reservations are ever performed.

    Args:
        blueprint_json: JSON string matching the ItineraryBlueprint schema with
            top-level keys (destination, stay_location, total_days, total_budget,
            estimated_total_cost, currency, pacing_summary, dietary_summary, days)
            where each item in days has exact keys: day_number, date_str, weekday,
            theme, planned_attractions, planned_meals, estimated_day_cost,
            max_leg_distance_km.

    Returns:
        Dictionary indicating 'status': 'approved', 'pending_confirmation', or
        'revision_requested' (with user feedback), or a guided ToolErrorResponse
        if the blueprint JSON fails validation.
    """
    try:
        raw = json.loads(blueprint_json)
        blueprint = ItineraryBlueprint.model_validate(raw)
    except (json.JSONDecodeError, ValidationError) as exc:
        return make_tool_error(
            error_code="INVALID_BLUEPRINT_SCHEMA",
            message=f"Itinerary blueprint failed validation: {exc}",
            recovery_instructions=(
                "Ensure blueprint_json is valid JSON matching ItineraryBlueprint "
                "(destination, stay_location, total_days, total_budget, "
                "estimated_total_cost, currency, pacing_summary, dietary_summary, days)."
            ),
            suggested_next_step="Fix the blueprint JSON and call submit_itinerary_blueprint_for_approval again.",
        )

    blueprint_dict = blueprint.model_dump(mode="json")
    tool_context.state["pending_itinerary_blueprint"] = blueprint_dict

    confirmation = getattr(tool_context, "tool_confirmation", None)
    if confirmation is None:
        budget_note = (
            f"Within budget ({blueprint.estimated_total_cost:.2f} / "
            f"{blueprint.total_budget:.2f} {blueprint.currency})"
            if blueprint.is_within_budget
            else f"OVER BUDGET by {abs(blueprint.budget_remaining):.2f} {blueprint.currency}"
        )
        hint = (
            f"Please review and approve your {blueprint.total_days}-day "
            f"{blueprint.destination} Itinerary Blueprint ({budget_note}). "
            f"Approve to generate the final day-by-day tabular itinerary, or reject with edits."
        )
        if hasattr(tool_context, "request_confirmation"):
            tool_context.request_confirmation(
                hint=hint,
                payload={"blueprint": blueprint_dict},
            )
        return {
            "status": "pending_confirmation",
            "message": hint,
            "blueprint": blueprint_dict,
        }

    if confirmation.confirmed:
        tool_context.state["approved_itinerary_blueprint"] = blueprint_dict
        return {
            "status": "approved",
            "message": "Traveler approved the Itinerary Blueprint. Proceed to tabular formatting.",
            "blueprint": blueprint_dict,
        }

    feedback = ""
    if isinstance(confirmation.payload, dict):
        feedback = str(confirmation.payload.get("feedback", ""))
    return {
        "status": "revision_requested",
        "message": "Traveler requested changes to the Itinerary Blueprint.",
        "user_feedback": feedback or "Please adjust the proposed itinerary based on user comments.",
        "blueprint": blueprint_dict,
    }


# Wrapped with require_confirmation=True for explicit ADK HITL enforcement.
itinerary_blueprint_approval_tool = FunctionTool(
    func=submit_itinerary_blueprint_for_approval,
    require_confirmation=True,
)
