"""Hindsight-backed memory: the production backend.

How the copilot uses Hindsight:
* retain   - every call outcome is retained as a narrative document (Hindsight extracts facts,
             entities such as hospitals/roads/places, and timestamps) plus structured tags.
* list     - the learned ranker reads outcome documents back by tag to compute refusal risk
             and road delay per time band.
* recall   - before recommending, the agent recalls experiences and crew notes about this
             location, these hospitals and this injury type.
* reflect  - supervisors ask open questions ("why were Gachibowli responses slow this week?").
* mental models - one standing belief page per hospital plus one for roads, refreshed by
             Hindsight as new outcomes are consolidated.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime

from ..geo import HOSPITALS
from ..models import MemoryHit, Outcome, OutcomeRecord
from .base import MemoryStore, parse_record

log = logging.getLogger(__name__)

BANK_MISSION = (
    "You are the institutional memory of a 108 ambulance dispatch centre in Hyderabad. "
    "Track which hospitals admit or refuse which patients at which times and why, which roads "
    "slow ambulances down at which hours, and anything crews report about access, gates, beds or equipment. "
    "Prefer recent evidence: hospitals and roads change."
)


def _get(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


class HindsightMemory(MemoryStore):
    name = "hindsight"
    CACHE_TTL = 20.0

    def __init__(self, base_url: str, api_key: str | None, bank_id: str):
        self._client_args = dict(base_url=base_url, api_key=api_key, max_attempts=3)
        self._local = threading.local()
        self.bank_id = bank_id
        self._cache: tuple[float, list[OutcomeRecord]] | None = None
        self._lock = threading.Lock()
        self._retains_since_refresh = 0
        self._ensure_bank()

    @property
    def client(self):
        """One SDK client per thread: the sync client wraps an asyncio/aiohttp session that is
        bound to the thread's event loop, and FastAPI runs sync endpoints on a thread pool."""
        c = getattr(self._local, "client", None)
        if c is None:
            import hindsight_client

            c = self._local.client = hindsight_client.Hindsight(**self._client_args)
        return c

    # ---------- setup ----------
    def _ensure_bank(self) -> None:
        try:
            self.client.create_bank(
                bank_id=self.bank_id,
                name="108 Dispatch - Hyderabad",
                mission=BANK_MISSION,
                reflect_mission="Answer like an experienced dispatch supervisor: concrete, cite dates and counts, flag uncertainty.",
                enable_observations=True,
                disposition_skepticism=4,
                disposition_literalism=3,
                disposition_empathy=2,
            )
        except Exception as e:  # already exists, or the server rejects optional fields
            log.info("create_bank: %s", e)
        self._ensure_mental_models()

    def _mental_model_specs(self) -> list[dict]:
        specs = [
            {
                "id": f"hospital-{h.id}",
                "name": h.name,
                "source_query": f"Which patients, injury types and times of day does {h.name} refuse or delay, what reasons were given, and has that changed recently?",
                "tags": [f"hosp:{h.id}"],
            }
            for h in HOSPITALS
        ]
        specs.append(
            {
                "id": "roads",
                "name": "Road delays",
                "source_query": "Which roads and junctions make ambulances much slower than the map estimate, at which times of day?",
                "tags": None,
            }
        )
        return specs

    def _ensure_mental_models(self) -> None:
        try:
            existing = {_get(m, "id") for m in (_get(self.client.list_mental_models(self.bank_id), "items") or [])}
        except Exception as e:
            log.warning("list_mental_models failed: %s", e)
            existing = set()
        for spec in self._mental_model_specs():
            if spec["id"] in existing:
                continue
            try:
                self.client.create_mental_model(
                    bank_id=self.bank_id,
                    id=spec["id"],
                    name=spec["name"],
                    source_query=spec["source_query"],
                    tags=spec["tags"],
                    max_tokens=400,
                    trigger={"refresh_after_consolidation": True},
                )
            except Exception as e:
                log.warning("create_mental_model %s failed: %s", spec["id"], e)

    # ---------- writes ----------
    def retain_outcome(self, outcome: Outcome) -> None:
        self.client.retain(
            bank_id=self.bank_id,
            content=outcome.narrative(),
            timestamp=outcome.ts,
            context="108 ambulance call outcome",
            document_id=f"call-{outcome.call_id}",
            metadata=outcome.metadata(),
            tags=outcome.tags(),
            retain_async=True,
        )
        self._invalidate()

    def retain_note(self, text: str, tags: list[str], ts: datetime | None = None) -> None:
        self.client.retain(
            bank_id=self.bank_id,
            content=text,
            timestamp=ts or datetime.now(),
            context="Field note from an ambulance crew or dispatcher",
            tags=["kind:note", *tags],
            retain_async=True,
        )

    def _invalidate(self) -> None:
        with self._lock:
            self._cache = None

    # ---------- reads ----------
    def outcome_records(self) -> list[OutcomeRecord]:
        with self._lock:
            if self._cache and time.time() - self._cache[0] < self.CACHE_TTL:
                return self._cache[1]
        records: list[OutcomeRecord] = []
        cursor = None
        for _ in range(50):  # safety bound: 50 pages
            resp = self.client.list_documents(self.bank_id, tags=["kind:outcome"], tags_match="all", limit=200, cursor=cursor)
            for item in _get(resp, "items") or []:
                rec = parse_record(_get(item, "tags") or [], _get(item, "document_metadata") or {})
                if rec:
                    records.append(rec)
            cursor = _get(resp, "next_cursor")
            if not cursor:
                break
        with self._lock:
            self._cache = (time.time(), records)
        return records

    def recall(self, query: str, tags: list[str] | None = None, limit: int = 8) -> list[MemoryHit]:
        resp = self.client.recall(
            bank_id=self.bank_id,
            query=query,
            max_tokens=2048,
            budget="mid",
            tags=tags,
            tags_match="any",
            prefer_observations=True,
        )
        hits = []
        for r in (_get(resp, "results") or [])[:limit]:
            when = _get(r, "occurred_start") or _get(r, "mentioned_at")
            hits.append(
                MemoryHit(
                    text=_get(r, "text", ""),
                    kind=str(_get(r, "type", "fact")),
                    when=str(when) if when else None,
                    tags=list(_get(r, "tags") or []),
                )
            )
        return hits

    def reflect(self, question: str) -> str:
        resp = self.client.reflect(bank_id=self.bank_id, query=question, budget="mid")
        return _get(resp, "text", "") or ""

    def beliefs(self) -> list[dict]:
        out = []
        try:
            resp = self.client.list_mental_models(self.bank_id, detail="content")
        except Exception as e:
            log.warning("list_mental_models failed: %s", e)
            return out
        for m in _get(resp, "items") or []:
            content = (_get(m, "content") or "").strip()
            if content:
                out.append({"name": _get(m, "name"), "content": content, "severity": "info", "updated": str(_get(m, "last_refreshed_at") or "")})
        return out

    def refresh_beliefs(self) -> None:
        for spec in self._mental_model_specs():
            try:
                self.client.refresh_mental_model(self.bank_id, spec["id"])
            except Exception as e:
                log.warning("refresh %s failed: %s", spec["id"], e)

    def reset(self) -> None:
        try:
            self.client.delete_bank(self.bank_id)
        except Exception as e:
            log.warning("delete_bank failed: %s", e)
        self._invalidate()
        self._ensure_bank()
