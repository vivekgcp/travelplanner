"""Non-blocking asynchronous memory consolidation callback.

Dispatches session-to-memory extraction and consolidation as a background
`asyncio.Task` inside `after_agent_callback` so expensive summarization or
Memory Bank RPCs never block the user's interactive UI response.
"""

from __future__ import annotations

import asyncio
from typing import Any

from google.adk.agents.callback_context import CallbackContext

from app.observability.logging import get_logger

# Hold strong references to background tasks so Python's GC does not cancel them.
_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


async def _run_memory_consolidation(callback_context: CallbackContext) -> None:
    logger = get_logger("async_memory")
    try:
        if hasattr(callback_context, "add_session_to_memory"):
            await callback_context.add_session_to_memory()
            logger.info(
                "async_memory_consolidation_completed",
                event_type="async_memory_outcome",
                status="success",
            )
    except Exception as exc:
        logger.warning(
            "async_memory_consolidation_failed",
            event_type="async_memory_outcome",
            status="error",
            error=str(exc),
        )


async def schedule_async_memory_consolidation(
    callback_context: CallbackContext,
) -> None:
    """ADK `after_agent_callback` that schedules memory consolidation in the background.

    Returns immediately so the user receives their response without waiting on
    memory extraction or persistence I/O.
    """
    logger = get_logger("async_memory")
    task = asyncio.create_task(_run_memory_consolidation(callback_context))
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    logger.info(
        "async_memory_consolidation_scheduled",
        event_type="async_memory_intent",
        pending_tasks=len(_BACKGROUND_TASKS),
    )
    return None


async def await_pending_memory_tasks() -> None:
    """Await all currently scheduled background memory tasks (for clean shutdown/tests)."""
    if _BACKGROUND_TASKS:
        await asyncio.gather(*list(_BACKGROUND_TASKS), return_exceptions=True)
