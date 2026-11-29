"""Unit tests for Phase 4: multi-agent topology, ADK App config, and FastAPI Web UI."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from google.adk.agents import LoopAgent, ParallelAgent, SequentialAgent
from google.adk.tools.preload_memory_tool import PreloadMemoryTool

from app.agent import app as adk_app
from app.agent import root_agent
from app.fast_api_app import app as fastapi_app
from app.sub_agents.planning import RefinementEscalationChecker


class TestMultiAgentTopologyAndAppConfig:
    def test_app_name_and_root_agent_wiring(self) -> None:
        assert adk_app.name == "app"
        assert root_agent.name == "travel_planner"
        assert adk_app.resumability_config is not None
        assert adk_app.resumability_config.is_resumable is True
        assert adk_app.events_compaction_config is not None
        assert adk_app.context_cache_config is not None
        assert len(adk_app.plugins) == 5

        plugin_names = [p.name for p in adk_app.plugins]
        assert "pii_redaction_plugin" in plugin_names
        assert "safety_and_policy_guardrail" in plugin_names
        assert "maps_cost_guardrail" in plugin_names
        assert "observability_plugin" in plugin_names
        # ObservabilityPlugin must precede MapsCostGuardrailPlugin so short-circuited
        # cache hits and quota-capped calls still record tool_intent & call_id.
        assert plugin_names.index("observability_plugin") < plugin_names.index(
            "maps_cost_guardrail"
        )

        assert any(isinstance(t, PreloadMemoryTool) for t in root_agent.tools)
        assert root_agent.after_agent_callback is not None

    def test_sequential_parallel_loop_and_model_routing(self) -> None:
        assert len(root_agent.sub_agents) == 1
        pipeline = root_agent.sub_agents[0]
        assert isinstance(pipeline, SequentialAgent)
        assert pipeline.name == "itinerary_planning_pipeline"

        parallel_research, refinement_loop, blueprint_approver = pipeline.sub_agents
        assert isinstance(parallel_research, ParallelAgent)
        assert len(parallel_research.sub_agents) == 2

        assert isinstance(refinement_loop, LoopAgent)
        architect, critic, checker = refinement_loop.sub_agents
        assert architect.name == "itinerary_architect_agent"
        assert architect.model.model == "gemini-4-hydrogen"
        assert critic.name == "itinerary_policy_critic_agent"
        assert critic.model.model == "gemini-3.8-flash"
        assert isinstance(checker, RefinementEscalationChecker)
        assert blueprint_approver.name == "blueprint_approval_agent"
        tool_names = {getattr(t, "name", "") for t in blueprint_approver.tools}
        assert "tabular_itinerary_formatter_agent" in tool_names

    @pytest.mark.asyncio
    async def test_refinement_escalation_checker_pass_and_fail(self) -> None:
        checker = RefinementEscalationChecker(name="checker")

        ctx_fail = SimpleNamespace(
            session=SimpleNamespace(state={"policy_critique": {"grade": "fail"}})
        )
        events_fail = [e async for e in checker._run_async_impl(ctx_fail)]
        assert len(events_fail) == 1
        assert not getattr(events_fail[0].actions, "escalate", False)

        ctx_pass = SimpleNamespace(
            session=SimpleNamespace(state={"policy_critique": {"grade": "pass"}})
        )
        events_pass = [e async for e in checker._run_async_impl(ctx_pass)]
        assert len(events_pass) == 1
        assert events_pass[0].actions.escalate is True


class TestWebUiAndFastApiRoutes:
    def test_planner_ui_and_health_endpoints(self) -> None:
        client = TestClient(fastapi_app)
        health = client.get("/api/planner/health")
        assert health.status_code == 200
        body = health.json()
        assert body["status"] == "ok"
        assert body["flash_model"] == "gemini-3.8-flash"
        assert body["pro_model"] == "gemini-4-hydrogen"

        page = client.get("/planner")
        assert page.status_code == 200
        assert "WanderPlan Concierge" in page.text
        assert "Review Your Trip Outline" in page.text
        assert "Hey there, traveler!" in page.text
        assert "Human-in-the-Loop" not in page.text
        assert "Load Saved Trip" not in page.text

        # Verify PDF export returns a valid PDF named cityname-fromdate-todate.pdf
        pdf_resp = client.post(
            "/api/planner/export-pdf",
            json={
                "trip_title": "San Diego Family Itinerary",
                "trip_profile": {
                    "destination": "San Diego, CA",
                    "stay_location": "Gaslamp Quarter",
                    "start_date": "2026-06-12",
                    "end_date": "2026-06-14",
                    "total_budget": 900.0,
                    "currency": "USD",
                },
                "rows": [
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
                        "estimated_cost": 340.0,
                        "running_budget_remaining": 560.0,
                        "group_and_dietary_notes": "Bus tour for seniors; kid-friendly",
                    }
                ],
            },
            headers={"Origin": "http://localhost:8000"},
        )
        assert pdf_resp.status_code == 200
        assert pdf_resp.headers["content-type"] == "application/pdf"
        assert pdf_resp.headers["x-pdf-filename"] == "san-diego-2026-06-12-2026-06-14.pdf"
        assert pdf_resp.content.startswith(b"%PDF-")

        # Regression guard: POST from localhost or forwarded web-preview origin must not 403
        for origin in ("http://localhost:8000", "https://8000-preview.example.dev"):
            bad_payload = client.post(
                "/api/planner/chat",
                json={"message": ""},
                headers={"Origin": origin},
            )
            assert bad_payload.status_code == 422  # Passed origin check, hit Pydantic min_length=1

    def test_extract_event_details_filters_critic_json_and_parses_hitl_blueprint(
        self,
    ) -> None:
        import json

        from google.genai import types

        from app.fast_api_app import (
            _extract_blueprint_from_confirmation,
            _extract_event_details,
        )

        bp = {
            "destination": "San Diego, CA",
            "stay_location": "Gaslamp Quarter",
            "total_days": 3,
            "total_budget": 900.0,
            "estimated_total_cost": 750.0,
            "currency": "USD",
            "pacing_summary": "Relaxed",
            "dietary_summary": "Vegetarian",
            "days": [],
        }
        events = [
            SimpleNamespace(
                author="itinerary_policy_critic_agent",
                content=types.Content(
                    role="model",
                    parts=[types.Part.from_text(text='{"grade":"pass","score_out_of_10":10}')],
                ),
            ),
            SimpleNamespace(
                author="blueprint_approval_agent",
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                id="adk-confirm-1",
                                name="adk_request_confirmation",
                                args={
                                    "originalFunctionCall": {
                                        "name": "submit_itinerary_blueprint_for_approval",
                                        "args": {"blueprint_json": json.dumps(bp)},
                                    }
                                },
                            )
                        )
                    ],
                ),
            ),
        ]
        reply, pending = _extract_event_details(events)
        assert "grade" not in reply
        assert "trip outline" in reply.lower()
        assert pending is not None
        assert pending["call_id"] == "adk-confirm-1"
        parsed_bp = _extract_blueprint_from_confirmation(pending)
        assert parsed_bp is not None
        assert parsed_bp["destination"] == "San Diego, CA"
