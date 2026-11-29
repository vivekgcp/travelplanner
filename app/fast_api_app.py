# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""FastAPI entry point serving ADK API, A2A routes, and the WanderPlan Web UI."""

from __future__ import annotations

import contextlib
import json
import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from a2a.server.tasks import InMemoryTaskStore
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from google.adk.cli.fast_api import get_fast_api_app
from google.adk.runners import Runner
from google.genai import types
from pydantic import BaseModel, Field

from app.app_utils import services
from app.app_utils.a2a import attach_a2a_routes
from app.config.settings import get_settings
from app.tools.pdf_export import (
    build_itinerary_pdf_filename,
    generate_itinerary_pdf_bytes,
)

load_dotenv()
_settings = get_settings()

# Default to ["*"] for seamless local dev, Cloud Shell/Workstations web preview,
# and Cloud Run access; lock down in production by setting ALLOW_ORIGINS in env.
allow_origins = (
    [o.strip() for o in os.getenv("ALLOW_ORIGINS", "").split(",") if o.strip()]
    if os.getenv("ALLOW_ORIGINS")
    else ["*"]
)
otel_to_cloud = _settings.enable_cloud_trace and _settings.has_real_gcp_project

AGENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_DIR = Path(AGENT_DIR) / "ui"


class PlannerChatRequest(BaseModel):
    """Payload sent by the Web UI to converse with the Travel Planner."""

    message: str = Field(min_length=1, description="User prompt or trip details.")
    user_id: str = Field(default="web-traveler", description="Traveler identifier.")
    session_id: str | None = Field(
        default=None, description="Existing session ID; created automatically if omitted."
    )


class PlannerConfirmRequest(BaseModel):
    """Payload sent by the Web UI to approve or revise a paused trip outline."""

    user_id: str = Field(default="web-traveler")
    session_id: str = Field(min_length=1)
    confirmation_call_id: str = Field(min_length=1)
    invocation_id: str | None = Field(
        default=None,
        description="Original paused invocation_id so ADK resumes the SequentialAgent.",
    )
    confirmed: bool = Field(description="True to approve outline; False to request edits.")
    feedback: str = Field(default="", description="Optional user revision feedback.")


class PlannerPdfExportRequest(BaseModel):
    """Payload to generate a downloadable PDF itinerary named cityname-fromdate-todate.pdf."""

    trip_title: str = Field(default="Travel Itinerary")
    trip_profile: dict[str, Any] = Field(default_factory=dict)
    rows: list[dict[str, Any]] = Field(min_length=1)


_USER_FACING_AUTHORS = {
    "travel_planner",
    "blueprint_approval_agent",
    "tabular_itinerary_formatter_agent",
}

_OUTLINE_READY_MESSAGE = (
    "I've put together a tailored trip outline for you after checking places, "
    "opening hours, travel distances, dining options, and your budget! "
    "Take a look on the right — click Approve to build your full day-by-day "
    "schedule table, or let me know anything you'd like to tweak."
)


def _describe_event_in_plain_english(event: Any) -> str | None:
    """Translate internal ADK agent/tool events into friendly plain-English progress."""
    author = str(getattr(event, "author", ""))
    content = getattr(event, "content", None)
    tool_names: list[str] = []
    if content and getattr(content, "parts", None):
        for part in content.parts:
            fc = getattr(part, "function_call", None)
            if fc and getattr(fc, "name", ""):
                tool_names.append(str(fc.name))

    if "capture_traveler_trip_profile" in tool_names:
        return "Saving your trip dates, budget, group details, and preferences..."
    if "web_grounding_search_agent" in tool_names:
        return "Double-checking current opening hours, closures, and local tips..."
    if any("maps" in t or "places" in t or "route" in t for t in tool_names):
        if author == "dining_and_dietary_agent":
            return "Finding restaurants along your route that match your dietary needs..."
        return "Searching for top attractions and distances from where you're staying..."
    if "check_attraction_opening_hours_for_date" in tool_names:
        return "Verifying opening hours and open days for each date of your trip..."
    if "calculate_day_budget_and_schedule_audit" in tool_names:
        return "Checking total costs against your budget and balancing daily pace..."
    if "submit_itinerary_blueprint_for_approval" in tool_names:
        return "Preparing your day-by-day trip outline for your review..."
    if "export_tabular_itinerary_artifact" in tool_names:
        return "Formatting your final day-by-day schedule table..."

    if author == "attractions_and_routes_agent":
        return "Exploring attractions that fit your group and interests..."
    if author == "dining_and_dietary_agent":
        return "Shortlisting dietary-friendly dining spots near your stops..."
    if author == "itinerary_architect_agent":
        return "Organizing stops by neighborhood to keep travel times short..."
    if author == "itinerary_policy_critic_agent":
        return "Reviewing the plan for timing, budget, pacing, and dietary fit..."
    if author == "blueprint_approval_agent":
        return "Putting together your trip outline for review..."
    if author == "tabular_itinerary_formatter_agent":
        return "Building your detailed day-by-day itinerary table..."

    return None


