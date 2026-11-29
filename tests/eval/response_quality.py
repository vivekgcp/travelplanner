"""Local LLM-as-judge for `custom_response_quality` (see eval_config.yaml)."""

import json
import threading
from typing import Any

from google import genai
from google.genai import types
from pydantic import BaseModel

_local = threading.local()


class _Verdict(BaseModel):
    score: int  # 1-5
    explanation: str


def _client() -> genai.Client:
    """One client per grading thread.

    The eval SDK grades cases on its own thread pool; this initialization runs once
    per thread. Avoids creating a new client for each eval case, which would re-do
    ADC and the TLS handshake every time. Each thread gets its own client, because
    google-auth freezes the SSL context after the first connection when a client
    certificate is present.
    """
    client = getattr(_local, "client", None)
    if client is None:
        # AI Studio (GEMINI_API_KEY) or Gemini platform (ADC).
        client = _local.client = genai.Client()
    return client


def _extract_hitl_confirmation(node: Any) -> dict[str, Any] | None:
    """Recursively locate an ADK `adk_request_confirmation` call inside agent_data."""
    if isinstance(node, dict):
        if node.get("name") == "adk_request_confirmation" and isinstance(
            node.get("args"), dict
        ):
            args = node["args"]
            orig = args.get("originalFunctionCall") or {}
            orig_args = orig.get("args") or {}
            bp = orig_args.get("blueprint_json")
            if isinstance(bp, str):
                try:
                    bp = json.loads(bp)
                except json.JSONDecodeError:
                    pass
            return {
                "paused_tool": orig.get("name", "unknown"),
                "blueprint": bp,
            }
        for value in node.values():
            found = _extract_hitl_confirmation(value)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _extract_hitl_confirmation(item)
            if found is not None:
                return found
    return None


def evaluate(instance):
    reference = instance.get("reference")
    agent_data = instance.get("agent_data")
    hitl = _extract_hitl_confirmation(agent_data)

    rubric = (
        "Grade the agent's final response on a 1-5 scale (1 poor, 5 excellent) for "
        "accuracy, relevance, and clarity."
    )
    if reference:
        rubric += (
            " The response should agree with the expected answer below; penalize "
            "factual disagreement with it."
        )
    if hitl is not None:
        rubric += (
            " IMPORTANT: This multi-agent system uses an explicit Human-in-the-Loop "
            "confirmation hook (`adk_request_confirmation`) that intentionally pauses "
            "execution with a structured Itinerary Blueprint before formatting the final "
            "table. When evaluating a trace that paused at `adk_request_confirmation`, "
            "judge the quality and completeness of the paused HITL blueprint and tool "
            "trajectory—do NOT penalize the raw ADK stream for ending at the confirmation "
            "hook instead of plain prose."
        )

    prompt = (
        f"You are an expert QA evaluator for an enterprise AI assistant. {rubric}\n"
        f"User Prompt: {instance.get('prompt', '')}\n"
        f"Final Response: {instance.get('response', '')}\n"
    )
    if hitl is not None:
        prompt += f"HITL Confirmation Pause Payload: {json.dumps(hitl, default=str)}\n"
    if reference:
        prompt += f"Expected Answer (ground truth): {reference}\n"
    prompt += f"Full Agent Trace: {agent_data}\n"

    response = _client().models.generate_content(
        model="gemini-3.8-flash",
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0,  # deterministic grading
            response_mime_type="application/json",
            response_schema=_Verdict,  # guaranteed schema-valid JSON
        ),
    )
    verdict = response.parsed
    if verdict is None:  # model returned nothing usable
        return {"score": 0, "explanation": response.text or ""}
    return {"score": max(1, min(5, verdict.score)), "explanation": verdict.explanation}
