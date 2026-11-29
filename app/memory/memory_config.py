"""Vertex AI Memory Bank topic configuration for GCP production deployments.

Adapted from the canonical `cross-session-memory` ADK recipe. Declares which
managed memory topics Vertex AI Memory Bank extracts and consolidates across
sessions (dietary preferences, mobility needs, kids/seniors pacing, explicit
traveler instructions).
"""

from __future__ import annotations

from typing import Any


def get_memory_bank_config() -> Any | None:
    """Build ReasoningEngineContextSpecMemoryBankConfig when vertexai is available."""
    try:
        from vertexai._genai.types import (
            ManagedTopicEnum,
        )
        from vertexai._genai.types import (
            MemoryBankCustomizationConfig as CustomizationConfig,
        )
        from vertexai._genai.types import (
            MemoryBankCustomizationConfigMemoryTopic as MemoryTopic,
        )
        from vertexai._genai.types import (
            MemoryBankCustomizationConfigMemoryTopicManagedMemoryTopic as ManagedMemoryTopic,
        )
        from vertexai._genai.types import (
            ReasoningEngineContextSpecMemoryBankConfig as MemoryBankConfig,
        )
    except Exception:
        return None

    return MemoryBankConfig(
        customization_configs=[
            CustomizationConfig(
                memory_topics=[
                    MemoryTopic(
                        managed_memory_topic=ManagedMemoryTopic(
                            managed_topic_enum=ManagedTopicEnum.USER_PERSONAL_INFO,
                        ),
                    ),
                    MemoryTopic(
                        managed_memory_topic=ManagedMemoryTopic(
                            managed_topic_enum=ManagedTopicEnum.USER_PREFERENCES,
                        ),
                    ),
                    MemoryTopic(
                        managed_memory_topic=ManagedMemoryTopic(
                            managed_topic_enum=ManagedTopicEnum.EXPLICIT_INSTRUCTIONS,
                        ),
                    ),
                ],
            ),
        ],
    )
