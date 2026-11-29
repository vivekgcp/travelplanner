"""Secure secret retrieval via Google Cloud Secret Manager with local dev fallback.

Never hardcodes API keys or logs secret values. In GCP deployments, secrets are
fetched from Secret Manager using Application Default Credentials (ADC). In local
development without a configured GCP project, falls back to environment variables
loaded from a gitignored `.env` file.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from .settings import AppSettings, get_settings


class SecretNotFoundError(RuntimeError):
    """Raised when a required secret cannot be resolved from any backend."""


class SecretProvider:
    """Resolves application secrets from GCP Secret Manager or local env."""

    def __init__(
        self,
        settings: AppSettings | None = None,
        sm_client: Any | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._sm_client = sm_client
        self._cache: dict[str, str] = {}

    def _get_secret_manager_client(self) -> Any | None:
        """Lazily initialize the Google Cloud Secret Manager client."""
        if self._sm_client is not None:
            return self._sm_client
        if not self._settings.has_real_gcp_project:
            return None
        try:
            from google.cloud import secretmanager

            self._sm_client = secretmanager.SecretManagerServiceClient()
            return self._sm_client
        except Exception:
            return None

    def _fetch_from_secret_manager(
        self, secret_id: str, version: str = "latest"
    ) -> str | None:
        """Attempt to read a secret version payload from GCP Secret Manager."""
        client = self._get_secret_manager_client()
        if client is None or not self._settings.has_real_gcp_project:
            return None
        resource_name = (
            f"projects/{self._settings.google_cloud_project}"
            f"/secrets/{secret_id}/versions/{version}"
        )
        try:
            response = client.access_secret_version(
                request={"name": resource_name},
                timeout=5.0,
            )
            payload = response.payload.data.decode("utf-8").strip()
            return payload or None
        except Exception:
            return None

    def get_secret(
        self,
        secret_id: str,
        env_fallback: str | None = None,
        required: bool = False,
    ) -> str | None:
        """Retrieve a secret by Secret Manager ID, with optional env fallback.

        Args:
            secret_id: Secret Manager secret name (e.g. 'maps-mcp-api-key').
            env_fallback: Environment variable name to check if Secret Manager
                is unavailable (local dev).
            required: If True, raises SecretNotFoundError when unresolved.

        Returns:
            The resolved secret string, or None if optional and missing.
        """
        cache_key = f"{secret_id}:{env_fallback or ''}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        value = self._fetch_from_secret_manager(secret_id)
        if not value and env_fallback:
            env_val = os.getenv(env_fallback, "").strip()
            if env_val and not env_val.startswith("your-"):
                value = env_val

        if value:
            self._cache[cache_key] = value
            return value

        if required:
            raise SecretNotFoundError(
                f"Secret '{secret_id}' could not be resolved from GCP Secret Manager "
                f"or environment variable '{env_fallback}'."
            )
        return None

    def get_maps_api_key(self, required: bool = False) -> str | None:
        """Retrieve the restricted Google Maps Grounding MCP API key."""
        return self.get_secret(
            secret_id=self._settings.maps_api_key_secret_name,
            env_fallback="MAPS_API_KEY",
            required=required,
        )

    def clear_cache(self) -> None:
        """Clear in-memory secret cache (useful for testing or rotation)."""
        self._cache.clear()


@lru_cache(maxsize=1)
def get_secret_provider() -> SecretProvider:
    """Return the cached SecretProvider singleton."""
    return SecretProvider()
