"""Hybrid hospital ranking.

Code does the maths (expected minutes until the patient is admitted somewhere); the LLM only
explains. That keeps recommendations deterministic, testable and auditable, which matters
when the output decides where a critical patient goes.

expected_minutes = travel_eta * learned_road_delay + P(refusal) * diversion_penalty
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .geo import BAND_LABELS, INJURY_LABELS, Call, Hospital, base_eta_min, candidate_hospitals
from .learning import PRIOR_REJECT, Knowledge

DIVERSION_PENALTY_MIN = 27.0  # handover argument + re-loading + drive to the next hospital


@dataclass
class Candidate:
    hospital_id: str
    name: str
    lat: float
    lon: float
    corridor: str
    map_eta_min: float
    road_delay_factor: float
    adjusted_eta_min: float
    p_refusal: float
    refusal_evidence: str
    delay_evidence: str
    confidence: str
    expected_min: float
    rank: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def rank(call: Call, knowledge: Knowledge | None) -> list[Candidate]:
    """Rank candidate hospitals. knowledge=None means 'no memory': nearest capable hospital wins."""
    out: list[Candidate] = []
    for h in candidate_hospitals(call):
        out.append(_score(call, h, knowledge))
    out.sort(key=lambda c: (c.expected_min, c.map_eta_min))
    for i, c in enumerate(out, 1):
        c.rank = i
    return out


def _score(call: Call, h: Hospital, knowledge: Knowledge | None) -> Candidate:
    eta = base_eta_min(call.lat, call.lon, h)
    band_txt = BAND_LABELS[call.band].split(" (")[0].lower()
    if knowledge is None:
        factor, p, conf = 1.0, PRIOR_REJECT, "none"
        rej_ev, delay_ev = "No memory: assuming average refusal risk.", "No memory: trusting the map ETA."
    else:
        rs = knowledge.reject_stat(h.id, call.injury, call.band)
        ds = knowledge.delay_stat(h.corridor, call.band)
        factor, p, conf = ds.factor, rs.p_reject, rs.confidence
        if rs.total:
            rej_ev = f"Refused {rs.rejected} of {rs.total} past {INJURY_LABELS[call.injury].lower()} cases in the {band_txt} band."
        else:
            rej_ev = f"No past {INJURY_LABELS[call.injury].lower()} cases here in the {band_txt} band."
        delay_ev = (
            f"{h.corridor}: {factor:.1f}x map ETA over {ds.samples} past trips in the {band_txt} band."
            if ds.samples
            else f"{h.corridor}: no trips recorded in the {band_txt} band."
        )
    adj = round(eta * factor, 1)
    expected = round(adj + p * DIVERSION_PENALTY_MIN, 1)
    return Candidate(
        hospital_id=h.id,
        name=h.name,
        lat=h.lat,
        lon=h.lon,
        corridor=h.corridor,
        map_eta_min=eta,
        road_delay_factor=round(factor, 2),
        adjusted_eta_min=adj,
        p_refusal=round(p, 3),
        refusal_evidence=rej_ev,
        delay_evidence=delay_ev,
        confidence=conf,
        expected_min=expected,
    )
