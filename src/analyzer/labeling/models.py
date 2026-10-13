from dataclasses import dataclass
from typing import Protocol


class LLMProvider(Protocol):
    """LLM provider protocol for text generation."""

    async def generate(self, system: str, user: str) -> str:
        """Generate text from system and user prompts."""
        ...


@dataclass
class Label:
    """Represents a fault category label.

    不含 confidence：LLM 自评置信度未校准，不值得参考（同 #67 删根因置信度，
    本处一并移除标签自评置信度）。
    """

    name: str
    category: str
    description: str = ""


@dataclass
class LabelGenerationResult:
    """Result of label generation for a task cluster."""

    cluster_id: int
    labels: list[Label]
    summary: str
    reasoning: str
