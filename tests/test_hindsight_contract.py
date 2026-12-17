"""Checks that HindsightMemory calls the real hindsight_client API with valid arguments,
using a fake client that validates every call against the installed SDK's signatures."""
import inspect
from datetime import datetime
from types import SimpleNamespace

import hindsight_client

from app.models import Outcome

REAL = hindsight_client.Hindsight


class FakeClient:
    def __init__(self, **kw):
        inspect.signature(REAL.__init__).bind(None, **kw)
        self.docs = []
        self.calls = []

    def __getattr__(self, name):
        real = getattr(REAL, name)

        def method(*a, **kw):
            inspect.signature(real).bind(None, *a, **kw)
            self.calls.append(name)
            if name == "retain":
                self.docs.append(SimpleNamespace(tags=kw["tags"], document_metadata=kw.get("metadata")))
            if name == "list_documents":
                return SimpleNamespace(items=list(self.docs), next_cursor=None)
            if name == "list_mental_models":
                return SimpleNamespace(items=[SimpleNamespace(id="roads", name="Road delays", content="Biodiversity flyover is slow in the evening", last_refreshed_at=None)])
            if name == "recall":
                return SimpleNamespace(results=[SimpleNamespace(text="HCM refused a head injury", type="experience", occurred_start=None, mentioned_at=None, tags=["hosp:hcm"])])
            if name == "reflect":
                return SimpleNamespace(text="Avoid HCM at night for head injuries.")
            return SimpleNamespace()

        return method


def test_hindsight_store_contract(monkeypatch):
    monkeypatch.setattr(hindsight_client, "Hindsight", FakeClient)
    from app.memory.hindsight_store import HindsightMemory

    m = HindsightMemory("http://x", "key", "bank")
    ts = datetime(2026, 11, 20, 23, 0)
    m.retain_outcome(Outcome("c1", ts, "Gachibowli flyover", "head", 4, "night", "hcm", False, 6.0, 7.0, 30.0, "gtc", "no neurosurgeon"))
    m.retain_note("Gate 2 closed", ["hosp:hcm"])
    recs = m.outcome_records()
    assert len(recs) == 1 and recs[0].hospital_id == "hcm" and not recs[0].accepted
    assert m.recall("head injury", tags=["hosp:hcm"])[0].text.startswith("HCM")
    assert "Avoid" in m.reflect("why?")
    assert m.beliefs()[0]["name"] == "Road delays"
    m.refresh_beliefs()
    assert {"create_bank", "create_mental_model", "retain", "list_documents", "recall", "reflect"} <= set(m.client.calls)
