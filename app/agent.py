"""The dispatch agent: ranks hospitals from memory, recalls context, and writes the briefing.

Flow for one call:
 1. Read structured outcomes from memory -> Knowledge (learned refusal risk, road delays)
 2. Rank candidates twice: without memory (what a map-only dispatcher does) and with memory
 3. Recall relevant experiences and crew notes from Hindsight
 4. LLM tool loop (it may call recall_memory again) writes a short briefing and may override the
    top pick only when it cites a recalled fact; guarded by validation, retries and a
    deterministic fallback so a flaky model never blocks a dispatch
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime

from .config import settings
from .geo import BAND_LABELS, INJURY_LABELS, Call
from .learning import Knowledge
from .memory.base import MemoryStore
from .models import MemoryHit
from .ranker import Candidate, rank

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are RouteRecall, a copilot for a 108 ambulance dispatcher in Hyderabad.
A ranking engine has already scored candidate hospitals by expected minutes until the patient is
admitted, using refusal risk and road delays learned from past calls. Your job:
- Read the ranking and the recalled memories. Call recall_memory if you need more context
  (for example about a specific hospital, road or place).
- Recommend one hospital. Keep the engine's top pick unless a recalled memory gives a concrete,
  recent reason it is wrong (closed gate, equipment down, no beds). If you override, cite it.
- If your pick is not the nearest hospital, say in the briefing why the nearest one is a bad
  idea right now, citing what memory shows (refusals, reasons, delays, dates).
- Be brief: the dispatcher is on the phone with a crew.
Return ONLY JSON:
{"recommended_hospital_id": "...", "briefing": "max 3 short sentences", "warnings": ["..."],
 "radio_script": "one sentence the dispatcher can read to the crew", "override_reason": null}"""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "recall_memory",
            "description": "Search the dispatch centre's long-term memory (past call outcomes, crew notes, learned observations).",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "What to look up, in plain English"}},
                "required": ["query"],
            },
        },
    }
]


@dataclass
class Recommendation:
    call: Call
    with_memory: list[Candidate]
    without_memory: list[Candidate]
    memories: list[MemoryHit]
    recommended_id: str
    briefing: str
    warnings: list[str] = field(default_factory=list)
    radio_script: str = ""
    override_reason: str | None = None
    llm_used: str = "none"
    tool_calls: list[dict] = field(default_factory=list)
    memory_records: int = 0
    timings_ms: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "call": self.call.to_dict(),
            "with_memory": [c.to_dict() for c in self.with_memory],
            "without_memory": [c.to_dict() for c in self.without_memory],
            "memories": [m.to_dict() for m in self.memories],
            "recommended_id": self.recommended_id,
            "baseline_id": self.without_memory[0].hospital_id if self.without_memory else None,
            "briefing": self.briefing,
            "warnings": self.warnings,
            "radio_script": self.radio_script,
            "override_reason": self.override_reason,
            "llm_used": self.llm_used,
            "tool_calls": self.tool_calls,
            "memory_records": self.memory_records,
            "timings_ms": self.timings_ms,
        }


