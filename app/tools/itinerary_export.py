"""ADK FunctionTool for rendering and saving the final tabular Markdown itinerary."""

from __future__ import annotations

import json
from typing import Any

from google.adk.tools import ToolContext
from google.genai import types
from pydantic import TypeAdapter, ValidationError

from app.schemas.travel import DayScheduleRow
from app.tools.errors import make_tool_error

_ROW_LIST_ADAPTER = TypeAdapter(list[DayScheduleRow])


def render_itinerary_markdown(trip_title: str, rows: list[DayScheduleRow], currency: str) -> str:
    """Render validated DayScheduleRow items into a clean day-by-day Markdown table."""
    lines: list[str] = [f"# {trip_title}", ""]
    days: dict[int, list[DayScheduleRow]] = {}
    for row in rows:
        days.setdefault(row.day_number, []).append(row)

    for day_num in sorted(days):
        day_rows = days[day_num]
        first = day_rows[0]
        lines.append(f"## Day {day_num} - {first.weekday} ({first.date_str})")
        lines.append("")
        lines.append(
            f"| Time Slot | Place / Restaurant | Category | Opening Hours & Open Days | "
            f"Distance & Transit | Est. Cost ({currency}) | Budget Remaining ({currency}) | Group & Dietary Notes |"
        )
        lines.append("| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |")
        for r in day_rows:
            hours_cell = f"{r.opening_hours} ({r.open_days})"
            dist_cell = f"{r.distance_from_previous} (~{r.travel_time_minutes} min)"
            notes_cell = r.group_and_dietary_notes or "-"
            lines.append(
                f"| {r.time_slot} | **{r.place_name}** | {r.category} | {hours_cell} | "
                f"{dist_cell} | {r.estimated_cost:.2f} | {r.running_budget_remaining:.2f} | {notes_cell} |"
            )
        lines.append("")

    lines.append(
        "> *Note: This is an informational itinerary only—no bookings, ticket holds, or reservations were made.*"
    )
    return "\n".join(lines)


async def export_tabular_itinerary_artifact(
    rows_json: str,
    trip_title: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Validate tabular itinerary rows, render Markdown tables, and save an ADK artifact.

    Call this tool after the Itinerary Blueprint has been approved to produce the
    final structured day-by-day itinerary table for both the chat response and the
    Web UI tabular display.

    Args:
        rows_json: JSON array of DayScheduleRow objects (day_number, date_str,
            weekday, time_slot, place_name, category, opening_hours, open_days,
            distance_from_previous, travel_time_minutes, estimated_cost,
            running_budget_remaining, group_and_dietary_notes).
        trip_title: Short descriptive title (e.g., '3-Day San Diego Family Itinerary').

    Returns:
        Dictionary with 'status': 'success', 'artifact_name', 'row_count',
        'markdown', and 'rows'; or a guided ToolErrorResponse on validation failure.
    """
    try:
        raw = json.loads(rows_json)
        rows = _ROW_LIST_ADAPTER.validate_python(raw)
        if not rows:
            raise ValueError("rows_json must contain at least one itinerary row.")
    except (json.JSONDecodeError, ValidationError, ValueError) as exc:
        return make_tool_error(
            error_code="INVALID_ITINERARY_ROWS",
            message=f"Could not validate itinerary rows: {exc}",
            recovery_instructions=(
                "Ensure rows_json is a non-empty JSON array where every item matches "
                "DayScheduleRow fields (day_number, date_str, weekday, time_slot, "
                "place_name, category, opening_hours, open_days, distance_from_previous, "
                "travel_time_minutes, estimated_cost, running_budget_remaining, "
                "group_and_dietary_notes)."
            ),
            suggested_next_step="Fix the JSON rows and retry export_tabular_itinerary_artifact.",
        )

    trip_profile = tool_context.state.get("trip_profile", {})
    currency = (
        trip_profile.get("currency", "USD") if isinstance(trip_profile, dict) else "USD"
    )
    markdown = render_itinerary_markdown(trip_title=trip_title, rows=rows, currency=currency)
    rows_dicts = [r.model_dump(mode="json") for r in rows]

    tool_context.state["final_itinerary_title"] = trip_title
    tool_context.state["final_itinerary_rows"] = rows_dicts
    tool_context.state["final_itinerary_markdown"] = markdown

    artifact_name = "tabular_itinerary.md"
    artifact_version: int | None = None
    if hasattr(tool_context, "save_artifact"):
        try:
            part = types.Part(
                inline_data=types.Blob(
                    mime_type="text/markdown",
                    data=markdown.encode("utf-8"),
                )
            )
            artifact_version = await tool_context.save_artifact(artifact_name, part)
        except Exception:
            artifact_version = None

    return {
        "status": "success",
        "artifact_name": artifact_name,
        "artifact_version": artifact_version,
        "row_count": len(rows_dicts),
        "markdown": markdown,
        "rows": rows_dicts,
    }
