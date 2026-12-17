"""Shared data shapes."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime

from .geo import BAND_LABELS, HOSPITALS_BY_ID, INJURY_LABELS


def slug(s: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in s.lower()).strip("-")


@dataclass
class Outcome:
    """What actually happened on a dispatched call. This is what the copilot learns from."""

    call_id: str
    ts: datetime
    location: str
    injury: str
    severity: int
    band: str
    hospital_id: str  # first hospital the crew went to
    accepted: bool
    predicted_eta_min: float  # free-flow map ETA
    actual_travel_min: float
    time_to_care_min: float  # until the patient was admitted somewhere
    final_hospital_id: str | None = None  # where the patient ended up if diverted
    reason: str = ""  # rejection reason given by the hospital, if any
    crew_note: str = ""

    @property
    def corridor(self) -> str:
        return HOSPITALS_BY_ID[self.hospital_id].corridor

    @property
    def delay_ratio(self) -> float:
        return round(self.actual_travel_min / max(self.predicted_eta_min, 1.0), 2)

    def tags(self) -> list[str]:
        return [
            "kind:outcome",
            f"hosp:{self.hospital_id}",
            f"injury:{self.injury}",
            f"band:{self.band}",
            f"corridor:{slug(self.corridor)}",
            f"outcome:{'accepted' if self.accepted else 'rejected'}",
            f"loc:{slug(self.location)}",
            f"day:{self.ts.date().isoformat()}",
        ]

    def metadata(self) -> dict[str, str]:
        return {
            "call_id": self.call_id,
            "ts": self.ts.isoformat(),
            "hospital_id": self.hospital_id,
            "injury": self.injury,
            "band": self.band,
            "accepted": "1" if self.accepted else "0",
            "predicted_eta_min": str(self.predicted_eta_min),
            "actual_travel_min": str(self.actual_travel_min),
            "time_to_care_min": str(self.time_to_care_min),
            "delay_ratio": str(self.delay_ratio),
            "final_hospital_id": self.final_hospital_id or "",
        }

    def narrative(self) -> str:
        """Natural-language record retained into Hindsight. Hindsight extracts facts,
        entities (hospitals, roads, places) and time from this text."""
        h = HOSPITALS_BY_ID[self.hospital_id]
        when = self.ts.strftime("%a %d %b %Y at %H:%M")
        parts = [
            f"On {when} ({BAND_LABELS[self.band].lower()}), a 108 ambulance carried a "
            f"{INJURY_LABELS[self.injury].lower()} patient (severity {self.severity}/5) from {self.location} "
            f"to {h.name} via {h.corridor}.",
            f"The drive took {self.actual_travel_min:.0f} minutes against a map estimate of {self.predicted_eta_min:.0f} minutes"
            + (f" ({self.delay_ratio}x slower)." if self.delay_ratio >= 1.25 else "."),
        ]
        if self.accepted:
            parts.append(f"{h.name} admitted the patient. Time to definitive care: {self.time_to_care_min:.0f} minutes.")
        else:
            final = HOSPITALS_BY_ID[self.final_hospital_id].name if self.final_hospital_id else "another hospital"
            parts.append(
                f"{h.name} REFUSED the patient" + (f" because {self.reason}" if self.reason else "") + f". "
                f"The crew diverted to {final}; time to definitive care was {self.time_to_care_min:.0f} minutes."
            )
        if self.crew_note:
            parts.append(f"Crew note: {self.crew_note}")
        return " ".join(parts)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["ts"] = self.ts.isoformat()
        d["corridor"] = self.corridor
        d["delay_ratio"] = self.delay_ratio
        return d


@dataclass
class OutcomeRecord:
    """The structured view of a past outcome, as read back from memory."""

    ts: datetime
    hospital_id: str
    injury: str
    band: str
    corridor: str
    accepted: bool
    delay_ratio: float
    location: str = ""


@dataclass
class MemoryHit:
    text: str
    kind: str = "fact"  # world | experience | observation | mental_model | note
    when: str | None = None
    tags: list[str] = field(default_factory=list)
    score: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)
