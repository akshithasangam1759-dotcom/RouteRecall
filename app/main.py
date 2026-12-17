"""FastAPI app: operator console + JSON API."""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import DispatchAgent
from .config import settings
from .geo import BAND_LABELS, HOSPITALS, HOSPITALS_BY_ID, HOTSPOTS, HOTSPOTS_BY_ID, INJURY_LABELS, Call
from .memory.factory import get_memory
from .models import Outcome, slug
from .ranker import rank
from .world import START, World

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("routerecall")

STATIC = Path(__file__).parent / "static"
DOCS = Path(__file__).resolve().parent.parent / "docs"
HISTORY_DAYS = 21
DEMO_DAY = START + timedelta(days=HISTORY_DAYS)  # "today" in the demo, right after the seeded history

app = FastAPI(title="RouteRecall", version="1.0")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
if DOCS.exists():
    app.mount("/docs-assets", StaticFiles(directory=DOCS), name="docs")

_world = World(seed=int(os.getenv("WORLD_SEED", "42")))
_seed_state = {"running": False, "done": 0, "total": 0, "error": None}


def agent() -> DispatchAgent:
    return DispatchAgent(get_memory())


# ---------------- schemas ----------------
class CallIn(BaseModel):
    id: str | None = None
    ts: datetime
    lat: float
    lon: float
    location: str = "Unknown"
    injury: str
    severity: int = Field(3, ge=1, le=5)
    caller_note: str = ""

    def to_call(self) -> Call:
        if self.injury not in INJURY_LABELS:
            raise HTTPException(400, f"injury must be one of {list(INJURY_LABELS)}")
        return Call(
            id=self.id or f"C{self.ts:%m%d%H%M}",
            ts=self.ts,
            lat=self.lat,
            lon=self.lon,
            location=self.location,
            injury=self.injury,
            severity=self.severity,
            caller_note=self.caller_note,
        )


class OutcomeIn(BaseModel):
    call: CallIn
    hospital_id: str
    simulate: bool = True  # demo: let the hidden world decide what happens
    accepted: bool | None = None
    travel_min: float | None = None
    reason: str = ""
    crew_note: str = ""


class NoteIn(BaseModel):
    text: str = Field(min_length=3, max_length=1000)
    hospital_id: str | None = None
    location: str | None = None


class QuestionIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)


class SeedIn(BaseModel):
    days: int = Field(HISTORY_DAYS, ge=1, le=60)
    per_day: float = Field(8.0, ge=1, le=30)
    reset: bool = True


# ---------------- routes ----------------
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/meta")
def meta():
    return {
        "product": "RouteRecall",
        "memory_backend": get_memory().name,
        "bank_id": settings.bank_id if get_memory().name == "hindsight" else None,
        "llm": settings.llm_model if settings.llm_api_key else None,
        "demo_day": DEMO_DAY.date().isoformat(),
        "hospitals": [{"id": h.id, "name": h.name, "lat": h.lat, "lon": h.lon, "capabilities": h.capabilities, "corridor": h.corridor} for h in HOSPITALS],
        "hotspots": [{"id": h.id, "name": h.name, "lat": h.lat, "lon": h.lon} for h in HOTSPOTS],
        "injuries": INJURY_LABELS,
        "bands": BAND_LABELS,
    }


@app.get("/api/scenarios")
def scenarios():
    """Scripted calls for the live demo. Each hides a trap the map cannot see."""
    d = DEMO_DAY
    spec = [
        ("gachibowli", d.replace(hour=23, minute=40), "head", 5, "Bike rider without helmet, unconscious, bleeding from the head", "Night head injury near Gachibowli"),
        ("kphb", d.replace(hour=19, minute=15), "trauma", 4, "Car and lorry collision on JNTU road, two injured", "Evening crash at KPHB (close call)"),
        ("jubilee", d.replace(hour=18, minute=50), "head", 4, "Pedestrian hit near the check post, confused and vomiting", "Evening head injury at Jubilee Hills"),
        ("lbnagar", d.replace(hour=14, minute=30), "cardiac", 4, "Elderly man breathless after a minor collision", "Afternoon cardiac call at LB Nagar"),
        ("madhapur", d.replace(hour=13, minute=0), "ortho", 2, "Pillion rider with a suspected broken arm", "Easy call: no trap (control)"),
    ]
    out = []
    for i, (spot, ts, inj, sev, note, title) in enumerate(spec, 1):
        h = HOTSPOTS_BY_ID[spot]
        c = Call(f"DEMO-{i}", ts, h.lat, h.lon, h.name, inj, sev, note)
        out.append({"title": title, "call": c.to_dict()})
    return out


