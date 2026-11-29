"""Dual-mode persistent session & cross-session memory services.

- Local-first (default):
  - Sessions: ADK `DatabaseSessionService` backed by SQLite (`sqlite+aiosqlite:///...`)
    so multi-turn travel planning state persists across server restarts.
  - Memory: `LocalPersistentMemoryService` (implements ADK `BaseMemoryService`)
    storing PII-scrubbed traveler preferences and session summaries in a local
    JSON store so `PreloadMemoryTool()` works across restarts with zero GCP cost.
- GCP production:
  - Sessions: `VertexAiSessionService` (Agent Platform Sessions).
  - Memory: `VertexAiMemoryBankService` configured with `get_memory_bank_config()`.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from google.adk.memory.base_memory_service import (
    BaseMemoryService,
    SearchMemoryResponse,
)
from google.adk.memory.memory_entry import MemoryEntry
from google.adk.sessions import (
    BaseSessionService,
    DatabaseSessionService,
    InMemorySessionService,
)
from google.adk.sessions.session import Session
from google.genai import types
from typing_extensions import override

from app.config.settings import AppSettings, get_settings
from app.memory.memory_config import get_memory_bank_config
from app.observability.logging import get_logger
from app.observability.pii import PiiRedactionService, get_pii_redactor


class LocalPersistentMemoryService(BaseMemoryService):
    """Persistent, PII-scrubbed local JSON implementation of ADK BaseMemoryService."""

    def __init__(
        self,
        storage_path: str | Path,
        redactor: PiiRedactionService | None = None,
    ) -> None:
        self._path = Path(storage_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._redactor = redactor or get_pii_redactor()
        self._logger = get_logger("local_memory_service")

    def _load_records(self) -> dict[str, list[dict[str, Any]]]:
        if not self._path.exists():
            return {}
        try:
            return json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_records(self, records: dict[str, list[dict[str, Any]]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(records, indent=2), encoding="utf-8")

    @override
    async def add_session_to_memory(self, session: Session) -> None:
        """Persist PII-scrubbed traveler preferences and key facts from a session."""
        key = f"{session.app_name}:{session.user_id}"
        records = self._load_records()
        user_entries = records.setdefault(key, [])

        extracted_facts: list[str] = []
        state = session.state or {}
        if dietary := state.get("user:dietary_restrictions"):
            extracted_facts.append(f"Dietary restrictions: {', '.join(dietary)}")
        if allergies := state.get("user:dietary_allergies"):
            extracted_facts.append(f"Food allergies (strict): {', '.join(allergies)}")
        if mobility := state.get("user:mobility_needs"):
            extracted_facts.append(f"Mobility needs: {', '.join(mobility)}")
        if pace := state.get("user:preferred_pace"):
            extracted_facts.append(f"Preferred travel pace: {pace}")

        # Also capture concise user turns if no structured profile yet.
        for evt in getattr(session, "events", []) or []:
            content = getattr(evt, "content", None)
            if content and getattr(content, "role", "") == "user" and content.parts:
                text = " ".join(
                    p.text for p in content.parts if getattr(p, "text", None)
                ).strip()
                if text:
                    extracted_facts.append(text[:300])

        if not extracted_facts:
            return

        now_iso = datetime.now(UTC).isoformat()
        existing_texts = {entry.get("text") for entry in user_entries}
        added = 0
        for fact in extracted_facts:
            scrubbed = self._redactor.redact_text(fact)
            if scrubbed and scrubbed not in existing_texts:
                user_entries.append(
                    {
                        "text": scrubbed,
                        "author": "user",
                        "timestamp": now_iso,
                        "session_id": session.id,
                    }
                )
                existing_texts.add(scrubbed)
                added += 1

        if added:
            self._save_records(records)
            self._logger.info(
                "local_memory_persisted",
                event_type="memory_write",
                user_id=session.user_id,
                facts_added=added,
            )

    @override
    async def search_memory(
        self, *, app_name: str, user_id: str, query: str
    ) -> SearchMemoryResponse:
        """Retrieve relevant persisted memories for a returning traveler."""
        key = f"{app_name}:{user_id}"
        records = self._load_records().get(key, [])
        if not records:
            return SearchMemoryResponse(memories=[])

        query_tokens = {tok.lower() for tok in query.split() if len(tok) > 2}
        scored: list[tuple[int, dict[str, Any]]] = []
        for rec in records:
            text_lower = str(rec.get("text", "")).lower()
            overlap = sum(1 for tok in query_tokens if tok in text_lower)
            # Always include structured preference entries (dietary/mobility/pace).
            is_pref = any(
                prefix in text_lower
                for prefix in ("dietary", "allergies", "mobility", "preferred travel pace")
            )
            if overlap > 0 or is_pref or not query_tokens:
                scored.append((overlap + (2 if is_pref else 0), rec))

        scored.sort(key=lambda item: item[0], reverse=True)
        memories = [
            MemoryEntry(
                content=types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=str(rec["text"]))],
                ),
                author=str(rec.get("author", "user")),
                timestamp=str(rec.get("timestamp", "")),
            )
            for _, rec in scored[:10]
        ]
        return SearchMemoryResponse(memories=memories)


def build_session_service(settings: AppSettings | None = None) -> BaseSessionService:
    """Create the configured ADK SessionService (SQLite, Agent Engine, or InMemory)."""
    cfg = settings or get_settings()
    logger = get_logger("session_service")

    if cfg.session_backend == "in_memory":
        return InMemorySessionService()

    if cfg.session_backend == "agent_engine" and cfg.has_real_gcp_project:
        agent_engine_id = os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ID")
        if agent_engine_id:
            from google.adk.sessions import VertexAiSessionService

            logger.info(
                "session_service_initialized",
                backend="vertex_ai_agent_engine",
                location=cfg.agent_engine_location,
            )
            return VertexAiSessionService(
                project=cfg.google_cloud_project,
                location=cfg.agent_engine_location,
                agent_engine_id=agent_engine_id,
            )

    # Local-first persistent SQLite database.
    db_path = Path(cfg.local_sqlite_db_path).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite+aiosqlite:///{db_path}"
    logger.info(
        "session_service_initialized",
        backend="sqlite",
        db_path=str(db_path),
    )
    return DatabaseSessionService(db_url=db_url)


def build_memory_service(settings: AppSettings | None = None) -> BaseMemoryService:
    """Create the configured ADK MemoryService (Local JSON or Vertex AI Memory Bank)."""
    cfg = settings or get_settings()
    logger = get_logger("memory_service")

    if cfg.session_backend == "agent_engine" and cfg.has_real_gcp_project:
        agent_engine_id = os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ID")
        if agent_engine_id:
            from google.adk.memory import VertexAiMemoryBankService

            mb_config = get_memory_bank_config()
            logger.info(
                "memory_service_initialized",
                backend="vertex_ai_memory_bank",
                location=cfg.agent_engine_location,
                has_memory_bank_config=mb_config is not None,
            )
            return VertexAiMemoryBankService(
                project=cfg.google_cloud_project,
                location=cfg.agent_engine_location,
                agent_engine_id=agent_engine_id,
            )

    return LocalPersistentMemoryService(storage_path=cfg.local_memory_db_path)