def _extract_blueprint_from_confirmation(
    pending_confirmation: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Parse ItineraryBlueprint from ADK's adk_request_confirmation payload."""
    if not pending_confirmation:
        return None
    args = pending_confirmation.get("args") or {}

    tc = args.get("toolConfirmation") or {}
    payload = tc.get("payload") if isinstance(tc, dict) else None
    if isinstance(payload, dict) and isinstance(payload.get("blueprint"), dict):
        return payload["blueprint"]

    orig_fc = args.get("originalFunctionCall") or {}
    orig_args = orig_fc.get("args") if isinstance(orig_fc, dict) else None
    if isinstance(orig_args, dict):
        bp_raw = orig_args.get("blueprint_json")
        if isinstance(bp_raw, dict):
            return bp_raw
        if isinstance(bp_raw, str):
            try:
                parsed = json.loads(bp_raw)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                return None
    return None


def _extract_event_details(events: list[Any]) -> tuple[str, dict[str, Any] | None]:
    """Extract the latest user-facing reply and any pending ADK HITL confirmation."""
    user_facing_chunks: list[str] = []
    fallback_chunks: list[str] = []
    pending_confirmation: dict[str, Any] | None = None

    for evt in events:
        author = str(getattr(evt, "author", ""))
        content = getattr(evt, "content", None)
        if not content or not getattr(content, "parts", None):
            continue
        for part in content.parts:
            fc = getattr(part, "function_call", None)
            if fc and getattr(fc, "name", "") == "adk_request_confirmation":
                pending_confirmation = {
                    "call_id": getattr(fc, "id", ""),
                    "invocation_id": getattr(evt, "invocation_id", None),
                    "args": dict(getattr(fc, "args", {}) or {}),
                }
            text = getattr(part, "text", None)
            if text and author != "user":
                if author in _USER_FACING_AUTHORS:
                    user_facing_chunks.append(text)
                elif author != "itinerary_policy_critic_agent":
                    fallback_chunks.append(text)

    if user_facing_chunks:
        reply = user_facing_chunks[-1]
    elif pending_confirmation is not None:
        reply = _OUTLINE_READY_MESSAGE
    elif fallback_chunks:
        reply = fallback_chunks[-1]
    else:
        reply = ""
    return reply, pending_confirmation


@contextlib.asynccontextmanager
async def lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
    from app.agent import app as adk_app
    from app.agent import root_agent

    runner = Runner(
        app=adk_app,
        session_service=services.get_session_service(),
        memory_service=services.get_memory_service(),
        artifact_service=services.get_artifact_service(),
        auto_create_session=True,
    )
    fastapi_app.state.runner = runner
    fastapi_app.state.agent_app_name = adk_app.name
    await attach_a2a_routes(
        fastapi_app,
        agent=root_agent,
        runner=runner,
        task_store=InMemoryTaskStore(),
        rpc_path=f"/a2a/{adk_app.name}",
    )
    yield


app: FastAPI = get_fast_api_app(
    agents_dir=AGENT_DIR,
    web=True,
    artifact_service_uri=services.ARTIFACT_SERVICE_URI,
    allow_origins=allow_origins,
    session_service_uri=services.SESSION_SERVICE_URI,
    memory_service_uri=services.MEMORY_SERVICE_URI,
    otel_to_cloud=otel_to_cloud,
    lifespan=lifespan,
)
app.title = "WanderPlan Travel Itinerary Planner"
app.description = "Interactive multi-agent Travel Itinerary Planner built with Google ADK"

if UI_DIR.exists():
    app.mount("/ui-assets", StaticFiles(directory=str(UI_DIR)), name="ui-assets")


@app.get("/planner", include_in_schema=False)
async def serve_planner_ui() -> FileResponse:
    """Serve the interactive WanderPlan Travel Concierge Web UI."""
    index_path = UI_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Web UI assets not found.")
    return FileResponse(index_path)


@app.get("/api/planner/health")
async def planner_health() -> dict[str, Any]:
    """Health and active configuration summary (never exposes secrets)."""
    cfg = get_settings()
    return {
        "status": "ok",
        "flash_model": cfg.flash_model_id,
        "pro_model": cfg.pro_model_id,
        "maps_mcp_mode": cfg.maps_mcp_mode,
        "session_backend": cfg.session_backend,
    }


async def _build_session_snapshot(
    runner: Runner, app_name: str, user_id: str, session_id: str
) -> dict[str, Any]:
    session = await runner.session_service.get_session(
        app_name=app_name, user_id=user_id, session_id=session_id
    )
    state = dict(session.state) if session and session.state else {}
    return {
        "trip_profile": state.get("trip_profile"),
        "pending_blueprint": state.get("pending_itinerary_blueprint"),
        "approved_blueprint": state.get("approved_itinerary_blueprint"),
        "itinerary_title": state.get("final_itinerary_title"),
        "itinerary_rows": state.get("final_itinerary_rows", []),
        "itinerary_markdown": state.get("final_itinerary_markdown", ""),
    }


def _sse_event(event_type: str, data: dict[str, Any]) -> str:
    return f"event: {event_type}\ndata: {json.dumps(data, default=str)}\n\n"


@app.post("/api/planner/chat")
async def planner_chat(req: PlannerChatRequest) -> dict[str, Any]:
    """Send a message to the Travel Planner and return structured state."""
    runner: Runner = app.state.runner
    app_name: str = app.state.agent_app_name
    session_id = req.session_id or f"trip-{uuid.uuid4().hex[:10]}"

    events: list[Any] = []
    async for event in runner.run_async(
        user_id=req.user_id,
        session_id=session_id,
        new_message=types.Content(
            role="user", parts=[types.Part.from_text(text=req.message)]
        ),
    ):
        events.append(event)

    reply, pending_confirmation = _extract_event_details(events)
    snapshot = await _build_session_snapshot(runner, app_name, req.user_id, session_id)
    if not snapshot.get("pending_blueprint") and pending_confirmation:
        snapshot["pending_blueprint"] = _extract_blueprint_from_confirmation(
            pending_confirmation
        )
    return {
        "session_id": session_id,
        "reply": reply,
        "pending_confirmation": pending_confirmation,
        **snapshot,
    }


@app.post("/api/planner/chat/stream")
async def planner_chat_stream(req: PlannerChatRequest) -> StreamingResponse:
    """Stream plain-English progress updates and the final response over SSE."""
    runner: Runner = app.state.runner
    app_name: str = app.state.agent_app_name
    session_id = req.session_id or f"trip-{uuid.uuid4().hex[:10]}"

    async def _generate() -> AsyncIterator[str]:
        events: list[Any] = []
        last_step: str | None = None
        yield _sse_event("progress", {"step": "Reading your trip request..."})
        try:
            async for event in runner.run_async(
                user_id=req.user_id,
                session_id=session_id,
                new_message=types.Content(
                    role="user", parts=[types.Part.from_text(text=req.message)]
                ),
            ):
                events.append(event)
                step = _describe_event_in_plain_english(event)
                if step and step != last_step:
                    last_step = step
                    yield _sse_event("progress", {"step": step})

            reply, pending_confirmation = _extract_event_details(events)
            snapshot = await _build_session_snapshot(
                runner, app_name, req.user_id, session_id
            )
            if not snapshot.get("pending_blueprint") and pending_confirmation:
                snapshot["pending_blueprint"] = _extract_blueprint_from_confirmation(
                    pending_confirmation
                )
            yield _sse_event(
                "done",
                {
                    "session_id": session_id,
                    "reply": reply,
                    "pending_confirmation": pending_confirmation,
                    **snapshot,
                },
            )
        except Exception as exc:
            yield _sse_event("error", {"detail": str(exc)})

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/planner/confirm")
async def planner_confirm(req: PlannerConfirmRequest) -> dict[str, Any]:
    """Resume a paused trip outline approval gate."""
    runner: Runner = app.state.runner
    app_name: str = app.state.agent_app_name

    confirm_part = types.Part(
        function_response=types.FunctionResponse(
            id=req.confirmation_call_id,
            name="adk_request_confirmation",
            response={
                "confirmed": req.confirmed,
                "payload": {"feedback": req.feedback},
            },
        )
    )
    run_kwargs: dict[str, Any] = {
        "user_id": req.user_id,
        "session_id": req.session_id,
        "new_message": types.Content(role="user", parts=[confirm_part]),
    }
    if req.invocation_id:
        run_kwargs["invocation_id"] = req.invocation_id

    events: list[Any] = []
    async for event in runner.run_async(**run_kwargs):
        events.append(event)

    # When the traveler rejects the outline with specific edits, ADK's
    # require_confirmation=True cancels the tool call without passing payload
    # feedback to the model. Immediately forward the traveler's revision request
    # as a new turn so the Coordinator updates TripProfile and regenerates a
    # fresh Trip Outline for approval.
    if not req.confirmed and req.feedback.strip():
        revision_prompt = (
            "I rejected the previous trip outline. Please update my trip plan with "
            f"these changes and prepare a revised trip outline for my approval: "
            f"{req.feedback.strip()}"
        )
        events = []
        async for event in runner.run_async(
            user_id=req.user_id,
            session_id=req.session_id,
            new_message=types.Content(
                role="user", parts=[types.Part.from_text(text=revision_prompt)]
            ),
        ):
            events.append(event)

    reply, pending_confirmation = _extract_event_details(events)
    snapshot = await _build_session_snapshot(
        runner, app_name, req.user_id, req.session_id
    )
    if not snapshot.get("pending_blueprint") and pending_confirmation:
        snapshot["pending_blueprint"] = _extract_blueprint_from_confirmation(
            pending_confirmation
        )
    return {
        "session_id": req.session_id,
        "reply": reply,
        "pending_confirmation": pending_confirmation,
        **snapshot,
    }


@app.post("/api/planner/confirm/stream")
async def planner_confirm_stream(req: PlannerConfirmRequest) -> StreamingResponse:
    """Stream plain-English progress while finalizing the approved itinerary."""
    runner: Runner = app.state.runner
    app_name: str = app.state.agent_app_name

    confirm_part = types.Part(
        function_response=types.FunctionResponse(
            id=req.confirmation_call_id,
            name="adk_request_confirmation",
            response={
                "confirmed": req.confirmed,
                "payload": {"feedback": req.feedback},
            },
        )
    )
    run_kwargs: dict[str, Any] = {
        "user_id": req.user_id,
        "session_id": req.session_id,
        "new_message": types.Content(role="user", parts=[confirm_part]),
    }
    if req.invocation_id:
        run_kwargs["invocation_id"] = req.invocation_id

    async def _generate() -> AsyncIterator[str]:
        events: list[Any] = []
        last_step: str | None = None
        initial = (
            "Building your final day-by-day schedule table..."
            if req.confirmed
            else "Updating your trip outline with your feedback..."
        )
        yield _sse_event("progress", {"step": initial})
        try:
            async for event in runner.run_async(**run_kwargs):
                events.append(event)
                step = _describe_event_in_plain_english(event)
                if step and step != last_step:
                    last_step = step
                    yield _sse_event("progress", {"step": step})

            if not req.confirmed and req.feedback.strip():
                revision_prompt = (
                    "I rejected the previous trip outline. Please update my trip plan "
                    f"with these changes and prepare a revised trip outline for my "
                    f"approval: {req.feedback.strip()}"
                )
                events = []
                yield _sse_event(
                    "progress",
                    {"step": "Applying your requested changes and rebuilding your outline..."},
                )
                async for event in runner.run_async(
                    user_id=req.user_id,
                    session_id=req.session_id,
                    new_message=types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=revision_prompt)],
                    ),
                ):
                    events.append(event)
                    step = _describe_event_in_plain_english(event)
                    if step and step != last_step:
                        last_step = step
                        yield _sse_event("progress", {"step": step})

            reply, pending_confirmation = _extract_event_details(events)
            snapshot = await _build_session_snapshot(
                runner, app_name, req.user_id, req.session_id
            )
            if not snapshot.get("pending_blueprint") and pending_confirmation:
                snapshot["pending_blueprint"] = _extract_blueprint_from_confirmation(
                    pending_confirmation
                )
            yield _sse_event(
                "done",
                {
                    "session_id": req.session_id,
                    "reply": reply,
                    "pending_confirmation": pending_confirmation,
                    **snapshot,
                },
            )
        except Exception as exc:
            yield _sse_event("error", {"detail": str(exc)})

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/planner/export-pdf")
async def planner_export_pdf(req: PlannerPdfExportRequest) -> Response:
    """Render the itinerary table into a downloadable PDF (cityname-fromdate-todate.pdf)."""
    profile = req.trip_profile or {}
    filename = build_itinerary_pdf_filename(
        destination=str(profile.get("destination", "trip")),
        start_date=str(profile.get("start_date", "")),
        end_date=str(profile.get("end_date", "")),
    )
    pdf_bytes = generate_itinerary_pdf_bytes(
        trip_title=req.trip_title,
        rows=req.rows,
        trip_profile=profile,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Pdf-Filename": filename,
        },
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
