"""ADK FunctionTool for capturing and validating the traveler's TripProfile."""

from __future__ import annotations

from datetime import date
from typing import Any

from google.adk.tools import ToolContext
from pydantic import ValidationError

from app.schemas.travel import DietaryProfile, GroupComposition, TripProfile
from app.tools.errors import make_tool_error


def capture_traveler_trip_profile(
    destination: str,
    stay_location: str,
    start_date: str,
    end_date: str,
    total_budget: float,
    currency: str,
    adults: int,
    kids_ages: list[int],
    seniors: int,
    mobility_needs: list[str],
    stroller_needed: bool,
    interests: list[str],
    dietary_restrictions: list[str],
    dietary_allergies: list[str],
    dining_notes: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Validate and save the traveler's complete trip requirements into session state.

    Call this tool once the user has provided (or updated) their trip destination,
    stay location, travel dates, budget, group composition, interests, and dietary
    preferences. Computes the exact list of trip dates with weekdays (for opening-hour
    verification) and recommends a suitable daily pace for kids and seniors.

    Args:
        destination: Target city or region to visit (e.g., 'San Diego, CA').
        stay_location: Hotel name or neighborhood where the group is staying.
        start_date: First day of travel in ISO format 'YYYY-MM-DD'.
        end_date: Last day of travel in ISO format 'YYYY-MM-DD' (inclusive).
        total_budget: Total budget for attractions, local transit, and dining (> 0).
        currency: Three-letter ISO currency code (e.g., 'USD', 'EUR', 'JPY').
        adults: Number of adult travelers (ages 18-64, minimum 1).
        kids_ages: List of ages (0-17) for each child in the group; pass [] if none.
        seniors: Number of senior travelers (ages 65+); pass 0 if none.
        mobility_needs: Accessibility requirements (e.g., ['minimal stairs']); pass [] if none.
        stroller_needed: True if traveling with a stroller, otherwise False.
        interests: Preferred attraction types (e.g., ['museums', 'parks', 'zoo']).
        dietary_restrictions: Dietary preferences (e.g., ['vegetarian', 'halal']); pass [] if none.
        dietary_allergies: Strict food allergies (e.g., ['peanuts', 'shellfish']); pass [] if none.
        dining_notes: Extra dining notes (e.g., 'casual sit-down, kid-friendly'); pass '' if none.

    Returns:
        Dictionary with 'status': 'success', the validated 'trip_profile',
        'duration_days', 'dates_with_weekdays', 'recommended_pace', and
        'recommended_max_attractions_per_day'; or a guided ToolErrorResponse on
        validation failure.
    """
    try:
        parsed_start = date.fromisoformat(start_date.strip())
        parsed_end = date.fromisoformat(end_date.strip())
    except ValueError as exc:
        return make_tool_error(
            error_code="INVALID_DATE_FORMAT",
            message=f"Could not parse start_date='{start_date}' or end_date='{end_date}': {exc}",
            recovery_instructions=(
                "Convert the user's travel dates into strict ISO format 'YYYY-MM-DD' "
                "and call capture_traveler_trip_profile again. If the year or exact dates "
                "are ambiguous, ask the user to clarify."
            ),
            suggested_next_step="Ask user for exact YYYY-MM-DD travel dates.",
        )

    try:
        profile = TripProfile(
            destination=destination.strip(),
            stay_location=stay_location.strip(),
            start_date=parsed_start,
            end_date=parsed_end,
            total_budget=total_budget,
            currency=currency,
            group=GroupComposition(
                adults=adults,
                kids_ages=kids_ages,
                seniors=seniors,
                mobility_needs=mobility_needs,
                stroller_needed=stroller_needed,
            ),
            interests=interests,
            dietary=DietaryProfile(
                restrictions=dietary_restrictions,
                allergies=dietary_allergies,
                kid_friendly_menus_needed=bool(kids_ages),
                notes=dining_notes.strip(),
            ),
        )
    except ValidationError as exc:
        first_err = exc.errors()[0]
        field_path = ".".join(str(x) for x in first_err.get("loc", []))
        return make_tool_error(
            error_code="INVALID_TRIP_PROFILE",
            message=f"Trip profile validation failed on '{field_path}': {first_err.get('msg')}",
            recovery_instructions=(
                "Fix the invalid field value or ask the user to clarify the constraint "
                "(e.g., end_date must be on or after start_date, max 14 days, budget > 0, "
                "at least 1 adult and 1 interest)."
            ),
            suggested_next_step="Clarify invalid trip detail with the user and retry capture_traveler_trip_profile.",
            details={"invalid_field": field_path},
        )

    profile_dict = profile.model_dump(mode="json")
    tool_context.state["trip_profile"] = profile_dict
    # Also persist durable user-scoped preferences for cross-session recall.
    tool_context.state["user:dietary_restrictions"] = profile.dietary.restrictions
    tool_context.state["user:dietary_allergies"] = profile.dietary.allergies
    tool_context.state["user:mobility_needs"] = profile.group.mobility_needs
    tool_context.state["user:preferred_pace"] = profile.group.recommended_pace

    return {
        "status": "success",
        "trip_profile": profile_dict,
        "duration_days": profile.duration_days,
        "dates_with_weekdays": profile.dates_with_weekdays,
        "recommended_pace": profile.group.recommended_pace,
        "recommended_max_attractions_per_day": profile.group.recommended_max_attractions_per_day,
    }
