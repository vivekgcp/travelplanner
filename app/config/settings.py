"""Typed application settings loaded from environment variables and .env."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    """Centralized, validated configuration for the Travel Itinerary Planner."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Google Cloud / Vertex AI
    google_genai_use_enterprise: bool = Field(
        default=True,
        description="Whether to use Vertex AI / Gemini Enterprise endpoints.",
    )
    google_cloud_project: str = Field(
        default="",
        description="GCP project ID (used for Vertex AI, Secret Manager, DLP, Trace).",
    )
    google_cloud_location: str = Field(
        default="global",
        description="Model endpoint location (global recommended for latest Gemini models).",
    )
    agent_engine_location: str = Field(
        default="us-central1",
        description="Regional GCP location for Agent Engine Sessions & Memory Bank.",
    )

    # Strategic Model Routing
    flash_model_id: str = Field(
        default="gemini-3.8-flash",
        description="Fast/efficient model for intake, research, critique, compaction, and formatting.",
    )
    pro_model_id: str = Field(
        default="gemini-4-hydrogen",
        description="High-reasoning Pro model for multi-constraint spatial-temporal itinerary planning.",
    )

    # Google Maps Grounding MCP Server
    maps_mcp_mode: Literal["live", "mock"] = Field(
        default="live",
        description="'live' connects to Google Maps Grounding MCP; 'mock' uses deterministic local fixtures for CI/evals.",
    )
    maps_mcp_url: str = Field(
        default="https://mapstools.googleapis.com/mcp",
        description="Managed Google Maps Grounding MCP streamable HTTP endpoint.",
    )
    maps_api_key_secret_name: str = Field(
        default="maps-mcp-api-key",
        description="GCP Secret Manager secret ID holding the restricted Maps MCP API key.",
    )
    maps_max_calls_per_session: int = Field(
        default=12,
        ge=1,
        le=100,
        description="Hard circuit-breaker limit on Maps MCP tool calls per user session.",
    )
    maps_max_calls_per_turn: int = Field(
        default=4,
        ge=1,
        le=20,
        description="Hard circuit-breaker limit on Maps MCP tool calls per single turn.",
    )

    # Persistence & Memory
    session_backend: Literal["sqlite", "agent_engine", "in_memory"] = Field(
        default="sqlite",
        description="Session persistence backend: local SQLite (default), GCP Agent Engine, or in-memory.",
    )
    local_sqlite_db_path: str = Field(
        default="./data/travel_planner_sessions.db",
        description="SQLite database path for persistent local sessions.",
    )
    local_memory_db_path: str = Field(
        default="./data/travel_planner_memory.json",
        description="Local JSON file path for cross-session traveler preference memory.",
    )

    # Observability, Privacy & Guardrails
    log_level: str = Field(default="INFO", description="Root structured log level.")
    enable_cloud_trace: bool = Field(
        default=False,
        description="Export OpenTelemetry spans to Google Cloud Trace (uses console/in-memory locally when false).",
    )
    enable_cloud_dlp: bool = Field(
        default=False,
        description="Use Google Cloud DLP for PII de-identification when true; always falls back to local regex scrubber.",
    )
    enable_model_armor: bool = Field(
        default=False,
        description="Enable Google Cloud Model Armor sanitization in SafetyAndPolicyGuardrailPlugin.",
    )
    model_armor_location: str = Field(
        default="us-central1",
        description="Regional endpoint for Model Armor (must be a region, not 'global').",
    )
    model_armor_template_id: str = Field(
        default="",
        description="Model Armor template ID when enable_model_armor=true.",
    )

    @property
    def has_real_gcp_project(self) -> bool:
        """Return True when a non-placeholder GCP project ID is configured."""
        return bool(
            self.google_cloud_project
            and self.google_cloud_project != "your-gcp-project-id"
        )


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Return the cached application settings singleton."""
    return AppSettings()
