"""Turns remembered outcomes into numbers the ranker can use.

Everything here is computed from records read back out of memory, so the copilot's
behaviour changes only because memory changed.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from .geo import BAND_LABELS, HOSPITALS, HOSPITALS_BY_ID, INJURY_LABELS
from .models import OutcomeRecord, slug

CORRIDOR_NAMES = {slug(h.corridor): h.corridor for h in HOSPITALS}

HALF_LIFE_DAYS = 14.0  # recent outcomes matter more: hospitals and roads change
PRIOR_REJECT = 0.08  # what we assume before seeing any evidence
PRIOR_STRENGTH = 2.0  # pseudo-observations behind that prior
PRIOR_DELAY_WEIGHT = 2.0
POOL_WEIGHT = 0.3  # evidence from the same hospital+injury in other time bands counts a little


def _weight(rec_ts: datetime, now: datetime) -> float:
    age_days = max((now - rec_ts).total_seconds() / 86400.0, 0.0)
    return math.pow(0.5, age_days / HALF_LIFE_DAYS)


@dataclass
class RejectStat:
    p_reject: float
    rejected: int
    total: int
    weighted_n: float

    @property
    def confidence(self) -> str:
        if self.weighted_n >= 4:
            return "high"
        if self.weighted_n >= 1.5:
            return "medium"
        return "low" if self.total else "none"


@dataclass
class DelayStat:
    factor: float
    samples: int


class Knowledge:
    """A snapshot of what memory says, indexed for fast lookups."""

    def __init__(self, records: list[OutcomeRecord], now: datetime):
        self.now = now
        self.records = [r for r in records if r.ts <= now]
        self._by_hib: dict[tuple, list[OutcomeRecord]] = defaultdict(list)
        self._by_cb: dict[tuple, list[OutcomeRecord]] = defaultdict(list)
        self._by_hi: dict[tuple, list[OutcomeRecord]] = defaultdict(list)
        for r in self.records:
            self._by_hi[(r.hospital_id, r.injury)].append(r)
            self._by_hib[(r.hospital_id, r.injury, r.band)].append(r)
            self._by_cb[(slug(r.corridor), r.band)].append(r)

    def reject_stat(self, hospital_id: str, injury: str, band: str) -> RejectStat:
        recs = self._by_hib.get((hospital_id, injury, band), [])
        w_rej = w_acc = 0.0
        for r in recs:
            w = _weight(r.ts, self.now)
            if r.accepted:
                w_acc += w
            else:
                w_rej += w
        p_rej = p_acc = 0.0  # pooled evidence from other bands
        for r in self._by_hi.get((hospital_id, injury), []):
            if r.band == band:
                continue
            w = _weight(r.ts, self.now) * POOL_WEIGHT
            if r.accepted:
                p_acc += w
            else:
                p_rej += w
        a = PRIOR_REJECT * PRIOR_STRENGTH + w_rej + p_rej
        b = (1 - PRIOR_REJECT) * PRIOR_STRENGTH + w_acc + p_acc
        return RejectStat(
            p_reject=a / (a + b),
            rejected=sum(1 for r in recs if not r.accepted),
            total=len(recs),
            weighted_n=w_rej + w_acc,
        )

    def delay_stat(self, corridor: str, band: str) -> DelayStat:
        recs = self._by_cb.get((slug(corridor), band), [])
        num = PRIOR_DELAY_WEIGHT * 1.0
        den = PRIOR_DELAY_WEIGHT
        for r in recs:
            w = _weight(r.ts, self.now)
            num += w * r.delay_ratio
            den += w
        return DelayStat(factor=num / den, samples=len(recs))

    # ---- human-readable beliefs (used by the offline backend and as UI evidence) ----
    def notable_beliefs(self, min_total: int = 3) -> list[dict]:
        out = []
        for (hid, injury, band), recs in self._by_hib.items():
            st = self.reject_stat(hid, injury, band)
            if st.total >= min_total and st.p_reject >= 0.35:
                out.append(
                    {
                        "name": f"{HOSPITALS_BY_ID[hid].name}: {INJURY_LABELS[injury].lower()} at {BAND_LABELS[band].split(' (')[0].lower()}",
                        "content": f"Refused {st.rejected} of {st.total} {INJURY_LABELS[injury].lower()} patients during {BAND_LABELS[band].lower()} "
                        f"(recency-weighted refusal risk {st.p_reject:.0%}). Avoid unless it is the only option.",
                        "severity": "warning",
                    }
                )
        seen = set()
        for (corr, band), recs in self._by_cb.items():
            name = CORRIDOR_NAMES.get(slug(recs[0].corridor), recs[0].corridor)
            st = self.delay_stat(name, band)
            if st.samples >= min_total and st.factor >= 1.35 and (corr, band) not in seen:
                seen.add((corr, band))
                out.append(
                    {
                        "name": f"{name} during {BAND_LABELS[band].split(' (')[0].lower()}",
                        "content": f"Ambulances take {st.factor:.1f}x the map ETA here ({st.samples} trips).",
                        "severity": "info",
                    }
                )
        out.sort(key=lambda b: b["severity"] != "warning")
        return out
