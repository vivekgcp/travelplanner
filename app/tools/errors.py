"""Guided error handling helpers for ADK tools.

Instead of raising unhandled exceptions that crash an agent turn, every custom
tool returns a structured ToolErrorResponse containing actionable recovery
instructions so the LLM can self-correct or ask the user for clarification.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ToolErrorResponse(BaseModel):
    """Standardized error payload returned to the LLM on recoverable tool errors."""

    status: Literal["error"] = "error"
    error_code: str = Field(
        description="Machine-readable error code (e.g., 'INVALID_DATE_RANGE', 'MAPS_QUOTA_CAP_REACHED')."
    )
    message: str = Field(description="Human-readable explanation of what went wrong.")
    recovery_instructions: str = Field(
        description="Explicit step-by-step instructions telling the LLM how to recover."
    )
    suggested_next_step: str = Field(
        default="",
        description="Recommended next tool call or follow-up question for the user.",
    )
    details: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional structured context (never contains raw secrets or PII).",
    )


def make_tool_error(
    *,
    error_code: str,
    message: str,
    recovery_instructions: str,
    suggested_next_step: str = "",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a JSON-serializable guided error dictionary for ADK tool returns."""
    return ToolErrorResponse(
        error_code=error_code,
        message=message,
        recovery_instructions=recovery_instructions,
        suggested_next_step=suggested_next_step,
        details=details or {},
    ).model_dump()
