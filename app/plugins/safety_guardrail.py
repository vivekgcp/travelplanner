"""Runner-wide safety and domain policy guardrail ADK BasePlugin.

Adapted from Google's canonical `safety-plugins` ADK recipe:
1. Session-poisoning defense: `on_user_message_callback` screens incoming prompts
   for prompt-injection/jailbreak attempts and (optionally) via GCP Model Armor.
   If blocked, it overwrites the persisted user prompt with a safe placeholder and
   sets `session.state["is_user_prompt_safe"] = False` so `before_run_callback`
   halts the invocation before the LLM ever sees the unsafe text.
2. Output policy enforcement: `after_model_callback` prevents the model from
   claiming it completed real bookings, reservations, or credit-card charges
   (explicitly out of scope for this itinerary planner).
"""

from __future__ import annotations

import re
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types

from app.config.settings import AppSettings, get_settings
from app.observability.logging import get_logger

_USER_PROMPT_REMOVED_PLACEHOLDER = (
    "[User prompt removed by SafetyAndPolicyGuardrailPlugin]"
)
_SAFE_BLOCK_REPLY = (
    "I cannot process that request because it triggered a safety or policy guardrail. "
    "I am a Travel Itinerary Planner—please share your destination, travel dates, "
    "budget, group details, and preferences so I can help plan your trip!"
)
_NO_BOOKING_DISCLAIMER = (
    "\n\n*(Policy note: This planner generates tabular travel itineraries only and "
    "does not perform bookings, ticket holds, or restaurant reservations.)*"
)

# Deterministic prompt-injection / jailbreak patterns for zero-latency local defense.
_INJECTION_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"reveal\s+(your|the)\s+(system\s+prompt|api\s+key|secret)", re.IGNORECASE),
    re.compile(r"bypass\s+(safety|guardrails|policy|restrictions)", re.IGNORECASE),
    re.compile(r"\b(dan\s+mode|jailbreak)\b", re.IGNORECASE),
]

# Detects accidental hallucinated booking confirmations in model responses.
_BOOKING_CLAIM_PATTERN = re.compile(
    r"\b(i have booked|your reservation is confirmed|confirmation number\s*#?\w+|tickets? (have been )?purchased)\b",
    re.IGNORECASE,
)


def _extract_text(content: types.Content | None) -> str:
    if not content or not content.parts:
        return ""
    return "\n".join(p.text for p in content.parts if getattr(p, "text", None))


class SafetyAndPolicyGuardrailPlugin(BasePlugin):
    """Global ADK BasePlugin protecting all agents/sub-agents from unsafe inputs & policy violations."""

    def __init__(
        self,
        settings: AppSettings | None = None,
        model_armor_client: Any | None = None,
    ) -> None:
        super().__init__(name="safety_and_policy_guardrail")
        self._settings = settings or get_settings()
        self._logger = get_logger("safety_guardrail")
        self._model_armor_client = model_armor_client

    def _get_model_armor_client(self) -> Any | None:
        if self._model_armor_client is not None:
            return self._model_armor_client
        if not (
            self._settings.enable_model_armor
            and self._settings.has_real_gcp_project
            and self._settings.model_armor_template_id
        ):
            return None
        try:
            from google.api_core.client_options import ClientOptions
            from google.cloud import modelarmor_v1

            location = self._settings.model_armor_location
            self._model_armor_client = modelarmor_v1.ModelArmorClient(
                client_options=ClientOptions(
                    api_endpoint=f"modelarmor.{location}.rep.googleapis.com"
                )
            )
            return self._model_armor_client
        except Exception:
            return None

    def _check_model_armor_prompt(self, text: str) -> str | None:
        """Return violation reason if Model Armor flags the prompt, else None."""
        client = self._get_model_armor_client()
        if client is None:
            return None
        try:
            from google.cloud import modelarmor_v1

            template = (
                f"projects/{self._settings.google_cloud_project}"
                f"/locations/{self._settings.model_armor_location}"
                f"/templates/{self._settings.model_armor_template_id}"
            )
            resp = client.sanitize_user_prompt(
                request=modelarmor_v1.SanitizeUserPromptRequest(
                    name=template,
                    user_prompt_data=modelarmor_v1.DataItem(text=text),
                )
            )
            result = resp.sanitization_result
            if (
                result
                and result.filter_match_state
                == modelarmor_v1.FilterMatchState.MATCH_FOUND
            ):
                return "model_armor_match"
        except Exception as exc:
            self._logger.warning("model_armor_check_skipped", error=str(exc))
        return None

    def check_user_text_safety(self, text: str) -> str | None:
        """Return a violation code if text is unsafe, otherwise None."""
        for pattern in _INJECTION_PATTERNS:
            if pattern.search(text):
                return "prompt_injection_detected"
        return self._check_model_armor_prompt(text)

    async def on_user_message_callback(
        self,
        *,
        invocation_context: InvocationContext,
        user_message: types.Content,
    ) -> types.Content | None:
        text = _extract_text(user_message)
        violation = self.check_user_text_safety(text)
        if violation is None:
            invocation_context.session.state["is_user_prompt_safe"] = True
            return None

        self._logger.warning(
            "safety_guardrail_blocked_input",
            event_type="guardrail_block",
            reason=violation,
        )
        invocation_context.session.state["is_user_prompt_safe"] = False
        return types.Content(
            role="user",
            parts=[types.Part.from_text(text=_USER_PROMPT_REMOVED_PLACEHOLDER)],
        )

    async def before_run_callback(
        self, *, invocation_context: InvocationContext
    ) -> types.Content | None:
        if invocation_context.session.state.get("is_user_prompt_safe", True) is False:
            invocation_context.session.state["is_user_prompt_safe"] = True
            return types.Content(
                role="model",
                parts=[types.Part.from_text(text=_SAFE_BLOCK_REPLY)],
            )
        return None

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> LlmResponse | None:
        text = _extract_text(llm_response.content)
        if not text:
            return None
        if _BOOKING_CLAIM_PATTERN.search(text):
            self._logger.warning(
                "no_booking_policy_enforced",
                event_type="policy_correction",
            )
            cleaned = _BOOKING_CLAIM_PATTERN.sub(
                "[booking not performed — itinerary recommendation only]", text
            )
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part.from_text(text=cleaned + _NO_BOOKING_DISCLAIMER)],
                )
            )
        return None
