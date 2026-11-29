"""Pytest configuration for fast, offline-safe unit tests.

Forces mock Maps mode and disables live GCP network calls during unit test
imports even when a developer's local `.env` has `MAPS_MCP_MODE=live`.
"""

from __future__ import annotations

import os

# Must run before any test module imports `app.agent` or `app.fast_api_app`.
os.environ["MAPS_MCP_MODE"] = "mock"
os.environ["SESSION_BACKEND"] = "in_memory"
os.environ["ENABLE_CLOUD_TRACE"] = "false"
os.environ["ENABLE_CLOUD_DLP"] = "false"
os.environ["ENABLE_MODEL_ARMOR"] = "false"