class DispatchAgent:
    def __init__(self, memory: MemoryStore, use_llm: bool = True):
        self.memory = memory
        self.llm = None
        if use_llm and settings.llm_api_key:
            from openai import OpenAI

            self.llm = OpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key, timeout=25)

    # ---------- public ----------
    def recommend(self, call: Call, now: datetime | None = None) -> Recommendation:
        t0 = time.perf_counter()
        records = self.memory.outcome_records()
        knowledge = Knowledge(records, now or call.ts)
        t1 = time.perf_counter()
        with_mem = rank(call, knowledge)
        without_mem = rank(call, None)
        if not with_mem:
            raise ValueError("No hospital in range can treat this injury type")
        memories = self._initial_recall(call, with_mem, without_mem[0] if without_mem else None)
        t2 = time.perf_counter()
        rec = Recommendation(
            call=call,
            with_memory=with_mem,
            without_memory=without_mem,
            memories=memories,
            recommended_id=with_mem[0].hospital_id,
            briefing="",
            memory_records=len(records),
        )
        self._brief(rec)
        t3 = time.perf_counter()
        rec.timings_ms = {"memory_read": round((t1 - t0) * 1000), "rank_recall": round((t2 - t1) * 1000), "llm": round((t3 - t2) * 1000)}
        return rec

    # ---------- internals ----------
    def _initial_recall(self, call: Call, ranked: list[Candidate], nearest: Candidate | None = None) -> list[MemoryHit]:
        top = ranked[:3]
        if nearest and nearest.hospital_id not in {c.hospital_id for c in top}:
            top = [nearest, *ranked[:2]]  # always ask about the hospital the map would pick
        query = (
            f"{INJURY_LABELS[call.injury]} patient near {call.location} during {BAND_LABELS[call.band].lower()}. "
            f"What do we know about {', '.join(c.name for c in top)} and the roads into them?"
        )
        tags = [self.memory.location_tag(call.location), "kind:note", *[f"hosp:{c.hospital_id}" for c in top]]
        try:
            return self.memory.recall(query, tags=tags, limit=8)
        except Exception as e:
            log.warning("recall failed: %s", e)
            return []

    def _brief(self, rec: Recommendation) -> None:
        if self.llm:
            for model in (settings.llm_model, settings.llm_fallback_model):
                for attempt in range(2):
                    try:
                        self._llm_brief(rec, model)
                        rec.llm_used = model
                        return
                    except Exception as e:  # malformed tool call, bad JSON, rate limit...
                        log.warning("LLM %s attempt %d failed: %s", model, attempt + 1, e)
                        time.sleep(0.5 * (attempt + 1))
        self._template_brief(rec)

    def _context_message(self, rec: Recommendation) -> str:
        call = rec.call
        rows = [
            f"#{c.rank} {c.name} [{c.hospital_id}] expected {c.expected_min} min | map ETA {c.map_eta_min} | road factor {c.road_delay_factor}x | "
            f"refusal risk {c.p_refusal:.0%} ({c.confidence}) | {c.refusal_evidence} | {c.delay_evidence}"
            for c in rec.with_memory[:5]
        ]
        mems = [f"- [{m.kind}{', ' + m.when[:10] if m.when else ''}] {m.text}" for m in rec.memories] or ["- (nothing recalled)"]
        return (
            f"CALL {call.id} at {call.ts:%a %d %b %H:%M} ({BAND_LABELS[call.band]}), {call.location}. "
            f"{INJURY_LABELS[call.injury]}, severity {call.severity}/5. Caller: {call.caller_note or 'n/a'}\n\n"
            f"MAP-ONLY PICK (nearest capable hospital, what a dispatcher without memory would choose): "
            f"{rec.without_memory[0].name} [{rec.without_memory[0].hospital_id}]\n\n"
            f"RANKING (memory-informed):\n" + "\n".join(rows) + "\n\nRECALLED MEMORIES:\n" + "\n".join(mems)
        )

    def _llm_brief(self, rec: Recommendation, model: str) -> None:
        messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": self._context_message(rec)}]
        valid_ids = {c.hospital_id for c in rec.with_memory}
        for _ in range(3):  # at most 2 tool rounds, then answer
            resp = self.llm.chat.completions.create(model=model, messages=messages, tools=TOOLS, tool_choice="auto", temperature=0.2, max_tokens=700)
            msg = resp.choices[0].message
            if msg.tool_calls:
                messages.append({"role": "assistant", "content": msg.content or "", "tool_calls": [tc.model_dump() for tc in msg.tool_calls]})
                for tc in msg.tool_calls:
                    try:
                        q = json.loads(tc.function.arguments or "{}").get("query", "")
                    except json.JSONDecodeError:
                        q = tc.function.arguments or ""
                    hits = self.memory.recall(q, limit=5) if q else []
                    rec.tool_calls.append({"tool": tc.function.name, "query": q, "results": len(hits)})
                    for h in hits:
                        if h.text not in {m.text for m in rec.memories}:
                            rec.memories.append(h)
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": "\n".join(f"- {h.text}" for h in hits) or "No results."})
                continue
            data = _parse_json(msg.content or "")
            rid = data.get("recommended_hospital_id")
            if rid not in valid_ids:
                raise ValueError(f"LLM recommended unknown hospital {rid!r}")
            override = data.get("override_reason")
            if rid != rec.with_memory[0].hospital_id and not override:
                rid = rec.with_memory[0].hospital_id  # no cited reason -> trust the engine
            rec.recommended_id = rid
            rec.override_reason = override if rid != rec.with_memory[0].hospital_id else None
            rec.briefing = str(data.get("briefing", "")).strip() or self._template_text(rec)
            rec.warnings = [str(w) for w in data.get("warnings", []) if w][:4]
            rec.radio_script = str(data.get("radio_script", "")).strip()
            return
        raise RuntimeError("LLM kept calling tools without answering")

    def _template_text(self, rec: Recommendation) -> str:
        top = rec.with_memory[0]
        base = rec.without_memory[0]
        if top.hospital_id == base.hospital_id:
            caution = " Pre-alert them: refusal risk is elevated." if top.p_refusal >= 0.3 else ""
            return f"Go to {top.name}: nearest capable hospital and still the best option after checking memory. {top.refusal_evidence}{caution}"
        return (
            f"Go to {top.name}, not the nearest ({base.name}). "
            f"Memory: {next((c.refusal_evidence for c in rec.with_memory if c.hospital_id == base.hospital_id), '')} "
            f"Expected {top.expected_min:.0f} min to admission vs {next((c.expected_min for c in rec.with_memory if c.hospital_id == base.hospital_id), 0):.0f} min."
        )

    def _template_brief(self, rec: Recommendation) -> None:
        top = rec.with_memory[0]
        rec.briefing = self._template_text(rec)
        rec.warnings = [c.refusal_evidence for c in rec.with_memory[:3] if c.p_refusal >= 0.35]
        if top.road_delay_factor >= 1.3:
            rec.warnings.append(top.delay_evidence)
        rec.radio_script = f"Unit, proceed to {top.name} via {top.corridor}, ETA {top.adjusted_eta_min:.0f} minutes."
        rec.llm_used = "template"


def _parse_json(text: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()  # qwen3 reasoning tags
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        raise ValueError("no JSON object in LLM reply")
    return json.loads(m.group(0))
