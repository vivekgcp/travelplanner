"""Deterministic schedule, opening-hour, and budget audit tools."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from google.adk.tools import ToolContext

from app.tools.errors import make_tool_error


def check_attraction_opening_hours_for_date(
    place_name: str,
    target_date: str,
    open_days: list[str],
    opening_hours_summary: str,
) -> dict[str, Any]:
    """Verify whether an attraction or restaurant is open on a specific travel date.

    Maps the ISO date to its exact day-of-week (e.g., 'Monday') and compares it
    against the venue's open_days list. If the venue is closed on that weekday,
    returns a guided error instructing the agent to reschedule it to an open day
    or select an alternative venue.

    Args:
        place_name: Official name of the attraction or restaurant.
        target_date: Planned visit date in ISO format 'YYYY-MM-DD'.
        open_days: List of weekdays the venue is open (e.g., ['Tuesday', 'Wednesday']).
        opening_hours_summary: Human-readable hours string (e.g., '09:00-17:00, Closed Mondays').

    Returns:
        Dictionary with 'status': 'success', 'is_open': True, 'weekday', and
        'opening_hours_summary'; or a guided error payload if the venue is closed
        or the date format is invalid.
    """
    try:
        parsed_date = date.fromisoformat(target_date.strip())
    except ValueError:
        return make_tool_error(
            error_code="INVALID_TARGET_DATE",
            message=f"Invalid date '{target_date}'. Expected 'YYYY-MM-DD'.",
            recovery_instructions="Pass the exact YYYY-MM-DD date from trip_profile.dates_with_weekdays.",
            suggested_next_step="Retry check_attraction_opening_hours_for_date with ISO date.",
        )

    weekday = parsed_date.strftime("%A")
    normalized_open = {d.strip().lower() for d in open_days if d.strip()}
    if not normalized_open:
        return {
            "status": "success",
            "place_name": place_name,
            "target_date": target_date,
            "weekday": weekday,
            "is_open": True,
            "opening_hours_summary": opening_hours_summary,
            "verification_note": "open_days list was empty; verify seasonal hours locally.",
        }

    if weekday.lower() not in normalized_open:
        return make_tool_error(
            error_code="VENUE_CLOSED_ON_TARGET_DAY",
            message=(
                f"'{place_name}' is CLOSED on {weekday} ({target_date}). "
                f"Open days: {', '.join(open_days)}."
            ),
            recovery_instructions=(
                f"Move '{place_name}' to another day in the trip that falls on one of "
                f"{open_days}, OR replace it with an open attraction on {weekday}."
            ),
            suggested_next_step=f"Reschedule '{place_name}' to an open weekday.",
            details={
                "place_name": place_name,
                "target_date": target_date,
                "weekday": weekday,
                "open_days": open_days,
            },
        )

    return {
        "status": "success",
        "place_name": place_name,
        "target_date": target_date,
        "weekday": weekday,
        "is_open": True,
        "opening_hours_summary": opening_hours_summary,
    }


def calculate_day_budget_and_schedule_audit(
    planned_stops_json: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Deterministically audit total group spend, running budget, and daily pacing.

    Evaluates a JSON array of planned itinerary stops against the TripProfile
    stored in session state. Checks total estimated spend vs. total_budget and
    verifies daily attraction counts do not exceed the recommended limit for
    kids and seniors.

    Args:
        planned_stops_json: JSON string containing a list of stop objects, each
            with keys 'day_number' (int), 'place_name' (str), 'category' (str),
            and 'estimated_cost' (float, total group cost for that stop).

    Returns:
        Dictionary with 'status': 'success', 'total_estimated_cost',
        'total_budget', 'budget_remaining', 'is_within_budget',
        'stops_per_day', and 'pacing_warnings'; or a guided ToolErrorResponse
        if the JSON is invalid or TripProfile is missing.
    """
    trip_profile = tool_context.state.get("trip_profile")
    if not isinstance(trip_profile, dict):
        return make_tool_error(
            error_code="MISSING_TRIP_PROFILE",
            message="No validated trip_profile exists in session state yet.",
            recovery_instructions="Capture the traveler's TripProfile first before auditing the schedule.",
            suggested_next_step="Call capture_traveler_trip_profile.",
        )

    try:
        stops = json.loads(planned_stops_json)
        if not isinstance(stops, list) or not stops:
            raise ValueError("planned_stops_json must be a non-empty JSON array.")
    except (json.JSONDecodeError, ValueError) as exc:
        return make_tool_error(
            error_code="INVALID_STOPS_JSON",
            message=f"Could not parse planned_stops_json: {exc}",
            recovery_instructions=(
                "Pass a valid JSON array of objects with keys: "
                "'day_number', 'place_name', 'category', and 'estimated_cost'."
            ),
            suggested_next_step="Reformat planned_stops_json and retry.",
        )

    total_budget = float(trip_profile["total_budget"])
    group = trip_profile.get("group", {})
    max_attractions = int(group.get("recommended_max_attractions_per_day", 4))

    total_cost = 0.0
    attractions_per_day: dict[int, int] = {}
    running_ledger: list[dict[str, Any]] = []

    for stop in stops:
        day_num = int(stop.get("day_number", 1))
        cost = max(0.0, float(stop.get("estimated_cost", 0.0)))
        category = str(stop.get("category", "attraction")).lower()
        total_cost = round(total_cost + cost, 2)
        remaining = round(total_budget - total_cost, 2)
        if category not in ("restaurant", "cafe", "lunch", "dinner", "breakfast", "meal"):
            attractions_per_day[day_num] = attractions_per_day.get(day_num, 0) + 1
        running_ledger.append(
            {
                "day_number": day_num,
                "place_name": str(stop.get("place_name", "Unknown")),
                "estimated_cost": cost,
                "running_budget_remaining": remaining,
            }
        )

    pacing_warnings: list[str] = [
        f"Day {day} has {count} attractions (recommended max is {max_attractions} for this group)."
        for day, count in sorted(attractions_per_day.items())
        if count > max_attractions
    ]

    budget_remaining = round(total_budget - total_cost, 2)
    is_within_budget = total_cost <= total_budget

    audit = {
        "status": "success",
        "currency": trip_profile.get("currency", "USD"),
        "total_budget": total_budget,
        "total_estimated_cost": total_cost,
        "budget_remaining": budget_remaining,
        "is_within_budget": is_within_budget,
        "attractions_per_day": attractions_per_day,
        "recommended_max_attractions_per_day": max_attractions,
        "pacing_warnings": pacing_warnings,
        "running_ledger": running_ledger,
    }
    tool_context.state["latest_schedule_audit"] = audit
    return audit
