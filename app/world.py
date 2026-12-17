"""Synthetic Hyderabad with HIDDEN ground truth.

The copilot never reads this module's rules. It only sees outcomes (admitted/refused, travel
time, crew notes), exactly like a real dispatch centre. The simulator uses the hidden rules
to generate those outcomes, and to score how quickly the copilot learns them.
"""
from __future__ import annotations

import random
import zlib
from datetime import datetime, timedelta

from .geo import HOSPITALS_BY_ID, HOTSPOTS, Call, base_eta_min, candidate_hospitals, time_band
from .models import Outcome

START = datetime(2026, 11, 1, 0, 0)
CHANGE_DAY = 14  # LB Nagar Care's cath lab breaks down on this day

# hidden refusal rules: (hospital, injury, band or None) -> (probability, reason)
_REFUSALS: list[tuple[str, str, str | None, float, str]] = [
    ("hcm", "head", "night", 0.85, "no neurosurgeon on call at night"),
    ("hcm", "head", "evening", 0.7, "the neurosurgeon leaves at 6pm"),
    ("kgh", "trauma", "evening", 0.75, "trauma bay full during the evening rush"),
    ("kgh", "trauma", "night", 0.6, "trauma bay full, only one duty doctor"),
    ("ams", "head", "evening", 0.6, "CT scanner queue over an hour"),
    ("sec", "burns", "night", 0.7, "burns unit has no night-shift plastic surgeon"),
    ("mgc", "trauma", None, 0.6, "it is mainly a cardiac centre and lacks trauma beds"),
]
_BASE_REFUSAL = 0.03

# hidden road congestion multipliers by corridor and time band
_CONGESTION: dict[str, dict[str, float]] = {
    "Biodiversity flyover": {"morning": 1.7, "evening": 2.3},
    "Panjagutta junction": {"morning": 2.0, "evening": 2.1, "day": 1.3},
    "Paradise circle": {"evening": 1.8, "morning": 1.4},
    "LB Nagar ring road": {"morning": 1.7, "evening": 1.4},
    "JNTU road": {"evening": 1.5},
    "Mehdipatnam rythu bazar": {"morning": 1.5, "day": 1.3},
}

INJURY_WEIGHTS = {"trauma": 0.42, "head": 0.25, "ortho": 0.15, "cardiac": 0.12, "burns": 0.06}
HOUR_WEIGHTS = [2, 1, 1, 1, 1, 2, 3, 5, 7, 7, 5, 4, 4, 4, 4, 5, 6, 8, 9, 9, 7, 5, 4, 3]  # crashes per hour profile

CREW_NOTES = {
    "hcm": ["Casualty gate on the service road is faster than the main entrance."],
    "kgh": ["Casualty triage nurse said to pre-alert by phone before arriving in the evening."],
    "lbc": ["Cath lab under repair, staff said cardiac cases are being sent elsewhere."],
    "gtc": ["Trauma team was waiting at the bay, handover under 5 minutes."],
    "ams": ["Long CT queue, patient waited on the stretcher."],
}

CALLER_NOTES = {
    "head": ["Bike rider without helmet, unconscious", "Pedestrian hit, bleeding from the head", "Fell from the auto, confused and vomiting"],
    "trauma": ["Car and lorry collision, two injured", "Bike skidded on the flyover, rider pinned", "Bus hit a scooter at the signal"],
    "cardiac": ["Driver collapsed at the wheel, chest pain", "Elderly man breathless after a minor collision"],
    "burns": ["Auto caught fire after the crash", "Gas cylinder fire in a roadside stall"],
    "ortho": ["Leg trapped under a two-wheeler", "Pillion rider with a suspected broken arm"],
}


def refusal(hospital_id: str, injury: str, ts: datetime) -> tuple[float, str]:
    band = time_band(ts)
    if hospital_id == "lbc" and injury == "cardiac" and ts >= START + timedelta(days=CHANGE_DAY):
        return 0.9, "the cath lab is down for repairs"
    for hid, inj, b, p, reason in _REFUSALS:
        if hid == hospital_id and inj == injury and (b is None or b == band):
            return p, reason
    return _BASE_REFUSAL, "no free bed at that moment"


def congestion(corridor: str, ts: datetime) -> float:
    return _CONGESTION.get(corridor, {}).get(time_band(ts), 1.0)


