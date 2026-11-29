"""Process-wide ADK session, memory, and artifact services shared by every serving surface.

Registered under ``shared://`` so the ADK web routes, the A2A path, and the
custom Travel Planner Web UI share one persistent instance.
"""

from __future__ import annotations

import functools
import os

from google.adk.artifacts import GcsArtifactService, InMemoryArtifactService
from google.adk.cli.service_registry import get_service_registry

from app.memory.services import build_memory_service, build_session_service

SESSION_SERVICE_URI = "shared://session"
MEMORY_SERVICE_URI = "shared://memory"
ARTIFACT_SERVICE_URI = "shared://artifact"


@functools.cache
def get_session_service():
    """Process-wide session service (local SQLite by default, Agent Engine in GCP)."""
    return build_session_service()


@functools.cache
def get_memory_service():
    """Process-wide cross-session memory service (local JSON or Vertex AI Memory Bank)."""
    return build_memory_service()


def agent_runtime_location() -> str:
    """Region for the session Agent Runtime; it doesn't support 'global'."""
    if location := os.environ.get("GOOGLE_CLOUD_AGENT_ENGINE_LOCATION"):
        return location
    location = os.environ.get("GOOGLE_CLOUD_LOCATION")
    if location and location != "global":
        return location
    return "us-central1"


@functools.cache
def get_artifact_service():
    """Process-wide artifact service: GCS when a bucket is set, else in-memory."""
    if bucket := os.environ.get("LOGS_BUCKET_NAME"):
        return GcsArtifactService(bucket_name=bucket)
    return InMemoryArtifactService()


_registry = get_service_registry()
_registry.register_session_service("shared", lambda uri, **kw: get_session_service())
_registry.register_memory_service("shared", lambda uri, **kw: get_memory_service())
_registry.register_artifact_service("shared", lambda uri, **kw: get_artifact_service())
