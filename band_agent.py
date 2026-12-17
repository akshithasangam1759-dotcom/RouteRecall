"""RouteRecall as a Band agent: dispatchers and crews talk to it in a Band room.

    @RouteRecall head injury at Gachibowli flyover 23:40 severity 5
    @RouteRecall outcome hcm refused no neurosurgeon at night
    @RouteRecall ask which hospitals refuse head injuries at night?

Setup: Band -> Agents -> Connect remote agent, copy the ID and API key into
agent_config.yaml (see agent_config.example.yaml), then `python band_agent.py`.
Uses the same Hindsight bank as the web console, so both learn from each other.
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph

from band import Agent
from band.adapters import LangGraphAdapter

from app.agent import DispatchAgent
from app.geo import HOSPITALS, HOSPITALS_BY_ID, HOTSPOTS, INJURY_LABELS, Call
from app.memory.factory import get_memory
from app.models import Outcome
from app.ranker import rank

SENDER = re.compile(r"^\[(?P<sender>[^\]]+)\]:\s*(?P<text>.*)$", re.DOTALL)
INJURY_WORDS = {
    "head": ["head", "unconscious", "skull", "helmet"],
    "cardiac": ["cardiac", "chest", "heart", "collapsed"],
    "burns": ["burn", "fire"],
    "ortho": ["fracture", "broken", "leg", "arm", "ortho"],
    "trauma": ["crash", "collision", "trauma", "accident", "bleeding"],
}
HELP = (
    "I'm RouteRecall. Try:\n"
    "• `head injury at Gachibowli flyover 23:40 severity 5`\n"
    "• `outcome hcm refused no neurosurgeon at night` (records what happened on your last call)\n"
    "• `ask which hospitals refuse head injuries at night?`\n"
    f"Hospitals: {', '.join(f'{h.id}={h.name}' for h in HOSPITALS)}"
)
_last_call: dict[str, tuple[Call, str]] = {}  # sender -> (call, recommended hospital id)


def parse_call(text: str, now: datetime) -> Call | None:
    t = text.lower()
    spot = next((h for h in HOTSPOTS if h.name.lower() in t or h.id in t or h.name.split()[0].lower() in t), None)
    if not spot:
        return None
    injury = next((k for k, words in INJURY_WORDS.items() if any(w in t for w in words)), "trauma")
    ts = now
    if m := re.search(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b", t):
        ts = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
    sev = int(m.group(1)) if (m := re.search(r"sev(?:erity)?\s*([1-5])", t)) else 4
    return Call(f"BAND-{ts:%m%d%H%M}", ts, spot.lat, spot.lon, spot.name, injury, sev, text[:200])


def handle(sender: str, text: str) -> str:
    text = text.strip()
    low = text.lower()
    mem = get_memory()
    if low.startswith("ask "):
        return mem.reflect(text[4:])
    if low.startswith("outcome"):
        if sender not in _last_call:
            return "Tell me about a call first, then report its outcome."
        call, rec_id = _last_call[sender]
        hid = next((h.id for h in HOSPITALS if h.id in low.split() or h.name.lower() in low), rec_id)
        accepted = "refused" not in low and "rejected" not in low
        reason = re.sub(r"^outcome\s+\w+\s+(admitted|accepted|refused|rejected)\s*", "", low).strip()
        eta = next(c.map_eta_min for c in rank(call, None) if c.hospital_id == hid) if any(c.hospital_id == hid for c in rank(call, None)) else 10.0
        mem.retain_outcome(Outcome(call.id, call.ts, call.location, call.injury, call.severity, call.band, hid, accepted, eta, eta, eta, reason="" if accepted else reason))
        return f"Remembered: {HOSPITALS_BY_ID[hid].name} {'admitted' if accepted else 'refused'} the patient{(' (' + reason + ')') if reason and not accepted else ''}. Thanks, the next call will use it."
    # anchor "today" to the end of remembered history so a replayed demo history stays fresh
    last = max((r.ts for r in mem.outcome_records()), default=None)
    today = datetime.combine(last.date() + timedelta(days=1), datetime.min.time()) if last else datetime.now()
    call = parse_call(text, today)
    if not call:
        return HELP
    rec = DispatchAgent(mem).recommend(call)
    _last_call[sender] = (call, rec.recommended_id)
    top = next(c for c in rec.with_memory if c.hospital_id == rec.recommended_id)
    nearest = rec.without_memory[0]
    lines = [f"**{INJURY_LABELS[call.injury]} at {call.location}, {call.ts:%H:%M}** → **{top.name}** (expected {top.expected_min:.0f} min to admission)"]
    if nearest.hospital_id != top.hospital_id:
        lines.append(f"Not the nearest ({nearest.name}): memory says it's a risk right now.")
    lines.append(rec.briefing)
    lines += [f"⚠ {w}" for w in rec.warnings]
    if rec.radio_script:
        lines.append(f"📻 {rec.radio_script}")
    lines.append("Reply `outcome <hospital> admitted|refused <reason>` when you know what happened.")
    return "\n".join(lines)


def graph_factory(band_tools):
    send = next(t for t in band_tools if t.name == "band_send_message")

    async def reply(state: MessagesState):
        match = SENDER.match(str(state["messages"][-1].content))
        sender = match.group("sender") if match else "there"
        text = match.group("text") if match else str(state["messages"][-1].content)
        text = re.sub(r"@\S+\s*", "", text, count=1)  # drop the @mention
        try:
            answer = await asyncio.to_thread(handle, sender, text)
        except Exception as e:  # never leave the dispatcher hanging
            answer = f"Sorry, I hit an error ({e}). Fall back to the nearest capable hospital."
        await send.ainvoke({"content": answer, "mentions": [sender]})
        return {"messages": []}

    builder = StateGraph(MessagesState)
    builder.add_node("reply", reply)
    builder.add_edge(START, "reply")
    builder.add_edge("reply", END)
    return builder.compile(checkpointer=InMemorySaver())


async def main():
    agent = Agent.from_config("routerecall", adapter=LangGraphAdapter(graph_factory=graph_factory))
    await agent.run()


if __name__ == "__main__":
    asyncio.run(main())
