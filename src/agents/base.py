"""Shared agent scaffolding + the data structures passed between agents."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..config import ModelClient
from ..iq.foundry_iq import Citation


@dataclass
class LearnerProfile:
    learner_id: str
    employee_id: str
    team_id: str
    role: str
    certification: str
    practice_score_avg: float
    hours_studied: float
    exam_outcome: str = ""  # most recent prior exam attempt ("Pass"/"Fail"); historical signal
    completed_certs: list[str] = field(default_factory=list)  # certs already held (prereq checks)


@dataclass
class AgentResult:
    """Uniform result envelope so the orchestrator can route + render any agent."""

    agent: str
    summary: str
    data: dict = field(default_factory=dict)
    citations: list[Citation] = field(default_factory=list)


class Agent:
    """Base agent. Subclasses implement run() and use _narrate() for the text layer."""

    name = "agent"
    system_prompt = "You are a helpful enterprise learning agent."

    def __init__(self, model: ModelClient):
        self.model = model

    def _narrate(self, brief: str) -> str:
        """Pass a pre-structured brief through the model client (real LLM or mock)."""
        return self.model.complete(self.system_prompt, brief, agent=self.name)