class World:
    def __init__(self, seed: int = 7):
        self.rng = random.Random(seed)
        self._n = 0

    def make_call(self, ts: datetime) -> Call:
        r = self.rng
        spot = r.choices(HOTSPOTS, weights=[h.weight for h in HOTSPOTS])[0]
        injury = r.choices(list(INJURY_WEIGHTS), weights=list(INJURY_WEIGHTS.values()))[0]
        self._n += 1
        return Call(
            id=f"C{ts:%m%d}-{self._n:04d}",
            ts=ts,
            lat=round(spot.lat + r.uniform(-0.004, 0.004), 5),
            lon=round(spot.lon + r.uniform(-0.004, 0.004), 5),
            location=spot.name,
            injury=injury,
            severity=r.choices([2, 3, 4, 5], weights=[2, 4, 3, 2])[0],
            caller_note=r.choice(CALLER_NOTES[injury]),
        )

    def calls(self, days: int, per_day: float = 8.0) -> list[Call]:
        out = []
        for d in range(days):
            n = max(1, int(self.rng.gauss(per_day, 2)))
            for _ in range(n):
                hour = self.rng.choices(range(24), weights=HOUR_WEIGHTS)[0]
                ts = START + timedelta(days=d, hours=hour, minutes=self.rng.randint(0, 59))
                out.append(self.make_call(ts))
        out.sort(key=lambda c: c.ts)
        return out

    def focus_calls(self, days: int) -> list[Call]:
        """Extra history around the demo's hotspots so each hidden pattern has real evidence.
        (Real data would have this naturally: these are the city's busiest crash sites.)"""
        focus = [
            ("gachibowli", "head", [22, 23, 0, 1, 2], 6, 0),
            ("kphb", "trauma", [18, 19, 20, 21], 6, 0),
            ("jubilee", "head", [17, 18, 19, 20], 4, 0),
            ("lbnagar", "cardiac", [10, 12, 14, 16], 4, CHANGE_DAY),  # after the cath lab broke
            ("lbnagar", "cardiac", [10, 12, 14, 16], 3, 0),  # before: it was fine
        ]
        out = []
        for spot_id, injury, hours, n, from_day in focus:
            spot = next(h for h in HOTSPOTS if h.id == spot_id)
            for _ in range(n):
                hi = min(days - 1, CHANGE_DAY - 1) if from_day == 0 and spot_id == "lbnagar" else days - 1
                day = self.rng.randint(from_day, max(from_day, hi))
                ts = START + timedelta(days=day, hours=self.rng.choice(hours), minutes=self.rng.randint(0, 59))
                self._n += 1
                out.append(
                    Call(f"C{ts:%m%d}-{self._n:04d}", ts, round(spot.lat + self.rng.uniform(-0.003, 0.003), 5),
                         round(spot.lon + self.rng.uniform(-0.003, 0.003), 5), spot.name, injury,
                         self.rng.choice([3, 4, 5]), self.rng.choice(CALLER_NOTES[injury]))
                )
        return out

    def travel(self, call: Call, hospital_id: str, lat: float | None = None, lon: float | None = None, rng: random.Random | None = None) -> tuple[float, float]:
        h = HOSPITALS_BY_ID[hospital_id]
        eta = base_eta_min(lat if lat is not None else call.lat, lon if lon is not None else call.lon, h)
        actual = eta * congestion(h.corridor, call.ts) * (rng or self.rng).uniform(0.9, 1.15)
        return eta, round(actual, 1)

    def resolve(self, call: Call, hospital_id: str) -> Outcome:
        """Play out the call: drive, then maybe get refused and divert.
        Randomness is seeded per (call, hospital) so two policies that make the same choice
        see the same outcome: a fair A/B comparison."""
        rng = random.Random(zlib.crc32(f"{call.id}|{hospital_id}".encode()))
        eta, actual = self.travel(call, hospital_id, rng=rng)
        p, reason = refusal(hospital_id, call.injury, call.ts)
        accepted = rng.random() >= p
        total = actual
        final = None
        if not accepted:
            h = HOSPITALS_BY_ID[hospital_id]
            total += 12.0  # argument at the door, re-loading
            options = [c for c in candidate_hospitals(call) if c.id != hospital_id]
            # the crew drives to the next nearest capable hospital and is assumed admitted there
            nxt = min(options, key=lambda c: base_eta_min(h.lat, h.lon, c)) if options else h
            _, leg = self.travel(call, nxt.id, h.lat, h.lon, rng=rng)
            total += leg
            final = nxt.id
        note = ""
        if hospital_id in CREW_NOTES and rng.random() < 0.25:
            if hospital_id != "lbc" or (call.injury == "cardiac" and not accepted):
                note = rng.choice(CREW_NOTES[hospital_id])
        return Outcome(
            call_id=call.id,
            ts=call.ts,
            location=call.location,
            injury=call.injury,
            severity=call.severity,
            band=call.band,
            hospital_id=hospital_id,
            accepted=accepted,
            predicted_eta_min=eta,
            actual_travel_min=actual,
            time_to_care_min=round(total, 1),
            final_hospital_id=final,
            reason="" if accepted else reason,
            crew_note=note,
        )

    def oracle_best(self, call: Call) -> float:
        """Expected time-to-care of the truly best choice (for regret)."""
        best = float("inf")
        for h in candidate_hospitals(call):
            eta = base_eta_min(call.lat, call.lon, h) * congestion(h.corridor, call.ts) * 1.025
            p, _ = refusal(h.id, call.injury, call.ts)
            best = min(best, eta + p * 27.0)
        return best
