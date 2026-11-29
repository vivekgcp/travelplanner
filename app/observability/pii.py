"""Active PII redaction for logging and memory pipelines.

Uses Google Cloud DLP (Sensitive Data Protection) when `ENABLE_CLOUD_DLP=true`
and a GCP project is configured, with a deterministic local regex scrubber as
an always-on fallback so sensitive user data (emails, phone numbers, credit
cards, SSNs, passport numbers, API keys) is never written to logs or memory.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from app.config.settings import AppSettings, get_settings

# Ordered regex rules: specific patterns first to avoid partial overlaps.
_PII_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "API_KEY",
        re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"),
        "[REDACTED_API_KEY]",
    ),
    (
        "CREDIT_CARD",
        re.compile(r"\b(?:\d[ -]*?){13,16}\b"),
        "[REDACTED_CREDIT_CARD]",
    ),
    (
        "EMAIL",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    (
        "SSN",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
        "[REDACTED_SSN]",
    ),
    (
        "PHONE",
        re.compile(
            r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)"
        ),
        "[REDACTED_PHONE]",
    ),
    (
        "PASSPORT",
        re.compile(r"\b(?:passport\s*(?:#|no\.?|number)?\s*[:=]?\s*)([A-Z0-9]{6,10})\b", re.IGNORECASE),
        "passport [REDACTED_PASSPORT]",
    ),
]


class PiiRedactionService:
    """Scrubs PII from free text and nested JSON/dict payloads."""

    def __init__(
        self,
        settings: AppSettings | None = None,
        dlp_client: Any | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._dlp_client = dlp_client

    def _get_dlp_client(self) -> Any | None:
        """Lazily initialize Google Cloud DLP client when enabled."""
        if self._dlp_client is not None:
            return self._dlp_client
        if not (
            self._settings.enable_cloud_dlp and self._settings.has_real_gcp_project
        ):
            return None
        try:
            from google.cloud import dlp_v2

            self._dlp_client = dlp_v2.DlpServiceClient()
            return self._dlp_client
        except Exception:
            return None

    def _redact_with_cloud_dlp(self, text: str) -> str | None:
        """Attempt Cloud DLP de-identification; returns None on fallback."""
        client = self._get_dlp_client()
        if client is None or not self._settings.has_real_gcp_project:
            return None
        parent = f"projects/{self._settings.google_cloud_project}"
        inspect_config = {
            "info_types": [
                {"name": "EMAIL_ADDRESS"},
                {"name": "PHONE_NUMBER"},
                {"name": "CREDIT_CARD_NUMBER"},
                {"name": "US_SOCIAL_SECURITY_NUMBER"},
                {"name": "PASSPORT"},
            ]
        }
        deidentify_config = {
            "info_type_transformations": {
                "transformations": [
                    {
                        "primitive_transformation": {
                            "replace_with_info_type_config": {}
                        }
                    }
                ]
            }
        }
        try:
            response = client.deidentify_content(
                request={
                    "parent": parent,
                    "deidentify_config": deidentify_config,
                    "inspect_config": inspect_config,
                    "item": {"value": text},
                }
            )
            return str(response.item.value)
        except Exception:
            return None

    def redact_text(self, text: str) -> str:
        """Redact PII from a string using Cloud DLP (if enabled) + regex fallback."""
        if not text:
            return text
        dlp_result = self._redact_with_cloud_dlp(text)
        sanitized = dlp_result if dlp_result is not None else text
        # Always run deterministic regex pass as defense-in-depth (also catches API keys).
        for _, pattern, replacement in _PII_PATTERNS:
            sanitized = pattern.sub(replacement, sanitized)
        return sanitized

    def redact_payload(self, payload: Any) -> Any:
        """Recursively redact PII across nested dicts, lists, tuples, and strings."""
        if isinstance(payload, str):
            return self.redact_text(payload)
        if isinstance(payload, dict):
            return {k: self.redact_payload(v) for k, v in payload.items()}
        if isinstance(payload, list):
            return [self.redact_payload(item) for item in payload]
        if isinstance(payload, tuple):
            return tuple(self.redact_payload(item) for item in payload)
        return payload


@lru_cache(maxsize=1)
def get_pii_redactor() -> PiiRedactionService:
    """Return the cached PiiRedactionService singleton."""
    return PiiRedactionService()