@app.post("/api/calls/random")
def random_call():
    ts = DEMO_DAY + timedelta(hours=_world.rng.randint(0, 23), minutes=_world.rng.randint(0, 59))
    return _world.make_call(ts).to_dict()


@app.post("/api/recommend")
def recommend(body: CallIn):
    call = body.to_call()
    try:
        return agent().recommend(call).to_dict()
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/outcome")
def outcome(body: OutcomeIn):
    call = body.call.to_call()
    if body.hospital_id not in HOSPITALS_BY_ID:
        raise HTTPException(400, "unknown hospital")
    if body.simulate:
        o = _world.resolve(call, body.hospital_id)
    else:
        eta = next((c.map_eta_min for c in rank(call, None) if c.hospital_id == body.hospital_id), 10.0)
        travel = body.travel_min or eta
        o = Outcome(
            call_id=call.id,
            ts=call.ts,
            location=call.location,
            injury=call.injury,
            severity=call.severity,
            band=call.band,
            hospital_id=body.hospital_id,
            accepted=bool(body.accepted) if body.accepted is not None else True,
            predicted_eta_min=eta,
            actual_travel_min=travel,
            time_to_care_min=travel,
            reason=body.reason,
            crew_note=body.crew_note,
        )
    get_memory().retain_outcome(o)
    return {"outcome": o.to_dict(), "narrative": o.narrative(), "retained": True}


@app.post("/api/notes")
def add_note(body: NoteIn):
    tags = []
    if body.hospital_id:
        tags.append(f"hosp:{body.hospital_id}")
    if body.location:
        tags.append(f"loc:{slug(body.location)}")
    get_memory().retain_note(body.text, tags, DEMO_DAY)
    return {"retained": True, "tags": tags}


@app.post("/api/reflect")
def reflect(body: QuestionIn):
    return {"answer": get_memory().reflect(body.question)}


@app.get("/api/beliefs")
def beliefs():
    return {"beliefs": get_memory().beliefs()}


@app.get("/api/memory/stats")
def memory_stats():
    recs = get_memory().outcome_records()
    return {
        "backend": get_memory().name,
        "outcomes": len(recs),
        "refusals": sum(not r.accepted for r in recs),
        "first": min((r.ts for r in recs), default=None),
        "last": max((r.ts for r in recs), default=None),
        "seeding": _seed_state,
    }


@app.get("/api/results")
def results():
    p = DOCS / "results.json"
    if not p.exists():
        raise HTTPException(404, "run `python -m sim.simulate` first")
    import json

    return json.loads(p.read_text())


def _seed(days: int, per_day: float, reset: bool) -> None:
    """Replay history: before RouteRecall, crews always went to the nearest capable hospital."""
    mem = get_memory()
    try:
        if reset:
            mem.reset()
        world = World(seed=2026)
        calls = sorted(world.calls(days, per_day) + world.focus_calls(days), key=lambda c: c.ts)
        _seed_state.update(running=True, done=0, total=len(calls), error=None)
        for c in calls:
            choice = rank(c, None)[0].hospital_id
            mem.retain_outcome(world.resolve(c, choice))
            _seed_state["done"] += 1
        # a couple of free-text crew notes only Hindsight-style recall can use
        mem.retain_note(
            "Crew report: at Hitech City Multispeciality the night casualty doctor said they cannot take head injuries, no neurosurgeon after 6pm.",
            ["hosp:hcm", "loc:gachibowli-flyover"],
            START + timedelta(days=days - 2, hours=23),
        )
        mem.retain_note(
            "Crew report: LB Nagar Care's cath lab is under repair; they are sending cardiac patients to other hospitals.",
            ["hosp:lbc", "loc:lb-nagar"],
            START + timedelta(days=days - 3, hours=15),
        )
        if hasattr(mem, "refresh_beliefs"):
            mem.refresh_beliefs()
    except Exception as e:  # surfaced in /api/memory/stats
        log.exception("seeding failed")
        _seed_state["error"] = str(e)
    finally:
        _seed_state["running"] = False


@app.post("/api/seed")
def seed(body: SeedIn):
    if _seed_state["running"]:
        raise HTTPException(409, "already seeding")
    threading.Thread(target=_seed, args=(body.days, body.per_day, body.reset), daemon=True).start()
    return {"started": True}


@app.post("/api/reset")
def reset():
    get_memory().reset()
    return {"reset": True}
