"""Unit tests for Phase 3: custom tools, Maps MCP fallback, HITL approval, and persistent/async memory."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from google.adk.events import Event
from google.adk.sessions import DatabaseSessionService
from google.adk.sessions.session import Session
from google.genai import types

from app.config.settings import AppSettings
from app.memory.async_consolidation import (
    await_pending_memory_tasks,
    schedule_async_memory_consolidation,
)
from app.memory.services import (
    LocalPersistentMemoryService,
    build_session_service,
)
from app.tools.hitl_approval import (
    itinerary_blueprint_approval_tool,
    submit_itinerary_blueprint_for_approval,
)
from app.tools.itinerary_export import export_tabular_itinerary_artifact
from app.tools.maps_mcp import (
    build_maps_tools,
    compute_route_distance_via_maps_mock,
    search_places_via_maps_mock,
)
from app.tools.schedule_audit import (
    calculate_day_budget_and_schedule_audit,
    check_attraction_opening_hours_for_date,
)
from app.tools.trip_profile import capture_traveler_trip_profile


class TestMapsMcpAndMockTools:
    def test_build_maps_tools_uses_mock_mode_without_api_key(self) -> None:
        tools = build_maps_tools(settings=AppSettings(maps_mcp_mode="mock"))
        assert len(tools) == 2
        res = search_places_via_maps_mock(
            destination="San Diego, CA",
            category_query="vegan restaurant",
            dietary_filter="vegan",
        )
        assert res["status"] == "success"
        assert len(res["places"]) >= 1
        assert all("vegan" in p["dietary_options"] for p in res["places"])

    def test_route_distance_mock_and_guided_error(self) -> None:
        ok = compute_route_distance_via_maps_mock("Gaslamp Hotel", "San Diego Zoo", "drive")
        assert ok["status"] == "success"
        assert ok["distance_km"] > 0

        err = compute_route_distance_via_maps_mock("Hotel", "Zoo", "teleport")
        assert err["status"] == "error"
        assert err["error_code"] == "UNSUPPORTED_TRAVEL_MODE"


class TestTripProfileAndScheduleAuditTools:
    def test_capture_trip_profile_and_guided_error(self) -> None:
        ctx = SimpleNamespace(state={})
        ok = capture_traveler_trip_profile(
            destination="San Diego, CA",
            stay_location="Gaslamp Quarter",
            start_date="2026-06-12",
            end_date="2026-06-14",
            total_budget=900.0,
            currency="USD",
            adults=2,
            kids_ages=[6],
            seniors=1,
            mobility_needs=["minimal stairs"],
            stroller_needed=True,
            interests=["zoo", "museums"],
            dietary_restrictions=["vegetarian"],
            dietary_allergies=["peanuts"],
            dining_notes="casual",
            tool_context=ctx,
        )
        assert ok["status"] == "success"
        assert ok["duration_days"] == 3
        assert ok["recommended_pace"] == "relaxed"
        assert ctx.state["user:dietary_allergies"] == ["peanuts"]

        bad = capture_traveler_trip_profile(
            destination="San Diego, CA",
            stay_location="Gaslamp",
            start_date="2026-06-20",
            end_date="2026-06-14",
            total_budget=900.0,
            currency="USD",
            adults=2,
            kids_ages=[],
            seniors=0,
            mobility_needs=[],
            stroller_needed=False,
            interests=["parks"],
            dietary_restrictions=[],
            dietary_allergies=[],
            dining_notes="",
            tool_context=ctx,
        )
        assert bad["status"] == "error"
        assert bad["error_code"] == "INVALID_TRIP_PROFILE"

    def test_check_opening_hours_flags_closed_day(self) -> None:
        # 2026-06-15 is a Monday
        closed = check_attraction_opening_hours_for_date(
            place_name="Balboa Park Botanical Building",
            target_date="2026-06-15",
            open_days=["Tuesday", "Wednesday", "Friday", "Saturday", "Sunday"],
            opening_hours_summary="10:00-16:00 (Closed Mondays & Thursdays)",
        )
        assert closed["status"] == "error"
        assert closed["error_code"] == "VENUE_CLOSED_ON_TARGET_DAY"

        # 2026-06-16 is a Tuesday
        open_res = check_attraction_opening_hours_for_date(
            place_name="Balboa Park Botanical Building",
            target_date="2026-06-16",
            open_days=["Tuesday", "Wednesday", "Friday", "Saturday", "Sunday"],
            opening_hours_summary="10:00-16:00",
        )
        assert open_res["status"] == "success"
        assert open_res["weekday"] == "Tuesday"

    def test_budget_and_pacing_audit(self) -> None:
        ctx = SimpleNamespace(
            state={
                "trip_profile": {
                    "total_budget": 300.0,
                    "currency": "USD",
                    "group": {"recommended_max_attractions_per_day": 2},
                }
            }
        )
        stops = [
            {"day_number": 1, "place_name": "Zoo", "category": "attraction", "estimated_cost": 150.0},
            {"day_number": 1, "place_name": "Cafe", "category": "restaurant", "estimated_cost": 80.0},
            {"day_number": 1, "place_name": "Museum", "category": "museum", "estimated_cost": 90.0},
            {"day_number": 1, "place_name": "Park", "category": "park", "estimated_cost": 0.0},
        ]
        audit = calculate_day_budget_and_schedule_audit(json.dumps(stops), ctx)
        assert audit["status"] == "success"
        assert audit["total_estimated_cost"] == 320.0
        assert audit["is_within_budget"] is False
        assert len(audit["pacing_warnings"]) == 1


class TestHitlAndTabularExport:
    def test_hitl_blueprint_pause_and_approval(self) -> None:
        assert itinerary_blueprint_approval_tool._require_confirmation is True
        bp_json = json.dumps(
            {
                "destination": "San Diego",
                "stay_location": "Gaslamp",
                "total_days": 1,
                "total_budget": 400.0,
                "estimated_total_cost": 280.0,
                "currency": "USD",
                "pacing_summary": "Relaxed pace for kids & seniors",
                "dietary_summary": "Vegetarian & peanut-free",
                "days": [
                    {
                        "day_number": 1,
                        "date_str": "2026-06-12",
                        "weekday": "Friday",
                        "theme": "Balboa Park",
                        "planned_attractions": ["San Diego Zoo"],
                        "planned_meals": ["Cafe Gratitude"],
                        "estimated_day_cost": 280.0,
                        "max_leg_distance_km": 3.8,
                    }
                ],
            }
        )
        requested = []
        ctx_pause = SimpleNamespace(
            state={},
            tool_confirmation=None,
            request_confirmation=lambda **kw: requested.append(kw),
        )
        paused = submit_itinerary_blueprint_for_approval(bp_json, ctx_pause)
        assert paused["status"] == "pending_confirmation"
        assert len(requested) == 1

        ctx_approved = SimpleNamespace(
            state={},
            tool_confirmation=SimpleNamespace(confirmed=True, payload={}),
        )
        approved = submit_itinerary_blueprint_for_approval(bp_json, ctx_approved)
        assert approved["status"] == "approved"
        assert "approved_itinerary_blueprint" in ctx_approved.state

    @pytest.mark.asyncio
    async def test_export_tabular_itinerary_artifact(self) -> None:
        saved: list[str] = []

        async def _save(name: str, part: types.Part) -> int:
            saved.append(name)
            return 0

        ctx = SimpleNamespace(
            state={"trip_profile": {"currency": "USD"}},
            save_artifact=_save,
        )
        rows = [
            {
                "day_number": 1,
                "date_str": "2026-06-12",
                "weekday": "Friday",
                "time_slot": "09:30 - 12:30",
                "place_name": "San Diego Zoo",
                "category": "Attraction",
                "opening_hours": "09:00-17:00",
                "open_days": "Daily",
                "distance_from_previous": "3.8 km from Gaslamp",
                "travel_time_minutes": 12,
                "estimated_cost": 216.0,
                "running_budget_remaining": 684.0,
                "group_and_dietary_notes": "Bus tour for seniors; stroller-friendly",
            }
        ]
        res = await export_tabular_itinerary_artifact(
            rows_json=json.dumps(rows),
            trip_title="San Diego Family Plan",
            tool_context=ctx,
        )
        assert res["status"] == "success"
        assert saved == ["tabular_itinerary.md"]
        assert "| Time Slot |" in res["markdown"]
        assert "San Diego Zoo" in res["markdown"]


class TestPersistentAndAsyncMemory:
    @pytest.mark.asyncio
    async def test_sqlite_session_service_persists_state(self, tmp_path: Path) -> None:
        db_file = tmp_path / "sessions.db"
        svc = build_session_service(
            AppSettings(session_backend="sqlite", local_sqlite_db_path=str(db_file))
        )
        assert isinstance(svc, DatabaseSessionService)
        created = await svc.create_session(
            app_name="app", user_id="u1", state={"trip_city": "Kyoto"}
        )
        loaded = await svc.get_session(
            app_name="app", user_id="u1", session_id=created.id
        )
        assert loaded is not None
        assert loaded.state["trip_city"] == "Kyoto"

    @pytest.mark.asyncio
    async def test_local_persistent_memory_scrubs_pii_and_recalls(
        self, tmp_path: Path
    ) -> None:
        mem_file = tmp_path / "memory.json"
        mem = LocalPersistentMemoryService(storage_path=mem_file)
        session = Session(
            id="s1",
            app_name="app",
            user_id="traveler-1",
            state={
                "user:dietary_restrictions": ["vegetarian"],
                "user:dietary_allergies": ["peanuts"],
                "user:preferred_pace": "relaxed",
            },
            events=[
                Event(
                    author="user",
                    content=types.Content(
                        role="user",
                        parts=[
                            types.Part.from_text(
                                text="My email is private@example.com and I love quiet museums."
                            )
                        ],
                    ),
                )
            ],
        )
        await mem.add_session_to_memory(session)
        raw_disk = mem_file.read_text(encoding="utf-8")
        assert "private@example.com" not in raw_disk
        assert "[REDACTED_EMAIL]" in raw_disk

        # New instance simulates server restart
        reloaded = LocalPersistentMemoryService(storage_path=mem_file)
        res = await reloaded.search_memory(
            app_name="app", user_id="traveler-1", query="vegetarian museums"
        )
        assert len(res.memories) >= 2

    @pytest.mark.asyncio
    async def test_async_memory_consolidation_runs_non_blocking(self) -> None:
        called = False

        async def _fake_add_session() -> None:
            nonlocal called
            called = True

        ctx = SimpleNamespace(add_session_to_memory=_fake_add_session)
        await schedule_async_memory_consolidation(ctx)
        await await_pending_memory_tasks()
        assert called is True
