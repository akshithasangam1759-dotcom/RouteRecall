"""Offline memory backend.

Mirrors the Hindsight contract (retain / recall / reflect / beliefs) with simple keyword
recall, so the simulator and tests run without network access or API keys. It is a stand-in,
not a replacement: Hindsight adds LLM fact extraction, entity graphs, temporal recall and
consolidated observations on top of the same data.
"""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime

from ..learning import Knowledge
from ..models import MemoryHit, Outcome, OutcomeRecord
from .base import MemoryStore, parse_record

_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "to", "of", "and", "in", "at", "on", "for", "from", "was", "is", "with", "via", "what", "how"}


def _tokens(s: str) -> set[str]:
    return {w for w in _WORD.findall(s.lower()) if w not in _STOP and len(w) > 1}


class LocalMemory(MemoryStore):
    name = "local"

    def __init__(self, path: str | None = None):
        self.path = path
        self._lock = threading.Lock()
        self.docs: list[dict] = []
        if path and os.path.exists(path):
            with open(path) as f:
                self.docs = json.load(f)

    def _save(self) -> None:
        if not self.path:
            return
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(self.path, "w") as f:
            json.dump(self.docs, f)

    def retain_outcome(self, outcome: Outcome) -> None:
        with self._lock:
            self.docs.append(
                {"text": outcome.narrative(), "tags": outcome.tags(), "metadata": outcome.metadata(), "ts": outcome.ts.isoformat(), "kind": "experience"}
            )
            self._save()

    def retain_note(self, text: str, tags: list[str], ts: datetime | None = None) -> None:
        with self._lock:
            self.docs.append({"text": text, "tags": ["kind:note", *tags], "metadata": {}, "ts": (ts or datetime.now()).isoformat(), "kind": "note"})
            self._save()

    def outcome_records(self) -> list[OutcomeRecord]:
        out = []
        for d in self.docs:
            r = parse_record(d["tags"], d.get("metadata"))
            if r:
                out.append(r)
        return out

    def recall(self, query: str, tags: list[str] | None = None, limit: int = 8) -> list[MemoryHit]:
        q = _tokens(query)
        scored = []
        for i, d in enumerate(self.docs):
            if tags and not set(tags) & set(d["tags"]):
                continue
            overlap = len(q & _tokens(d["text"]))
            if overlap == 0 and not tags:
                continue
            # notes are rare and high-value; recent docs edge out old ones
            score = overlap + (2 if d["kind"] == "note" else 0) + i / max(len(self.docs), 1)
            scored.append((score, d))
        scored.sort(key=lambda x: -x[0])
        return [MemoryHit(text=d["text"], kind=d["kind"], when=d["ts"], tags=d["tags"], score=round(s, 2)) for s, d in scored[:limit]]

    def reflect(self, question: str) -> str:
        now = max((r.ts for r in self.outcome_records()), default=datetime.now())
        beliefs = Knowledge(self.outcome_records(), now).notable_beliefs()
        if not beliefs:
            return "Not enough history yet to say anything confident."
        lines = [f"- {b['name']}: {b['content']}" for b in beliefs[:8]]
        return "Offline summary (connect Hindsight for real reflection):\n" + "\n".join(lines)

    def beliefs(self) -> list[dict]:
        recs = self.outcome_records()
        now = max((r.ts for r in recs), default=datetime.now())
        return Knowledge(recs, now).notable_beliefs()

    def reset(self) -> None:
        with self._lock:
            self.docs = []
            self._save()
