"""Agents package and shared agent result types."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List


def now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


@dataclass
class AgentExecutionRecord:
    """Structured execution record captured for each step in the agentic pipeline."""

    agent_name: str
    status: str  # DONE | SKIPPED | FAILED | WARNING
    started_at: str
    ended_at: str
    duration_ms: float
    iteration: int = 1
    summary: str = ""
    issues: List[Dict[str, Any]] = field(default_factory=list)
    corrections: List[Dict[str, Any]] = field(default_factory=list)
    output: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "agent_name": self.agent_name,
            "status": self.status,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "duration_ms": round(self.duration_ms, 2),
            "iteration": self.iteration,
            "summary": self.summary,
            "issues": self.issues,
            "corrections": self.corrections,
            "output": self.output,
        }
