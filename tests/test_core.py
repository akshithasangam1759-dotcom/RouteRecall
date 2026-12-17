from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.agent import DispatchAgent, _parse_json
from app.geo import HOTSPOTS_BY_ID, Call, candidate_hospitals, time_band
from app.learning import PRIOR_REJECT, Knowledge
from app.memory.base import parse_record
from app.memory.factory import set_memory
from app.memory.local_store import LocalMemory
from app.models import Outcome
from app.ranker import rank
from app.world import START, World

NIGHT = START + timedelta(days=21, hours=23, minutes=30)


def gachibowli_head(ts=NIGHT, cid="T1"):
    s = HOTSPOTS_BY_ID["gachibowli"]
    return Call(cid, ts, s.lat, s.lon, s.name, "head", 5)


def outcome(hid, accepted, ts, injury="head", travel=6.0, eta=6.0):
    return Outcome(f"o{ts:%d%H%M}{hid}{accepted}", ts, "Gachibowli flyover", injury, 4, time_band(ts), hid, accepted, eta, travel, travel)


def test_time_bands():
    assert time_band(datetime(2026, 1, 1, 23)) == "night"
    assert time_band(datetime(2026, 1, 1, 3)) == "night"
    assert time_band(datetime(2026, 1, 1, 9)) == "morning"
    assert time_band(datetime(2026, 1, 1, 13)) == "day"
    assert time_band(datetime(2026, 1, 1, 18)) == "evening"


def test_candidates_respect_capabilities():
    c = gachibowli_head()
    assert all("head" in h.capabilities for h in candidate_hospitals(c))
    c.injury = "burns"
    assert all("burns" in h.capabilities for h in candidate_hospitals(c))


def test_no_memory_picks_nearest():
    ranked = rank(gachibowli_head(), None)
    assert ranked[0].hospital_id == "hcm"
    assert ranked[0].p_refusal == PRIOR_REJECT


def test_memory_of_refusals_changes_recommendation():
    recs = []
    for d in range(5):
        ts = NIGHT - timedelta(days=d + 1)
        recs.append(parse_record(outcome("hcm", False, ts).tags(), outcome("hcm", False, ts).metadata()))
    k = Knowledge(recs, NIGHT)
    ranked = rank(gachibowli_head(), k)
    assert ranked[0].hospital_id != "hcm"
    hcm = next(c for c in ranked if c.hospital_id == "hcm")
    assert hcm.p_refusal > 0.5
    assert "Refused 5 of 5" in hcm.refusal_evidence


def test_old_evidence_decays():
    fresh = [outcome("hcm", False, NIGHT - timedelta(days=1))]
    stale = [outcome("hcm", False, NIGHT - timedelta(days=60))]
    pf = Knowledge([parse_record(o.tags(), o.metadata()) for o in fresh], NIGHT).reject_stat("hcm", "head", "night").p_reject
    ps = Knowledge([parse_record(o.tags(), o.metadata()) for o in stale], NIGHT).reject_stat("hcm", "head", "night").p_reject
    assert pf > ps


def test_road_delay_is_learned():
    o = outcome("hcm", True, NIGHT - timedelta(days=1), travel=15.0, eta=6.0)
    k = Knowledge([parse_record(o.tags(), o.metadata())], NIGHT)
    assert k.delay_stat("Biodiversity flyover", "night").factor > 1.3


def test_future_records_are_ignored():
    o = outcome("hcm", False, NIGHT + timedelta(days=1))
    assert Knowledge([parse_record(o.tags(), o.metadata())], NIGHT).records == []


def test_parse_record_rejects_non_outcomes():
    assert parse_record(["kind:note", "hosp:hcm"], {}) is None
    assert parse_record(["kind:outcome"], {}) is None  # missing fields


def test_local_memory_roundtrip(tmp_path):
    m = LocalMemory(str(tmp_path / "m.json"))
    m.retain_outcome(outcome("hcm", False, NIGHT - timedelta(days=1)))
    m.retain_note("Gate 2 at Hitech City is closed", ["hosp:hcm"])
    m2 = LocalMemory(str(tmp_path / "m.json"))
    assert len(m2.outcome_records()) == 1
    hits = m2.recall("Hitech City gate", tags=["hosp:hcm"])
    assert any("Gate 2" in h.text for h in hits)


def test_world_is_deterministic_per_choice():
    w = World(1)
    c = w.make_call(NIGHT)
    a, b = w.resolve(c, "hcm"), World(99).resolve(c, "hcm")
    assert a.accepted == b.accepted and a.actual_travel_min == b.actual_travel_min


def test_agent_template_fallback_without_llm():
    mem = LocalMemory(None)
    for d in range(4):
        mem.retain_outcome(outcome("hcm", False, NIGHT - timedelta(days=d + 1)))
    rec = DispatchAgent(mem, use_llm=False).recommend(gachibowli_head())
    assert rec.llm_used == "template"
    assert rec.recommended_id != "hcm"
    assert "not the nearest" in rec.briefing


def test_parse_json_handles_reasoning_tags():
    assert _parse_json('<think>hmm</think> ok {"recommended_hospital_id": "gtc"}')["recommended_hospital_id"] == "gtc"
    with pytest.raises(ValueError):
        _parse_json("no json here")


def test_simulation_memory_beats_map_only():
    from sim.simulate import run

    o = run(28, 11)["overall"]
    assert o["routerecall_avg_min"] < o["map_only_avg_min"]
    assert o["trap_routerecall_avg_min"] < o["trap_map_only_avg_min"]


@pytest.fixture
def client():
    set_memory(LocalMemory(None))
    from app.main import app

    return TestClient(app)


def test_api_flow(client):
    sc = client.get("/api/scenarios").json()
    assert len(sc) >= 4
    r = client.post("/api/recommend", json=sc[0]["call"]).json()
    assert r["recommended_id"] and r["with_memory"]
    o = client.post("/api/outcome", json={"call": sc[0]["call"], "hospital_id": r["recommended_id"]}).json()
    assert o["retained"]
    assert client.get("/api/memory/stats").json()["outcomes"] == 1
    assert client.post("/api/notes", json={"text": "Gate 2 closed", "hospital_id": "hcm"}).json()["retained"]
    assert "answer" in client.post("/api/reflect", json={"question": "what do we know?"}).json()


def test_api_validates_injury(client):
    bad = {"ts": NIGHT.isoformat(), "lat": 17.4, "lon": 78.4, "injury": "alien"}
    assert client.post("/api/recommend", json=bad).status_code == 400
