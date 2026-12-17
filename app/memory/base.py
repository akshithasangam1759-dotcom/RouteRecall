"""The memory interface the copilot depends on. Production uses Hindsight; tests and the
offline simulator use LocalMemory, which mimics the same contract."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from ..models import MemoryHit, Outcome, OutcomeRecord, slug


def parse_record(tags: list[str], metadata: dict | None) -> OutcomeRecord | None:
    """Rebuild a structured outcome from a stored document's tags/metadata."""
    t: dict[str, str] = {}
    for tag in tags or []:
        if ":" in tag:
            k, v = tag.split(":", 1)
            t[k] = v
    if t.get("kind") != "outcome":
        return None
    md = metadata or {}
    try:
        ts = datetime.fromisoformat(md["ts"]) if md.get("ts") else datetime.fromisoformat(t["day"])
        return OutcomeRecord(
            ts=ts,
            hospital_id=t["hosp"],
            injury=t["injury"],
            band=t["band"],
            corridor=t.get("corridor", ""),
            accepted=t.get("outcome") == "accepted",
            delay_ratio=float(md.get("delay_ratio", 1.0) or 1.0),
            location=t.get("loc", ""),
        )
    except (KeyError, ValueError):
        return None


class MemoryStore(ABC):
    name: str = "abstract"

    @abstractmethod
    def retain_outcome(self, outcome: Outcome) -> None: ...

    @abstractmethod
    def retain_note(self, text: str, tags: list[str], ts: datetime | None = None) -> None:
        """Free-text knowledge from crews/operators, e.g. 'Gate 2 at Hitech City is closed'."""

    @abstractmethod
    def outcome_records(self) -> list[OutcomeRecord]:
        """Every past outcome in structured form (used by the learned ranker)."""

    @abstractmethod
    def recall(self, query: str, tags: list[str] | None = None, limit: int = 8) -> list[MemoryHit]: ...

    @abstractmethod
    def reflect(self, question: str) -> str: ...

    @abstractmethod
    def beliefs(self) -> list[dict]:
        """Standing, auto-updated beliefs (Hindsight mental models)."""

    @abstractmethod
    def reset(self) -> None: ...

    def hospital_tags(self, hospital_id: str) -> list[str]:
        return [f"hosp:{hospital_id}"]

    @staticmethod
    def location_tag(location: str) -> str:
        return f"loc:{slug(location)}"
